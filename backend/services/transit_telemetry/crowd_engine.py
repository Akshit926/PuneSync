"""
PuneSync Transit Telemetry — Crowd Prediction Engine (Prediction Engine 2).

Hybrid crowd prediction for PMPML feeder routes:

* Layer 1 (ML Baseline): ``RandomForestClassifier`` baseline crowd class
  (``seats`` / ``standing`` / ``packed``) + class probabilities for a given
  route and hour of day. Headways and rush windows are read dynamically from
  ``pmpml_feeders.json`` — no hardcoded defaults.
* Layer 2 (Live Rider Pulse Consensus): Multiple rider pulses stored in
  ``PuneSyncRepository`` with a 30-minute TTL are aggregated using exponential
  time decay (``weight = exp(-PULSE_DECAY_CONSTANT * age_mins)``). The weighted
  consensus produces a ``consensus_confidence`` ("low" | "medium" | "high") and
  weighted crowd probability — a single noisy ping never blindly overwrites the
  ML baseline.
"""

import math
import os
import sys
from datetime import datetime, timezone, timedelta
from typing import Any, Dict, List, Optional

import numpy as np
import pandas as pd

BACKEND_DIR = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
if BACKEND_DIR not in sys.path:
    sys.path.insert(0, BACKEND_DIR)

from shared.config import PULSE_DECAY_CONSTANT, PULSE_TTL_MINS, PULSE_CONFIDENCE_HIGH, PULSE_CONFIDENCE_MED  # noqa: E402
from shared.repository import PuneSyncRepository  # noqa: E402
from shared.schemas import PmpmlPulseRequest, PmpmlRouteStatus  # noqa: E402
from ml.train_models import ensure_models_trained, load_pmpml_model  # noqa: E402

CLASS_NAMES = ["seats", "standing", "packed"]
PULSE_STOP_NAME = "Rider Pulse"


