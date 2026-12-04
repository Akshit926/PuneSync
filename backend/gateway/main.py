"""
PuneSync API Gateway — Master FastAPI application — Stage 5B.

Mounts all microservice routers and exposes gateway-level endpoints:

Production middleware:
  * X-Request-ID & X-Process-Time-Ms tracing headers
  * Structured JSON request logging
  * In-memory token-bucket rate limiter protecting /api/diversions/report and /api/ml/retrain
  * Configurable CORS origins from shared/config.py
  * Global standardized JSON exception handling

New endpoints:
  * GET  /api/stream/{user_id}          — SSE live push (text/event-stream)
  * GET  /api/stream/{user_id}/poll     — non-streaming poll helper for tests
  * GET  /api/users/{user_id}           — fetch UserProfile
  * POST /api/users/profile             — create/update UserProfile
  * POST /api/ml/retrain                — trigger live ML model retraining
  * POST /api/trips/{trip_id}/location  — update live commuter GPS + proximity check

Existing endpoints (unchanged):
  * GET  /api/health
  * GET  /api/corridors
  * POST /api/traffic/reroute
  * POST /api/demo/reset
  * Mounted microservice routers: /api/traffic, /api/transit, /api/pods, /api/diversions
"""

import asyncio
import json
import logging
import os
import sys
import time
import uuid
from datetime import datetime, timezone
from typing import Any, Dict, List, Optional

from fastapi import FastAPI, Request, HTTPException, status, BackgroundTasks
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import StreamingResponse, JSONResponse
from fastapi.staticfiles import StaticFiles
from fastapi.responses import FileResponse

BACKEND_DIR = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if BACKEND_DIR not in sys.path:
    sys.path.insert(0, BACKEND_DIR)

from shared.config import (  # noqa: E402
    CORS_ORIGINS,
    RATE_LIMIT_CAPACITY,
    RATE_LIMIT_REFILL_RATE,
    is_gemini_configured,
    is_firebase_configured,
)
from shared.repository import PuneSyncRepository  # noqa: E402
from shared.schemas import (  # noqa: E402
    DynamicRerouteRequest,
    DynamicRerouteResponse,
    UserProfile,
)
from services.app_state import shared_repo  # noqa: E402
from gateway.orchestrator import orchestrator  # noqa: E402
from gateway.event_bus import event_bus, EventBusEvent  # noqa: E402

# Microservice routers.
from services.transit_telemetry.router import router as transit_router  # noqa: E402
from services.traffic_prediction.router import router as traffic_router  # noqa: E402
from services.pod_matching.router import router as pods_router  # noqa: E402
from services.diversion_ai.router import router as diversions_router  # noqa: E402

# ML retrain pipeline.
from ml.retrain import retrain_from_live_telemetry  # noqa: E402
from ml.feedback_sink import log_trip_outcome_feedback  # noqa: E402

# --------------------------------------------------------------------------- #
# Logging
# --------------------------------------------------------------------------- #
logger = logging.getLogger("punesync.gateway")
logger.setLevel(logging.INFO)
if not logger.handlers:
    _handler = logging.StreamHandler()
    _handler.setFormatter(logging.Formatter("%(message)s"))
    logger.addHandler(_handler)


def _log_json(event: str, **kwargs: Any) -> None:
    """Emit a structured JSON log line."""
    entry = {"event": event, "timestamp": datetime.now(timezone.utc).isoformat()}
    entry.update(kwargs)
    logger.info(json.dumps(entry, separators=(",", ":")))


