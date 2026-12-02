"""PuneSync Traffic Prediction — FastAPI router.

Endpoints:
    POST /api/traffic/plan        — timestamped door-to-door execution plan
    GET  /api/traffic/choke-points — all Pune choke points with live predicted delays
"""

import os
import sys
from datetime import datetime, timezone
from typing import Any, Dict, List

from fastapi import APIRouter

BACKEND_DIR = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
if BACKEND_DIR not in sys.path:
    sys.path.insert(0, BACKEND_DIR)

from shared.repository import PuneSyncRepository  # noqa: E402
from shared.schemas import CommutePlanRequest, CommutePlanResponse  # noqa: E402
from services.app_state import shared_repo  # noqa: E402
from services.traffic_prediction.planner import CommutePlanner  # noqa: E402

router = APIRouter(prefix="/api/traffic", tags=["Traffic Prediction & Sync"])

_planner = CommutePlanner(repo=shared_repo)
_repo = shared_repo


@router.post("/plan", response_model=CommutePlanResponse, summary="Build a timestamped commute plan")
def create_plan(request: CommutePlanRequest) -> CommutePlanResponse:
    """Accept a ``CommutePlanRequest`` and return a ``CommutePlanResponse``."""
    return _planner.plan(request)


@router.get("/choke-points", summary="All Pune choke points with live predicted delays")
def get_choke_points() -> Dict[str, Any]:
    """Return all Pune choke points with current live predicted delays."""
    choke_points = _repo.get_choke_points_data()["choke_points"]
    now = datetime.now()
    hour = now.hour

    enriched: List[Dict[str, Any]] = []
    for cp in choke_points:
        corridor_id = cp["corridor_id"]
        # Predict delay at the current hour (off-peak bucket 0, weekday, not raining).
        pred = _planner.predictor.hybrid_delay(
            corridor_id, hour, 0, 1, 0, 0
        )
        enriched.append(
            {
                "choke_point_id": cp["choke_point_id"],
                "name": cp["name"],
                "corridor_id": corridor_id,
                "lat": cp["lat"],
                "lng": cp["lng"],
                "peak_windows": cp["peak_windows"],
                "baseline_peak_delay_mins": cp["baseline_peak_delay_mins"],
                "baseline_offpeak_delay_mins": cp["baseline_offpeak_delay_mins"],
                "recommended_departure_shift_mins": cp["recommended_departure_shift_mins"],
                "current_hour": hour,
                "predicted_delay_mins": pred["total_predicted_delay_mins"],
                "ml_baseline_delay_mins": pred["ml_baseline_delay_mins"],
                "weighted_diversion_delay_mins": pred["weighted_diversion_delay_mins"],
                "active_diversions": pred["active_diversions"],
            }
        )

    return {
        "generated_at": datetime.now(timezone.utc).isoformat(),
        "current_hour": hour,
        "choke_points": enriched,
    }
