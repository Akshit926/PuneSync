"""PuneSync Auto-Pod Matching — FastAPI router.

Endpoints:
    GET  /api/pods                          — list all active/forming Auto-Pods
    POST /api/pods/match                    — join or create a matching pod
    POST /api/pods/simulate-join            — simulate a co-rider joining (demo)
"""

import os
import sys
from typing import Any, Dict, List, Optional

from fastapi import APIRouter

BACKEND_DIR = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
if BACKEND_DIR not in sys.path:
    sys.path.insert(0, BACKEND_DIR)

from shared.schemas import PodMatchRequest, PodMatchResponse  # noqa: E402
from services.app_state import shared_repo  # noqa: E402
from services.pod_matching.cluster_engine import ClusterEngine  # noqa: E402

router = APIRouter(prefix="/api/pods", tags=["Auto-Pod Matching"])

_engine = ClusterEngine(repo=shared_repo)


@router.get("", response_model=List[Any], summary="List all active/forming Auto-Pods")
def list_pods() -> List[Dict[str, Any]]:
    """Return all Auto-Pods currently in the repository."""
    pods = _engine.repo.list_auto_pods()
    return [pod.model_dump() for pod in pods]


@router.post("/match", response_model=PodMatchResponse, summary="Match or create an Auto-Pod")
def match_pod(request: PodMatchRequest) -> PodMatchResponse:
    """Accept a ``PodMatchRequest``, join an existing matching pod or create a new one,
    and return a ``PodMatchResponse`` with locked RTO split fare."""
    return _engine.match_or_create_pod(request)


@router.post("/simulate-join", summary="Simulate a co-rider joining an open pod")
def simulate_join(pod_id: Optional[str] = None) -> Dict[str, Any]:
    """Add a realistic Pune commuter to an open forming pod. Great for live demos."""
    updated = _engine.simulate_rider_join(pod_id)
    return {
        "pod_id": updated.pod_id,
        "status": updated.status,
        "seats_available": updated.seats_available,
        "matched_commuters": updated.matched_commuters,
        "boarding_pass_code": (
            f"POD{updated.pod_id[-3:].upper()}-SIM"
            if updated.status == "ready_to_board"
            else None
        ),
        "fare_per_person_inr": updated.fare_per_person_inr,
        "total_fare_inr": updated.total_fare_inr,
    }