# --------------------------------------------------------------------------- #
# Token-bucket rate limiter (in-memory)
# --------------------------------------------------------------------------- #
class _TokenBucket:
    def __init__(self, capacity: int, refill_rate: float) -> None:
        self.capacity = capacity
        self.refill_rate = refill_rate  # tokens per second
        self._tokens: Dict[str, float] = {}
        self._last_update: Dict[str, float] = {}

    def _tokens_for(self, key: str) -> float:
        now = time.time()
        last = self._last_update.get(key, now)
        tokens = self._tokens.get(key, float(self.capacity))
        elapsed = now - last
        tokens = min(self.capacity, tokens + elapsed * self.refill_rate)
        self._tokens[key] = tokens
        self._last_update[key] = now
        return tokens

    def consume(self, key: str, cost: float = 1.0) -> bool:
        tokens = self._tokens_for(key)
        if tokens >= cost:
            self._tokens[key] = tokens - cost
            return True
        return False


_rate_limiter = _TokenBucket(RATE_LIMIT_CAPACITY, RATE_LIMIT_REFILL_RATE)

# Endpoints protected by rate limiting.
_RATE_LIMITED_PATHS = {"/api/diversions/report", "/api/ml/retrain"}


# --------------------------------------------------------------------------- #
# FastAPI app
# --------------------------------------------------------------------------- #
app = FastAPI(title="PuneSync Execution Engine", version="1.0.0")

# Configurable CORS origins.
app.add_middleware(
    CORSMiddleware,
    allow_origins=CORS_ORIGINS,
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)


# --------------------------------------------------------------------------- #
# Middleware: request tracing + structured logging + rate limiting
# --------------------------------------------------------------------------- #
@app.middleware("http")
async def tracing_and_logging_middleware(request: Request, call_next):
    request_id = request.headers.get("X-Request-ID") or f"req_{uuid.uuid4().hex[:8]}"
    start_time = time.time()

    # Rate limiting for protected endpoints.
    if request.url.path in _RATE_LIMITED_PATHS and request.method == "POST":
        client_key = request.client.host if request.client else "unknown"
        if not _rate_limiter.consume(f"{client_key}:{request.url.path}"):
            _log_json("rate_limit_exceeded", path=request.url.path, client=client_key)
            return JSONResponse(
                status_code=status.HTTP_429_TOO_MANY_REQUESTS,
                content={"error": "rate_limit_exceeded", "message": "Too many requests. Try again later."},
            )

    # Attach request ID to state for downstream access.
    request.state.request_id = request_id

    try:
        response = await call_next(request)
    except Exception as exc:
        process_ms = int((time.time() - start_time) * 1000)
        _log_json(
            "request_error",
            request_id=request_id,
            path=request.url.path,
            method=request.method,
            process_ms=process_ms,
            error=str(exc),
        )
        return JSONResponse(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            content={
                "error": "internal_server_error",
                "message": "An unexpected error occurred.",
                "request_id": request_id,
            },
        )

    process_ms = int((time.time() - start_time) * 1000)
    response.headers["X-Request-ID"] = request_id
    response.headers["X-Process-Time-Ms"] = str(process_ms)

    _log_json(
        "request",
        request_id=request_id,
        path=request.url.path,
        method=request.method,
        status_code=response.status_code,
        process_ms=process_ms,
    )
    return response


# --------------------------------------------------------------------------- #
# Global standardized JSON exception handler
# --------------------------------------------------------------------------- #
@app.exception_handler(HTTPException)
async def http_exception_handler(request: Request, exc: HTTPException):
    return JSONResponse(
        status_code=exc.status_code,
        content={
            "error": exc.detail if isinstance(exc.detail, str) else "error",
            "message": str(exc.detail),
            "request_id": getattr(request.state, "request_id", None),
        },
    )


# --------------------------------------------------------------------------- #
# Mount microservice routers
# --------------------------------------------------------------------------- #
app.include_router(traffic_router)
app.include_router(transit_router)
app.include_router(pods_router)
app.include_router(diversions_router)

