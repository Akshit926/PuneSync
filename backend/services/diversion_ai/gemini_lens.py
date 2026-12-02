"""PuneSync Diversion AI — Gemini 2.5 Flash Multimodal Lens (Perception Engine 3).

Parses commuter-submitted barricade/waterlogging photos and/or Marathi, Hindi,
or English notes into structured :class:`~shared.schemas.DiversionGeminiSchema`
records.

Primary mode (Gemini 2.5 Flash): used when ``GEMINI_API_KEY`` is set and
``google.genai`` is importable (Docker / Cloud Run).
Fallback mode (offline / local sandbox): deterministic keyword parser that
recognizes Marathi / Hindi / English hazard terms.
"""

import os
import re
import sys
import uuid
from datetime import datetime, timezone
from typing import Any, Dict, List, Optional

BACKEND_DIR = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
if BACKEND_DIR not in sys.path:
    sys.path.insert(0, BACKEND_DIR)

from shared.config import is_gemini_configured  # noqa: E402
from shared.repository import PuneSyncRepository  # noqa: E402
from shared.schemas import DiversionGeminiSchema, DiversionRecord  # noqa: E402
from services.app_state import shared_repo  # noqa: E402

# --------------------------------------------------------------------------- #
# Road -> corridor mapping for the fallback parser
# --------------------------------------------------------------------------- #
ROAD_CORRIDOR_MAP: List[Dict[str, Any]] = [
    {
        "keywords": ["baner", "hinjawadi", "balewadi"],
        "corridor_id": "corridor_baner_hinjawadi",
        "road_name": "Baner Road",
    },
    {
        "keywords": ["university", "ganeshkhind", "sppu", "sp pune", "savitribai"],
        "corridor_id": "corridor_ganeshkhind_road",
        "road_name": "Savitribai Phule Pune University Chowk",
    },
    {
        "keywords": ["kharadi", "mundhwa"],
        "corridor_id": "corridor_kharadi_bypass",
        "road_name": "Mundhwa Chowk & Kharadi Bypass",
    },
    {
        "keywords": ["wakad", "bhumkar"],
        "corridor_id": "corridor_pune_mumbai_bypass",
        "road_name": "Bhumkar Chowk & Wakad Flyover",
    },
    {
        "keywords": ["sinhagad", "rajaram"],
        "corridor_id": "corridor_sinhagad_road",
        "road_name": "Sinhagad Road Rajaram Bridge",
    },
]

HAZARD_KEYWORDS: Dict[str, List[str]] = {
    "waterlogging": ["pani", "water", "flood", "waterlogging", "jalabar", "dub"],
    "barricade": ["band", "blocked", "barricade", "rasta band", "road closed", "band aahe"],
    "accident": ["accident", "ghatna", "crash", "collision"],
    "protest": ["protest", "aandolan", "dharn", "chakka jam"],
    "construction": ["construction", "nirman", "kamamule", "repair", "digging"],
}

HAZARD_DELAY: Dict[str, int] = {
    "waterlogging": 20,
    "barricade": 15,
    "accident": 30,
    "protest": 25,
    "construction": 15,
    "other": 10,
}

DETOUR_ADVICE: Dict[str, str] = {
    "corridor_baner_hinjawadi": "Use Pune-Bangalore Highway via Balewadi to bypass the blockage.",
    "corridor_ganeshkhind_road": "Use Pune University Road / Ganeshkhind alternate via Deccan Gymkhana.",
    "corridor_kharadi_bypass": "Use Nagar Road / EON bypass route to avoid Kharadi Bypass blockage.",
    "corridor_pune_mumbai_bypass": "Use Baner Road / Pune-Mumbai Highway service road as alternate.",
    "corridor_sinhagad_road": "Use Karve Road / Kothrud route to bypass Sinhagad Road blockage.",
}


def _fallback_parse(note: str, corridor_id: Optional[str]) -> DiversionGeminiSchema:
    """Deterministic keyword-based parser for Marathi / Hindi / English notes."""
    text = (note or "").lower()

    # Detect road / corridor.
    matched = None
    for entry in ROAD_CORRIDOR_MAP:
        if any(k in text for k in entry["keywords"]):
            matched = entry
            break
    if not matched:
        matched = ROAD_CORRIDOR_MAP[0]  # default to Baner

    road_name = matched["road_name"]
    resolved_corridor = corridor_id or matched["corridor_id"]

    # Detect hazard type.
    hazard_type = "other"
    for htype, kws in HAZARD_KEYWORDS.items():
        if any(k in text for k in kws):
            hazard_type = htype
            break

    delay_mins = HAZARD_DELAY[hazard_type]
    detour = DETOUR_ADVICE.get(resolved_corridor, "Follow traffic police directions.")

    return DiversionGeminiSchema(
        road_name=road_name,
        blocked_direction="both",
        hazard_type=hazard_type,  # type: ignore[arg-type]
        delay_mins=delay_mins,
        detour_advice=detour,
        affected_corridor_id=resolved_corridor,
    )


def _try_gemini(
    note: str, image_bytes: Optional[bytes]
) -> Optional[DiversionGeminiSchema]:
    """Attempt Gemini 2.5 Flash parsing. Returns None if unavailable or fails."""
    if not is_gemini_configured():
        return None
    try:
        from google import genai  # type: ignore
        from google.genai.types import GenerateContentConfig  # type: ignore
    except Exception:
        return None

    try:
        client = genai.Client(api_key=os.environ.get("GEMINI_API_KEY", ""))
        contents: List[Any] = [note]
        if image_bytes is not None:
            contents.insert(0, image_bytes)

        config = GenerateContentConfig(
            response_mime_type="application/json",
            response_schema=DiversionGeminiSchema,
            temperature=0.2,
        )
        resp = client.models.generate_content(
            model="gemini-2.5-flash",
            contents=contents,
            config=config,
        )
        text = getattr(resp, "text", "") or "{}"
        import json

        data = json.loads(text)
        return DiversionGeminiSchema(**data)
    except Exception:
        return None


class GeminiLens:
    def __init__(self, repo=None) -> None:
        self.repo = repo or shared_repo

    def parse(
        self,
        note: str,
        corridor_id: Optional[str] = None,
        lat: Optional[float] = None,
        lng: Optional[float] = None,
        image_bytes: Optional[bytes] = None,
    ) -> DiversionGeminiSchema:
        """Parse a diversion report into a structured schema.

        Tries Gemini 2.5 Flash first; falls back to the deterministic keyword
        parser when Gemini is unavailable or errors.
        """
        schema = _try_gemini(note, image_bytes)
        if schema is None:
            schema = _fallback_parse(note, corridor_id)
        return schema

    def report_diversion(
        self,
        note: str,
        corridor_id: Optional[str] = None,
        lat: Optional[float] = None,
        lng: Optional[float] = None,
        image_bytes: Optional[bytes] = None,
        source: str = "rider_ping",
    ) -> DiversionRecord:
        """Parse and persist a new diversion record."""
        schema = self.parse(note, corridor_id, lat, lng, image_bytes)

        record = DiversionRecord(
            diversion_id=f"div_{uuid.uuid4().hex[:8]}",
            road_name=schema.road_name,
            blocked_direction=schema.blocked_direction,
            hazard_type=schema.hazard_type,
            delay_mins=schema.delay_mins,
            detour_advice=schema.detour_advice,
            affected_corridor_id=schema.affected_corridor_id,
            reported_at=datetime.now(timezone.utc).isoformat(),
            source=source,  # type: ignore[arg-type]
            active=True,
        )
        self.repo.insert_diversion(record)
        return record
