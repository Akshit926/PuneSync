"""
PuneSync Diversion AI — Gemini 2.5 Flash Multimodal Lens (Perception Engine 3).

Parses commuter-submitted barricade/waterlogging photos and/or Marathi, Hindi,
or English notes into structured :class:`~shared.schemas.DiversionGeminiSchema`
records.

Primary mode (Gemini 2.5 Flash): used when ``GEMINI_API_KEY`` is set and
``google.genai`` is importable (Docker / Cloud Run).
Fallback mode (offline / local sandbox): deterministic keyword parser that
recognizes Marathi / Hindi / English hazard terms.

All rule data (road→corridor map, hazard keywords, delays, detour advice) is
loaded dynamically from ``backend/shared/data/diversion_rules.json`` instead of
hardcoded Python dicts. Corridor resolution also uses spatial proximity to
``choke_points.json`` when keywords aren't explicit.
"""

import json
import math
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

DATA_DIR = os.path.join(BACKEND_DIR, "shared", "data")
DIVERSION_RULES_PATH = os.path.join(DATA_DIR, "diversion_rules.json")
CHOKES_PATH = os.path.join(DATA_DIR, "choke_points.json")

EARTH_RADIUS_KM = 6371.0


def haversine_km(lat1: float, lng1: float, lat2: float, lng2: float) -> float:
    lat1_r, lng1_r = math.radians(lat1), math.radians(lng1)
    lat2_r, lng2_r = math.radians(lat2), math.radians(lng2)
    dlat = lat2_r - lat1_r
    dlng = lng2_r - lng1_r
    a = (
        math.sin(dlat / 2) ** 2
        + math.cos(lat1_r) * math.cos(lat2_r) * math.sin(dlng / 2) ** 2
    )
    c = 2 * math.asin(math.sqrt(a))
    return EARTH_RADIUS_KM * c


def _load_diversion_rules() -> Dict[str, Any]:
    with open(DIVERSION_RULES_PATH, "r", encoding="utf-8") as fh:
        return json.load(fh)


def _load_choke_points() -> List[Dict[str, Any]]:
    with open(CHOKES_PATH, "r", encoding="utf-8") as fh:
        return json.load(fh)["choke_points"]


# --------------------------------------------------------------------------- #
# Dynamic rule loading (replaces hardcoded dicts)
# --------------------------------------------------------------------------- #
def _get_road_corridor_map() -> List[Dict[str, Any]]:
    return _load_diversion_rules().get("road_corridor_map", [])


def _get_hazard_keywords() -> Dict[str, List[str]]:
    return _load_diversion_rules().get("hazard_keywords", {})


def _get_hazard_delay() -> Dict[str, int]:
    return _load_diversion_rules().get("hazard_delay", {})


def _get_detour_advice() -> Dict[str, str]:
    return _load_diversion_rules().get("detour_advice", {})


# --------------------------------------------------------------------------- #
# Spatial corridor resolution
# --------------------------------------------------------------------------- #
def _resolve_corridor_spatially(lat: Optional[float], lng: Optional[float]) -> Optional[str]:
    """Resolve affected_corridor_id from (lat, lng) proximity to choke_points.json."""
    if lat is None or lng is None:
        return None
    chokes = _load_choke_points()
    nearest = None
    nearest_dist = float("inf")
    for cp in chokes:
        d = haversine_km(lat, lng, cp["lat"], cp["lng"])
        if d < nearest_dist:
            nearest_dist = d
            nearest = cp["corridor_id"]
    # Only trust spatial resolution within 5 km
    if nearest and nearest_dist <= 5.0:
        return nearest
    return None


# --------------------------------------------------------------------------- #
# Direction inference from report text
# --------------------------------------------------------------------------- #
def _infer_blocked_direction(text: str) -> str:
    """Infer blocked_direction from report text. Defaults to 'unknown', never hardcoded 'both'."""
    t = text.lower()
    inbound_kws = ["inbound", "towards", "to", "up", "uphill"]
    outbound_kws = ["outbound", "away", "from", "down", "downhill"]
    has_inbound = any(k in t for k in inbound_kws)
    has_outbound = any(k in t for k in outbound_kws)
    if has_inbound and has_outbound:
        return "both"
    if has_inbound:
        return "inbound"
    if has_outbound:
        return "outbound"
    return "unknown"


# --------------------------------------------------------------------------- #
# Fallback parser
# --------------------------------------------------------------------------- #
def _fallback_parse(
    note: str,
    corridor_id: Optional[str],
    lat: Optional[float],
    lng: Optional[float],
) -> DiversionGeminiSchema:
    """Deterministic keyword-based parser for Marathi / Hindi / English notes."""
    text = (note or "").lower()

    # Detect road / corridor from keywords.
    matched_entry = None
    for entry in _get_road_corridor_map():
        if any(k in text for k in entry["keywords"]):
            matched_entry = entry
            break

    # Spatial fallback: resolve from lat/lng proximity to choke points.
    if not matched_entry and lat is not None and lng is not None:
        spatial_corridor = _resolve_corridor_spatially(lat, lng)
        if spatial_corridor:
            # Find the entry matching this corridor
            for entry in _get_road_corridor_map():
                if entry["corridor_id"] == spatial_corridor:
                    matched_entry = entry
                    break

    if not matched_entry:
        matched_entry = _get_road_corridor_map()[0] if _get_road_corridor_map() else None

    road_name = matched_entry["road_name"] if matched_entry else "Unknown Road"
    resolved_corridor = corridor_id or (matched_entry["corridor_id"] if matched_entry else "corridor_unknown")

    # Detect hazard type.
    hazard_type = "other"
    for htype, kws in _get_hazard_keywords().items():
        if any(k in text for k in kws):
            hazard_type = htype
            break

    delay_mins = _get_hazard_delay().get(hazard_type, 10)
    detour = _get_detour_advice().get(resolved_corridor, "Follow traffic police directions.")
    blocked_direction = _infer_blocked_direction(text)

    return DiversionGeminiSchema(
        road_name=road_name,
        blocked_direction=blocked_direction,
        hazard_type=hazard_type,  # type: ignore[arg-type]
        delay_mins=delay_mins,
        detour_advice=detour,
        affected_corridor_id=resolved_corridor,
    )


# --------------------------------------------------------------------------- #
# Gemini attempt
# --------------------------------------------------------------------------- #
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
        import json as _json

        data = _json.loads(text)
        return DiversionGeminiSchema(**data)
    except Exception:
        return None


# --------------------------------------------------------------------------- #
# GeminiLens
# --------------------------------------------------------------------------- #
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
            schema = _fallback_parse(note, corridor_id, lat, lng)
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
