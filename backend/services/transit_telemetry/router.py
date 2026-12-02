"""PuneSync Transit Telemetry — FastAPI router.

Endpoints:
    GET  /api/transit/pmpml   — live status, ML probabilities, adjusted ETAs for all feeder routes
    POST /api/transit/pulse   — ingest a 1-tap rider crowd pulse
"""

import os
import sys
from datetime import datetime
from typing import Any, Dict, List, Optional

from fastapi import APIRouter
from pydantic import BaseModel

BACKEND_DIR = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
if BACKEND_DIR not in sys.path:
    sys.path.insert(0, BACKEND_DIR)

from shared.repository import PuneSyncRepository  # noqa: E402
from shared.schemas import PmpmlPulseRequest, PmpmlRouteStatus  # noqa: E402
from services.app_state import shared_repo  # noqa: E402
from services.transit_telemetry.crowd_engine import CrowdEngine  # noqa: E402

router = APIRouter(prefix="/api/transit", tags=["Transit Telemetry"])

_engine = CrowdEngine(repo=shared_repo)
_repo = shared_repo


class PulseIn(BaseModel):
    """Flexible pulse body accepting either Stage-1 or Stage-3 field names."""

    route_no: Optional[str] = None
    route_number: Optional[str] = None
    crowd_level: Optional[str] = None
    crowd_state: Optional[str] = None
    delay_delta_mins: Optional[int] = 0
    delay_mins: Optional[int] = 0


@router.get("/pmpml", summary="Live PMPML feeder status with ML probabilities")
def get_pmpml_status() -> Dict[str, Any]:
    """Return live status, ML probabilities, and adjusted ETAs for all PMPML feeder routes."""
    now = datetime.now()
    hour = now.hour
    predictions = _engine.predict_all(hour)

    routes_out: List[Dict[str, Any]] = []
    for p in predictions:
        routes_out.append(
            {
                "route_number": p["route_number"],
                "hour": p["hour"],
                "crowd_state": p["final_class"],
                "crowd_level": p["final_class"],
                "source": p["source"],
                "live_override": p["live_override"],
                "eta_mins": p["eta_mins"],
                "delay_delta_mins": p["delay_delta_mins"],
                "headway_mins": p["headway_mins"],
                "probabilities": p["final_probs"],
                "baseline_class": p["baseline_class"],
                "baseline_probs": p["baseline_probs"],
            }
        )

    return {
        "generated_at": now.isoformat(),
        "hour": hour,
        "routes": routes_out,
    }


@router.post("/pulse", summary="Ingest a 1-tap rider crowd pulse")
def post_pulse(payload: PulseIn) -> Dict[str, Any]:
    """Accept a rider crowd pulse, update the repository, and return the updated status."""
    route_number = payload.route_no or payload.route_number
    crowd_level = payload.crowd_level or payload.crowd_state or "standing"
    delay_delta_mins = int(payload.delay_delta_mins if payload.delay_delta_mins is not None else payload.delay_mins or 0)

    if not route_number:
        return {"error": "route_number (or route_no) is required"}

    status = _engine.apply_pulse(route_number, crowd_level, delay_delta_mins)

    return {
        "route_number": status.route_number,
        "stop_name": status.stop_name,
        "crowd_state": status.crowd_state,
        "delay_mins": status.delay_mins,
        "last_updated": status.last_updated,
        "suggested_alternate": status.suggested_alternate,
    }