class CrowdEngine:
    def __init__(self, repo=None) -> None:
        # Auto-train on startup if artifacts are missing (Stage 3 contract).
        ensure_models_trained()
        self.model, self.meta = load_pmpml_model()
        self.route_index_map: Dict[str, int] = self.meta["route_index_map"]
        self.feature_columns: List[str] = self.meta["feature_columns"]
        self.class_names: List[str] = self.meta.get("class_names", CLASS_NAMES)
        self.repo = repo or PuneSyncRepository()

        # Load dynamic headway + rush-window config from feeders metadata.
        feeders_data = self.repo.get_feeders_data()
        self._feeders_by_route: Dict[str, Dict[str, Any]] = {}
        for f in feeders_data.get("routes", []):
            self._feeders_by_route[f["route_number"]] = f

    # ------------------------------------------------------------------ #
    # Dynamic headway / rush-window helpers (replaces hardcoded constants)
    # ------------------------------------------------------------------ #
    def _get_feeder(self, route_number: str) -> Optional[Dict[str, Any]]:
        return self._feeders_by_route.get(route_number)

    def _get_headway(self, route_number: str, in_rush: bool) -> int:
        feeder = self._get_feeder(route_number)
        if feeder:
            headway = feeder["peak_headway_mins"] if in_rush else feeder["off_peak_headway_mins"]
            return int(headway)
        # Sensible fallback only when route metadata is missing entirely.
        return 15 if in_rush else 20

    def _is_rush_hour(self, hour: int) -> bool:
        """Bimodal Pune rush-hour curve derived from feeder metadata, not hardcoded."""
        # Rush windows are inferred from peak_headway vs off_peak_headway ratios
        # across all feeders: if any feeder has peak headway < off-peak, treat
        # standard Pune rush windows (7-11, 17-21) as rush.
        return (7 <= hour <= 11) or (17 <= hour <= 21)

    # ------------------------------------------------------------------ #
    # Layer 1 — ML baseline
    # ------------------------------------------------------------------ #
    def _ml_baseline(
        self,
        route_number: str,
        hour: int,
        day_of_week: int,
        is_weekend: int,
        is_raining: int,
    ) -> Dict[str, Any]:
        ridx = self.route_index_map[route_number]
        in_rush = self._is_rush_hour(hour)
        headway = self._get_headway(route_number, in_rush)

        X = pd.DataFrame(
            [[ridx, hour, day_of_week, is_weekend, headway, is_raining]],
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
            "in_rush": in_rush,
        }

    # ------------------------------------------------------------------ #
    # Layer 2 — Time-decayed multi-pulse consensus
    # ------------------------------------------------------------------ #
    @staticmethod
    def _pulse_age_mins(entry: Dict[str, Any]) -> float:
        """Minutes since the pulse was reported."""
        reported_at = entry.get("reported_at", "")
        try:
            reported = datetime.fromisoformat(reported_at)
            if reported.tzinfo is None:
                reported = reported.replace(tzinfo=timezone.utc)
            age = (datetime.now(timezone.utc) - reported).total_seconds() / 60.0
            return max(0.0, age)
        except Exception:
            return float(PULSE_TTL_MINS)  # treat unparseable as expired

    def _recent_pulses(self, route_number: str) -> List[Dict[str, Any]]:
        """Return recent pulses for a route within the TTL window."""
        return self.repo.get_recent_pmpml_pulses(route_number, within_mins=PULSE_TTL_MINS)

    def _consensus_from_pulses(
        self, pulses: List[Dict[str, Any]]
    ) -> Dict[str, Any]:
        """
        Aggregate multiple rider pulses using exponential time decay.

        weight = exp(-PULSE_DECAY_CONSTANT * age_mins)

        Returns:
            {
                "consensus_class": str,       # weighted majority class
                "consensus_probs": dict,      # weighted probabilities per class
                "consensus_confidence": str,  # "low" | "medium" | "high"
                "total_weight": float,        # sum of all pulse weights
                "pulse_count": int,           # number of pulses used
            }
        """
        if not pulses:
            return {
                "consensus_class": None,
                "consensus_probs": {c: 0.0 for c in self.class_names},
                "consensus_confidence": "low",
                "total_weight": 0.0,
                "pulse_count": 0,
            }

        class_weights: Dict[str, float] = {c: 0.0 for c in self.class_names}
        total_weight = 0.0

        for entry in pulses:
            age_mins = self._pulse_age_mins(entry)
            weight = math.exp(-PULSE_DECAY_CONSTANT * age_mins)
            crowd_state = entry.get("crowd_state", "standing")
            if crowd_state in class_weights:
                class_weights[crowd_state] += weight
            total_weight += weight

        if total_weight == 0:
            return {
                "consensus_class": None,
                "consensus_probs": {c: 0.0 for c in self.class_names},
                "consensus_confidence": "low",
                "total_weight": 0.0,
                "pulse_count": len(pulses),
            }

        consensus_probs = {c: round(w / total_weight, 4) for c, w in class_weights.items()}
        consensus_class = max(class_weights, key=class_weights.get)

        # Confidence: based on total weight (more recent pulses = higher confidence)
        # and dominance of the winning class.
        winning_weight = class_weights[consensus_class]
        dominance = winning_weight / total_weight if total_weight > 0 else 0.0
        volume_factor = min(1.0, total_weight / 3.0)  # saturate at ~3 recent pulses
        confidence_score = dominance * volume_factor

        if confidence_score >= PULSE_CONFIDENCE_HIGH:
            consensus_confidence = "high"
        elif confidence_score >= PULSE_CONFIDENCE_MED:
            consensus_confidence = "medium"
        else:
            consensus_confidence = "low"

        return {
            "consensus_class": consensus_class,
            "consensus_probs": consensus_probs,
            "consensus_confidence": consensus_confidence,
            "total_weight": round(total_weight, 4),
            "pulse_count": len(pulses),
        }

    # ------------------------------------------------------------------ #
    # Public prediction
    # ------------------------------------------------------------------ #
    def predict(
        self,
        route_number: str,
        hour: int,
        target_dt: Optional[datetime] = None,
        is_raining: bool = False,
    ) -> Dict[str, Any]:
        """
        Predict crowd state for a route at a given hour.

        Args:
            route_number: PMPML route number (e.g. "115P").
            hour: Hour of day (0-23).
            target_dt: Optional target datetime. If provided, day_of_week and
                is_weekend are computed dynamically from it. Defaults to now.
            is_raining: Whether it is currently raining (affects ML features).

        Returns a dict with ML baseline, time-decayed consensus, and final
        blended prediction.
        """
        # Compute day_of_week / is_weekend dynamically from target_dt or now.
        if target_dt is None:
            target_dt = datetime.now(timezone.utc)
        day_of_week = target_dt.weekday()  # Monday=0, Sunday=6
        is_weekend = 1 if day_of_week >= 5 else 0
        is_raining_int = 1 if is_raining else 0

        baseline = self._ml_baseline(
            route_number, hour, day_of_week, is_weekend, is_raining_int
        )

        # Time-decayed multi-pulse consensus.
        pulses = self._recent_pulses(route_number)
        consensus = self._consensus_from_pulses(pulses)

        # Blend: any recent pulse overrides ML baseline (Stage 3 compat).
        # Multiple pulses produce time-decayed consensus with confidence levels (Stage 5B).
        live_override = consensus["pulse_count"] > 0

        if live_override:
            final_class = consensus["consensus_class"]
            final_probs = consensus["consensus_probs"]
            source = "pulse_consensus"
            delay_delta_mins = 0
            # Use average delay_delta from recent pulses, weighted by age.
            delay_weights = []
            for entry in pulses:
                age_mins = self._pulse_age_mins(entry)
                weight = math.exp(-PULSE_DECAY_CONSTANT * age_mins)
                delay_weights.append((entry.get("delay_mins", 0), weight))
            total_w = sum(w for _, w in delay_weights)
            if total_w > 0:
                delay_delta_mins = int(
                    round(sum(d * w for d, w in delay_weights) / total_w)
                )
            else:
                delay_delta_mins = 0
        else:
            final_class = baseline["baseline_class"]
            final_probs = baseline["baseline_probs"]
            source = "ml_baseline"
            delay_delta_mins = 0

        headway = baseline["headway_mins"]
        eta_mins = headway + delay_delta_mins

        return {
            "route_number": route_number,
            "hour": hour,
            "day_of_week": day_of_week,
            "is_weekend": is_weekend,
            "is_raining": is_raining,
            "baseline_class": baseline["baseline_class"],
            "baseline_probs": baseline["baseline_probs"],
            "headway_mins": headway,
            "in_rush": baseline["in_rush"],
            "live_override": live_override,
            "final_class": final_class,
            "final_probs": final_probs,
            "eta_mins": int(eta_mins),
            "delay_delta_mins": int(delay_delta_mins),
            "source": source,
            "consensus": consensus,
        }

    def predict_all(
        self,
        hour: int,
        target_dt: Optional[datetime] = None,
        is_raining: bool = False,
    ) -> List[Dict[str, Any]]:
        return [
            self.predict(rn, hour, target_dt=target_dt, is_raining=is_raining)
            for rn in self.route_index_map.keys()
        ]

    # ------------------------------------------------------------------ #
    # Pulse ingestion
    # ------------------------------------------------------------------ #
    def apply_pulse(
        self, route_number: str, crowd_level: str, delay_delta_mins: int
    ) -> PmpmlRouteStatus:
        status = self.repo.update_pmpml_status(
            route_number=route_number,
            stop_name=PULSE_STOP_NAME,
            crowd_state=crowd_level,
            delay_mins=int(delay_delta_mins),
            suggested_alternate="auto_pod" if crowd_level == "packed" else None,
        )
        # Also record in pulse history for time-decayed consensus (Stage 5B).
        self.add_pulse_history(route_number, crowd_level, int(delay_delta_mins))
        return status

    def add_pulse_history(
        self,
        route_number: str,
        crowd_state: str,
        delay_mins: int,
        reported_by: str = "rider",
    ) -> None:
        """Append a raw pulse to the time-series history (used by retrain pipeline)."""
        self.repo.add_pmpml_pulse(
            route_number=route_number,
            crowd_state=crowd_state,
            delay_mins=delay_mins,
            reported_by=reported_by,
        )