# Serve compiled React PWA from backend/static/ when available (Stage 5/6).
STATIC_DIR = os.path.join(BACKEND_DIR, "static")
if os.path.isdir(STATIC_DIR):
    app.mount("/static", StaticFiles(directory=STATIC_DIR), name="static")

    @app.get("/", include_in_schema=False)
    async def spa_fallback():
        index = os.path.join(STATIC_DIR, "index.html")
        if os.path.isfile(index):
            return FileResponse(
                index,
                headers={"Cache-Control": "no-cache, no-store, must-revalidate"},
            )
        return {"message": "PuneSync Execution Engine API", "docs": "/docs"}


# --------------------------------------------------------------------------- #
# Gateway endpoints
# --------------------------------------------------------------------------- #
@app.get("/api/health", summary="Service health and ML status")
def health() -> Dict[str, Any]:
    """Return service health, ML model status, Gemini mode, and active counts."""
    pods = shared_repo.list_auto_pods()
    diversions = shared_repo.list_active_diversions()
    trips = shared_repo.list_active_trips()

    # ML model registry metadata.
    choke_meta = shared_repo.get_latest_model_metadata("choke")
    crowd_meta = shared_repo.get_latest_model_metadata("crowd")

    return {
        "status": "healthy",
        "version": "1.0.0",
        "timestamp": datetime.now(timezone.utc).isoformat(),
        "environment": os.environ.get("ENV", "development"),
        "port": int(os.environ.get("PORT", "8080")),
        "services": {
            "traffic_prediction": "online",
            "transit_telemetry": "online",
            "pod_matching": "online",
            "diversion_ai": "online",
            "gateway": "online",
        },
        "ml": {
            "choke_delay_model": "loaded",
            "pmpml_crowd_model": "loaded",
            "model_registry": {
                "choke": choke_meta,
                "crowd": crowd_meta,
            },
        },
        "gemini": {
            "configured": is_gemini_configured(),
            "mode": "cloud" if is_gemini_configured() else "offline-fallback",
        },
        "firebase": {
            "configured": is_firebase_configured(),
            "mode": "firestore" if shared_repo._use_firestore else "in_memory",
            "db_mode": "firestore" if shared_repo._use_firestore else "in_memory",
        },
        "counts": {
            "active_pods": len(pods),
            "ready_to_board_pods": sum(1 for p in pods if p.status == "ready_to_board"),
            "active_diversions": len(diversions),
            "active_trips": len(trips),
            "uningested_feedback_count": shared_repo.get_uningested_feedback_count(),
        },
    }


@app.get("/api/corridors", summary="Full map hydration payload")
def corridors() -> Dict[str, Any]:
    """Return corridors, Metro lines, choke points, PMPML status, and active
    diversions in one payload for initial frontend map hydration."""
    metro = shared_repo.get_metro_data()
    feeders = shared_repo.get_feeders_data()
    chokes = shared_repo.get_choke_points_data()
    fare = shared_repo.get_fare_matrix_data()
    diversions = shared_repo.list_active_diversions()

    pmpml_status = []
    for route in feeders.get("routes", []):
        pmpml_status.append(
            {
                "route_number": route["route_number"],
                "destination_cluster": route["destination_cluster"],
                "base_headway_mins": route["base_headway_mins"],
                "base_fare_inr": route["base_fare_inr"],
            }
        )

    return {
        "generated_at": datetime.now(timezone.utc).isoformat(),
        "metro_lines": metro.get("lines", []),
        "key_exit_gates": metro.get("key_exit_gates", {}),
        "choke_points": chokes.get("choke_points", []),
        "pmpml_feeders": feeders.get("routes", []),
        "pmpml_status": pmpml_status,
        "rto_fare_matrix": fare,
        "active_diversions": [d.model_dump() for d in diversions],
    }


@app.post("/api/traffic/reroute", summary="Dynamic mid-trip reroute")
def reroute(req: DynamicRerouteRequest) -> DynamicRerouteResponse:
    """Invoke the orchestrator to dynamically reroute an active trip."""
    return orchestrator.reroute_trip(req)


