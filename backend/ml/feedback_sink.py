"""
PuneSync Auto-Learning Feature Sink (Stage 6).

Non-blocking helper functions called via FastAPI ``BackgroundTasks`` that write
ground-truth telemetry into ``ml_feedback_logs`` for continuous ML retraining.

Two sinks:

* :func:`log_trip_outcome_feedback` — choke-point delay feedback from completed
  trips (model_target="choke").
* :func:`log_crowd_consensus_feedback` — crowd-state consensus feedback from
  PMPML rider pulses (model_target="crowd").
"""

import json
import os
import sys
from datetime import datetime, timezone
from typing import Any, Dict, List, Optional

BACKEND_DIR = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if BACKEND_DIR not in sys.path:
    sys.path.insert(0, BACKEND_DIR)

from shared.repository import PuneSyncRepository  # noqa: E402
from shared.config import PULSE_TTL_MINS  # noqa: E402


def _utc_now() -> str:
    return datetime.now(timezone.utc).isoformat()


def _extract_choke_feature_vector(
    trip_record: Dict[str, Any],
    repo: PuneSyncRepository,
) -> Optional[Dict[str, Any]]:
    """
    Extract the exact choke-point feature vector from a trip record.

    Returns None if the trip lacks required fields (corridor_id, departure_time).
    """
    corridor_id = trip_record.get("corridor_id")
    if not corridor_id:
        return None

    # Lazy import to avoid circular dependency at module load time.
    from ml.generate_dataset import corridor_index_map  # noqa: E402

    _, corridor_idx_map = corridor_index_map()
    if corridor_id not in corridor_idx_map:
        return None

    departure_time = trip_record.get("departure_time", "09:00")
    try:
        hour = int(departure_time.split(":")[0])
    except (ValueError, AttributeError, IndexError):
        hour = 9

    travel_date = trip_record.get("travel_date")
    if travel_date:
        try:
            dt = datetime.strptime(travel_date, "%Y-%m-%d")
            day_of_week = dt.weekday()
            is_weekend = 1 if day_of_week >= 5 else 0
        except ValueError:
            day_of_week = 1
            is_weekend = 0
    else:
        day_of_week = 1
        is_weekend = 0

    active_diversions = len(repo.list_active_diversions())
    is_raining = int(trip_record.get("is_raining", 0))

    return {
        "corridor_idx": corridor_idx_map[corridor_id],
        "hour": hour,
        "minute_bucket": 0,
        "day_of_week": day_of_week,
        "is_weekend": is_weekend,
        "active_diversions": active_diversions,
        "is_raining": is_raining,
    }


def log_trip_outcome_feedback(
    repo: PuneSyncRepository,
    trip_record: Dict[str, Any],
    actual_duration_mins: int,
) -> Optional[str]:
    """
    Log ground-truth choke-point delay feedback from a completed trip.

    Extracts the feature vector (corridor_idx, hour, minute_bucket,
    day_of_week, is_weekend, active_diversions, is_raining) and the
    ground-truth ``actual_delay_mins`` (= actual_duration_mins - baseline),
    writing a weighted training row (sample_weight=2.5) into
    ``ml_feedback_logs`` with ``model_target="choke"``.

    Returns the feedback log ID, or None if the trip lacks required fields.
    """
    features = _extract_choke_feature_vector(trip_record, repo)
    if features is None:
        return None

    baseline_delay = float(trip_record.get("baseline_delay_mins", 0))
    actual_delay_mins = max(0, actual_duration_mins - baseline_delay)

    entry = {
        "model_target": "choke",
        "features": features,
        "actual_delay_mins": float(actual_delay_mins),
        "sample_weight": 2.5,
        "ingested": False,
        "timestamp": _utc_now(),
        "source_trip_id": trip_record.get("trip_id", "unknown"),
        "source": "trip_completion",
    }

    return repo.append_ml_feedback(entry)


def log_crowd_consensus_feedback(
    repo: PuneSyncRepository,
    route_no: str,
    consensus_label: str,
    confidence: str,
) -> Optional[str]:
    """
    Log high-confidence crowd-state observations into ``ml_feedback_logs``.

    Writes a feedback row with ``model_target="crowd"`` containing the
    consensus crowd label and confidence level for a given PMPML route.

    Returns the feedback log ID, or None if the label is invalid.
    """
    from ml.generate_dataset import route_index_map  # noqa: E402

    _, route_idx_map = route_index_map()
    if route_no not in route_idx_map:
        return None

    crowd_label_map = {"seats": 0, "standing": 1, "packed": 2}
    if consensus_label not in crowd_label_map:
        return None

    entry = {
        "model_target": "crowd",
        "features": {
            "route_idx": route_idx_map[route_no],
            "hour": datetime.now(timezone.utc).hour,
            "day_of_week": datetime.now(timezone.utc).weekday(),
            "is_weekend": 1 if datetime.now(timezone.utc).weekday() >= 5 else 0,
            "headway_mins": 15,
            "is_raining": 0,
        },
        "crowd_label": crowd_label_map[consensus_label],
        "confidence": confidence,
        "sample_weight": 2.5 if confidence == "high" else 1.0,
        "ingested": False,
        "timestamp": _utc_now(),
        "source_route_no": route_no,
        "source": "crowd_consensus",
    }

    return repo.append_ml_feedback(entry)
