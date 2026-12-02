"""PuneSync API Gateway — Master FastAPI application.

Mounts all four microservice routers and exposes gateway-level endpoints:
    GET  /api/health        — service health, ML status, Gemini mode, active counts
    GET  /api/corridors     — corridors, Metro lines, choke points, PMPML status, diversions
    POST /api/traffic/reroute — dynamic mid-trip reroute
    POST /api/demo/reset    — reset repository state cleanly

Mounts ``backend/static/`` to serve the compiled React PWA when
``backend/static/index.html`` exists (Stage 5/6).
"""

import os
import sys
from datetime import datetime, timezone
from typing import Any, Dict, List
from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware
from fastapi.staticfiles import StaticFiles
from fastapi.responses import FileResponse

BACKEND_DIR = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if BACKEND_DIR not in sys.path:
    sys.path.insert(0, BACKEND_DIR)

from shared.config import is_gemini_configured, is_firebase_configured  # noqa: E402
from shared.repository import PuneSyncRepository  # noqa: E402
from shared.schemas import DynamicRerouteRequest, DynamicRerouteResponse  # noqa: E402
from services.app_state import shared_repo  # noqa: E402
from gateway.orchestrator import orchestrator  # noqa: E402

# Microservice routers.
from services.transit_telemetry.router import router as transit_router  # noqa: E402
from services.traffic_prediction.router import router as traffic_router  # noqa: E402
from services.pod_matching.router import router as pods_router  # noqa: E402
from services.diversion_ai.router import router as diversions_router  # noqa: E402

app = FastAPI(title="PuneSync Execution Engine", version="1.0.0")

app.add_middleware(
    CORSMiddleware,
    allow_origins=["*"],
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)

# Mount all microservice routers.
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
            return FileResponse(index)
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
        },
        "gemini": {
            "configured": is_gemini_configured(),
            "mode": "cloud" if is_gemini_configured() else "offline-fallback",
        },
        "firebase": {
            "configured": is_firebase_configured(),
            "mode": "firestore" if is_firebase_configured() else "in-memory",
        },
        "counts": {
            "active_pods": len(pods),
            "ready_to_board_pods": sum(1 for p in pods if p.status == "ready_to_board"),
            "active_diversions": len(diversions),
            "active_trips": len(trips),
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

    # PMPML status for all feeder routes.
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
    return {
        "status": "reset",
        "message": "Repository restored to initial demo state.",
        "timestamp": datetime.now(timezone.utc).isoformat(),
    }


# Expose the app-level repo for testing convenience.
app.state.repo = shared_repo