@app.post("/api/demo/reset", summary="Reset repository demo state")
def demo_reset() -> Dict[str, Any]:
    """Cleanly restore the repository to its initial seed state."""
    shared_repo.reset_demo_state()
    event_bus.publish(
        EventBusEvent(
            event_type="SYSTEM_RESET",
            data={"message": "Repository reset to demo state."},
            user_id=None,
        )
    )
    return {
        "status": "reset",
        "message": "Repository restored to initial demo state.",
        "timestamp": datetime.now(timezone.utc).isoformat(),
    }


# --------------------------------------------------------------------------- #
# SSE live push stream
# --------------------------------------------------------------------------- #
async def _event_stream_generator(user_id: str):
    """Yield SSE messages from the event bus for a given user."""
    queue = event_bus.subscribe(user_id)
    # Send recent history first for instant catch-up.
    for evt in event_bus.get_user_history(user_id, limit=20):
        yield evt_to_sse(evt)
    try:
        while True:
            msg = await queue.get()
            yield msg
    except asyncio.CancelledError:
        pass
    finally:
        event_bus.unsubscribe(user_id, queue)


def evt_to_sse(evt: Dict[str, Any]) -> str:
    """Convert an event dict to SSE format."""
    payload = json.dumps(evt, separators=(",", ":"))
    return f"id: {evt.get('event_id', '')}\nevent: {evt.get('event_type', 'message')}\ndata: {payload}\n\n"


@app.get("/api/stream/{user_id}", summary="SSE live push stream for a user")
async def stream_events(user_id: str):
    """Server-Sent Events endpoint streaming real-time events from EventBus."""
    return StreamingResponse(
        _event_stream_generator(user_id),
        media_type="text/event-stream",
        headers={
            "Cache-Control": "no-cache",
            "Connection": "keep-alive",
            "X-Accel-Buffering": "no",
        },
    )


@app.get("/api/stream/{user_id}/poll", summary="Poll recent events for non-streaming clients")
def poll_events(user_id: str, limit: int = 50) -> Dict[str, Any]:
    """Non-streaming poll helper: returns recent events for a user."""
    events = event_bus.get_user_history(user_id, limit=limit)
    return {
        "user_id": user_id,
        "events": events,
        "count": len(events),
        "timestamp": datetime.now(timezone.utc).isoformat(),
    }


# --------------------------------------------------------------------------- #
# User profile endpoints
# --------------------------------------------------------------------------- #
@app.get("/api/users/{user_id}", summary="Fetch a user profile")
def get_user_profile(user_id: str) -> Dict[str, Any]:
    """Fetch a UserProfile by user_id."""
    profile = shared_repo.get_user_profile(user_id)
    if profile is None:
        raise HTTPException(status_code=404, detail=f"User profile not found: {user_id}")
    return profile.model_dump()


@app.post("/api/users/profile", summary="Create or update a user profile")
def upsert_user_profile(profile: UserProfile) -> Dict[str, Any]:
    """Create or update a UserProfile. Returns the persisted profile."""
    saved = shared_repo.upsert_user_profile(profile)
    return saved.model_dump()


# --------------------------------------------------------------------------- #
# ML retrain endpoint
# --------------------------------------------------------------------------- #
@app.post("/api/ml/retrain", summary="Trigger live ML model retraining")
def ml_retrain() -> Dict[str, Any]:
    """Trigger continuous ML retraining from live repository telemetry.

    Appends new feedback rows from pmpml_pulse_history, live_diversions, and
    active_trips onto the baseline datasets, re-trains both models, and
    hot-reloads the updated .joblib artifacts in memory.
    """
    result = retrain_from_live_telemetry(shared_repo)
    # Publish ML_RETRAINED event (broadcast).
    event_bus.publish_ml_retrained(
        user_id=None,
        new_mae=result["new_mae"],
        new_r2=result["new_r2"],
        new_accuracy=result["new_accuracy"],
        samples_added=result["samples_added"],
    )
    return result


