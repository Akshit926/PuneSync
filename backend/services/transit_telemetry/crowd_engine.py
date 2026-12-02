"""PuneSync Transit Telemetry — Crowd Prediction Engine (Prediction Engine 2).

Hybrid crowd prediction for PMPML feeder routes:

* Layer 1 (ML Baseline): ``RandomForestClassifier`` baseline crowd class
  (``seats`` / ``standing`` / ``packed``) + class probabilities for a given
  route and hour of day.
* Layer 2 (Live Rider Pulse Override): 1-tap rider pulses stored in
  ``PuneSyncRepository`` with a 30-minute TTL. A recent live report overrides
  the ML baseline and adjusts ``eta_mins`` by the reported ``delay_delta_mins``.
"""

import os
import sys
from datetime import datetime, timezone, timedelta
from typing import Any, Dict, List, Optional

import numpy as np
import pandas as pd

BACKEND_DIR = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
if BACKEND_DIR not in sys.path:
    sys.path.insert(0, BACKEND_DIR)

from shared.repository import PuneSyncRepository  # noqa: E402
from shared.schemas import PmpmlPulseRequest, PmpmlRouteStatus  # noqa: E402
from ml.train_models import ensure_models_trained, load_pmpml_model  # noqa: E402

CLASS_NAMES = ["seats", "standing", "packed"]
PULSE_TTL_MINS = 30
PULSE_STOP_NAME = "Rider Pulse"

# Approximate peak headway (mins) per route when live headway is unknown.
# Sourced from backend/shared/data/pmpml_feeders.json (peak_headway_mins).
DEFAULT_PEAK_HEADWAY = {
    "115P": 10,
    "204": 12,
    "158": 10,
    "333": 20,
}
DEFAULT_OFFPEAK_HEADWAY = {
    "115P": 20,
    "204": 25,
    "158": 20,
    "333": 40,
}

# Pune bimodal rush-hour windows.
RUSH_HOURS = set(list(range(7, 11)) + list(range(17, 21)))


class CrowdEngine:
    def __init__(self, repo=None) -> None:
        # Auto-train on startup if artifacts are missing (Stage 3 contract).
        ensure_models_trained()
        self.model, self.meta = load_pmpml_model()
        self.route_index_map: Dict[str, int] = self.meta["route_index_map"]
        self.feature_columns: List[str] = self.meta["feature_columns"]
        self.class_names: List[str] = self.meta.get("class_names", CLASS_NAMES)
        self.repo = repo or PuneSyncRepository()

    # ------------------------------------------------------------------ #
    # Layer 1 — ML baseline
    # ------------------------------------------------------------------ #
    def _ml_baseline(self, route_number: str, hour: int) -> Dict[str, Any]:
        ridx = self.route_index_map[route_number]
        in_rush = hour in RUSH_HOURS
        headway = DEFAULT_PEAK_HEADWAY.get(route_number, 15) if in_rush else DEFAULT_OFFPEAK_HEADWAY.get(route_number, 20)
        headway = int(max(5, headway + np.random.randint(-2, 3)))

        X = pd.DataFrame(
            [[ridx, hour, 1, 0, headway, 0]],  # Tuesday, weekday, not raining
            columns=self.feature_columns,
        )
        proba = self.model.predict_proba(X)[0]
        baseline_idx = int(np.argmax(proba))
        baseline_class = self.class_names[baseline_idx]
        baseline_probs = {self.class_names[i]: float(p) for i, p in enumerate(proba)}
        return {
            "baseline_class": baseline_class,
            "baseline_probs": baseline_probs,
            "headway_mins": headway,
        }

    # ------------------------------------------------------------------ #
    # Layer 2 — Live rider pulse override
    # ------------------------------------------------------------------ #
    @staticmethod
    def _within_ttl(last_updated_str: Optional[str]) -> bool:
        if not last_updated_str:
            return False
        try:
            lu = datetime.fromisoformat(last_updated_str)
            if lu.tzinfo is None:
                lu = lu.replace(tzinfo=timezone.utc)
            return (datetime.now(timezone.utc) - lu) < timedelta(minutes=PULSE_TTL_MINS)
        except Exception:
            return False

    def _live_pulse(self, route_number: str) -> Optional[Dict[str, Any]]:
        status = self.repo.get_pmpml_status(route_number, PULSE_STOP_NAME)
        if status is None or not self._within_ttl(status.last_updated):
            return None
        return {
            "crowd_state": status.crowd_state,
            "delay_mins": status.delay_mins,
            "last_updated": status.last_updated,
        }

    # ------------------------------------------------------------------ #
    # Public prediction
    # ------------------------------------------------------------------ #
    def predict(self, route_number: str, hour: int) -> Dict[str, Any]:
        baseline = self._ml_baseline(route_number, hour)
        pulse = self._live_pulse(route_number)

        live_override = pulse is not None
        if live_override:
            final_class = pulse["crowd_state"]
            delay_delta_mins = pulse["delay_mins"]
            source = "rider_pulse"
            final_probs = {c: 0.0 for c in self.class_names}
            if final_class in final_probs:
                final_probs[final_class] = 1.0
        else:
            final_class = baseline["baseline_class"]
            delay_delta_mins = 0
            source = "ml_baseline"
            final_probs = baseline["baseline_probs"]

        headway = baseline["headway_mins"]
        eta_mins = headway + delay_delta_mins

        return {
            "route_number": route_number,
            "hour": hour,
            "baseline_class": baseline["baseline_class"],
            "baseline_probs": baseline["baseline_probs"],
            "live_override": live_override,
            "final_class": final_class,
            "final_probs": final_probs,
            "eta_mins": int(eta_mins),
            "delay_delta_mins": int(delay_delta_mins),
            "source": source,
            "headway_mins": headway,
        }

    def predict_all(self, hour: int) -> List[Dict[str, Any]]:
        return [self.predict(rn, hour) for rn in self.route_index_map.keys()]

    # ------------------------------------------------------------------ #
    # Pulse ingestion
    # ------------------------------------------------------------------ #
    def apply_pulse(self, route_number: str, crowd_level: str, delay_delta_mins: int) -> PmpmlRouteStatus:
        return self.repo.update_pmpml_status(
            route_number=route_number,
            stop_name=PULSE_STOP_NAME,
            crowd_state=crowd_level,
            delay_mins=int(delay_delta_mins),
            suggested_alternate="auto_pod" if crowd_level == "packed" else None,
        )
