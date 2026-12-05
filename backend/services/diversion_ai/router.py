"""PuneSync Diversion AI — FastAPI router.

Endpoints:
    GET  /api/diversions          — returns all active diversions
    POST /api/diversions/report   — parse a commuter report (note + optional image)
                                    via Gemini lens, persist it, and trigger
                                    cross-service dynamic rerouting
"""

import os
import sys
from typing import Any, Dict, List, Optional

from fastapi import APIRouter, Form, UploadFile, File

BACKEND_DIR = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
if BACKEND_DIR not in sys.path:
    sys.path.insert(0, BACKEND_DIR)

from shared.schemas import DiversionRecord  # noqa: E402
from services.app_state import shared_repo  # noqa: E402
from services.diversion_ai.gemini_lens import GeminiLens  # noqa: E402
from gateway.orchestrator import orchestrator  # noqa: E402

router = APIRouter(prefix="/api/diversions", tags=["Diversion Lens AI"])

_lens = GeminiLens(repo=shared_repo)


def _engine_list_active():
    return _lens.repo.list_active_diversions()


@router.get("", response_model=List[Any], summary="List all active diversions")
def list_diversions() -> List[Dict[str, Any]]:
    """Return all currently active diversion records."""
    divs = _engine_list_active()
    return [d.model_dump() for d in divs]


@router.post("/report", summary="Report a new diversion (note + optional image)")
def report_diversion(
    note: str = Form(...),
    corridor_id: Optional[str] = Form(None),
    lat: Optional[float] = Form(None),
    lng: Optional[float] = Form(None),
    image: Optional[UploadFile] = File(None),
) -> Dict[str, Any]:
    """Accept a multipart diversion report, parse via the Gemini lens,
    persist it, and trigger dynamic rerouting of affected active trips."""
    image_bytes = None
    if image is not None and hasattr(image, "file") and hasattr(image.file, "read"):
        image_bytes = image.file.read()

    record = _lens.report_diversion(
        note=note,
        corridor_id=corridor_id,
        lat=lat,
        lng=lng,
        image_bytes=image_bytes,
        source="rider_ping",
    )

    # Trigger cross-service dynamic rerouting for trips on the affected corridor.
    affected_trips = orchestrator.on_new_diversion(record)

    return {
        "diversion": record.model_dump(),
        "affected_trips": affected_trips,
        "message": f"Diversion recorded on {record.road_name} ({record.hazard_type}). "
                   f"{len(affected_trips)} active trip(s) dynamically rerouted.",
    }