# --------------------------------------------------------------------------- #
# Live trip location update + proximity reroute check
# --------------------------------------------------------------------------- #
@app.post("/api/trips/{trip_id}/location", summary="Update live commuter GPS location")
def update_trip_location(trip_id: str, lat: float, lng: float) -> Dict[str, Any]:
    """Update the current lat/lng of an active trip and check proximity to
    active diversions for proactive mid-trip rerouting."""
    trip = shared_repo.update_trip_location(trip_id, lat, lng)
    if trip is None:
        raise HTTPException(status_code=404, detail=f"Trip not found: {trip_id}")

    # Check proximity to active diversions for proactive rerouting.
    nearby_diversions = []
    for div in shared_repo.list_active_diversions():
        # Diversions don't store lat/lng in Stage 4; use corridor-based matching.
        if trip.get("corridor_id") == div.affected_corridor_id:
            nearby_diversions.append(
                {
                    "diversion_id": div.diversion_id,
                    "road_name": div.road_name,
                    "hazard_type": div.hazard_type,
                    "delay_mins": div.delay_mins,
                }
            )

    return {
        "trip_id": trip_id,
        "current_lat": lat,
        "current_lng": lng,
        "updated_at": trip.get("updated_at", datetime.now(timezone.utc).isoformat()),
        "nearby_diversions": nearby_diversions,
        "reroute_suggested": len(nearby_diversions) > 0,
    }


# --------------------------------------------------------------------------- #
# Trip completion + auto-learning feedback sink
# --------------------------------------------------------------------------- #

@app.get("/api/config/maps-key", summary="Get Google Maps API key for frontend")
def maps_key() -> Dict[str, Any]:
    """Return the Google Maps API key for the frontend to initialize the Maps SDK."""
    api_key = os.environ.get("VITE_GOOGLE_MAPS_API_KEY", "")
    return {"apiKey": api_key}


@app.post("/api/trips/{trip_id}/complete", summary="Complete a trip and log ML feedback")
def complete_trip(
    trip_id: str,
    actual_duration_mins: int,
    background_tasks: BackgroundTasks,
) -> Dict[str, Any]:
    """Mark a trip as completed, record user trip for personalization, and
    log ground-truth choke-point delay feedback into ml_feedback_logs
    (via BackgroundTasks, non-blocking)."""
    trip = shared_repo.complete_trip(trip_id, actual_duration_mins=actual_duration_mins)
    if trip is None:
        raise HTTPException(status_code=404, detail=f"Trip not found: {trip_id}")

    # Record the trip in the user's learned corridor history (personalization).
    user_id = trip.get("user_id")
    corridor_id = trip.get("corridor_id")
    if user_id and corridor_id:
        shared_repo.record_user_trip(user_id, trip_id, corridor_id)

    # Non-blocking: log trip outcome feedback for ML retraining.
    background_tasks.add_task(
        log_trip_outcome_feedback,
        shared_repo,
        trip,
        actual_duration_mins,
    )

    return {
        "trip_id": trip_id,
        "status": "completed",
        "actual_duration_mins": actual_duration_mins,
        "completed_at": trip.get("completed_at"),
        "feedback_logged": True,
    }


# Expose the app-level repo for testing convenience.
app.state.repo = shared_repo
app.state.event_bus = event_bus

# SPA catch-all route — must be defined AFTER all API routes so that
# specific endpoints like /api/health are matched first.
@app.get("/{full_path:path}", include_in_schema=False)
async def spa_catch_all(full_path: str):
    index = os.path.join(STATIC_DIR, "index.html")
    if os.path.isfile(index):
        return FileResponse(
            index,
            headers={"Cache-Control": "no-cache, no-store, must-revalidate"},
        )
    return {"message": "PuneSync Execution Engine API", "docs": "/docs"}