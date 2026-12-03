"""
PuneSync Traffic Prediction — Delay Predictor (Prediction Engine 1).

Hybrid delay formula::

    predicted_delay = ML_baseline_delay(corridor, hour, minute_bucket,
                                         day_of_week, active_diversions)
                    + sum(diversion.delay_mins * exp(-DECAY * age_hours))

for active diversions affecting that corridor.

Also provides a departure-optimization sweep that evaluates
``T - 25m``, ``T - 15m``, ``T``, ``T + 15m`` (configurable via config) and
selects the departure timestamp that minimizes total travel time.

All constants (decay, departure offsets) are loaded from shared/config.py.
day_of_week / is_weekend are computed dynamically from travel_date.
"""

import math
import os
import sys
from datetime import datetime, timezone, timedelta
from typing import Any, Dict, List, Optional, Tuple

import numpy as np
import pandas as pd

BACKEND_DIR = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
if BACKEND_DIR not in sys.path:
    sys.path.insert(0, BACKEND_DIR)

from shared.config import DEPARTURE_OFFSETS, PULSE_DECAY_CONSTANT  # noqa: E402
from shared.repository import PuneSyncRepository  # noqa: E402
from ml.train_models import ensure_models_trained, load_choke_model  # noqa: E402

# Diversion age decay constant (configurable via env PULSE_DECAY_CONSTANT).
DECAY_CONSTANT = PULSE_DECAY_CONSTANT


class DelayPredictor:
    def __init__(self, repo=None) -> None:
        ensure_models_trained()
        self.model, self.meta = load_choke_model()
        self.corridor_index_map: Dict[str, int] = self.meta["corridor_index_map"]
        self.feature_columns: List[str] = self.meta["feature_columns"]
        self.repo = repo or PuneSyncRepository()

    # ------------------------------------------------------------------ #
    # Helpers
    # ------------------------------------------------------------------ #
    @staticmethod
    def _parse_travel_date(travel_date: Optional[str]) -> datetime:
        """Parse travel_date (YYYY-MM-DD) or default to now."""
        if travel_date:
            try:
                return datetime.strptime(travel_date, "%Y-%m-%d").replace(
                    tzinfo=timezone.utc
                )
            except (ValueError, TypeError):
                pass
        return datetime.now(timezone.utc)

    @staticmethod
    def _day_of_week_from_dt(dt: datetime) -> int:
        """Monday=0, Sunday=6."""
        return dt.weekday()

    @staticmethod
    def _is_weekend_from_dt(dt: datetime) -> int:
        return 1 if dt.weekday() >= 5 else 0

    @staticmethod
    def _add_minutes(time_str: str, delta_mins: int) -> str:
        dt = datetime.strptime(time_str, "%H:%M") + timedelta(minutes=delta_mins)
        return dt.strftime("%H:%M")

    # ------------------------------------------------------------------ #
    # Layer 1 — ML baseline delay
    # ------------------------------------------------------------------ #
    def ml_baseline(
        self,
        corridor_id: str,
        hour: int,
        minute_bucket: int,
        day_of_week: int,
        is_weekend: int,
        active_diversions: int,
        is_raining: int = 0,
    ) -> float:
        cidx = self.corridor_index_map[corridor_id]
        X = pd.DataFrame(
            [[cidx, hour, minute_bucket, day_of_week, is_weekend, active_diversions, is_raining]],
            columns=self.feature_columns,
        )
        return float(self.model.predict(X)[0])

    # ------------------------------------------------------------------ #
    # Active diversions for a corridor
    # ------------------------------------------------------------------ #
    def active_diversions_for_corridor(self, corridor_id: str) -> List[Any]:
        diversions = self.repo.list_active_diversions()
        return [d for d in diversions if d.affected_corridor_id == corridor_id]

    # ------------------------------------------------------------------ #
    # Hybrid delay = ML baseline + age-weighted active diversions
    # ------------------------------------------------------------------ #
    def hybrid_delay(
        self,
        corridor_id: str,
        hour: int,
        minute_bucket: int,
        day_of_week: int,
        is_weekend: int,
        is_raining: int = 0,
    ) -> Dict[str, Any]:
        divs = self.active_diversions_for_corridor(corridor_id)
        active_diversions = len(divs)

        now = datetime.now(timezone.utc)
        weighted_delay = 0.0
        diversion_details: List[Dict[str, Any]] = []
        for d in divs:
            try:
                reported = datetime.fromisoformat(d.reported_at)
                if reported.tzinfo is None:
                    reported = reported.replace(tzinfo=timezone.utc)
                age_hours = max(0.0, (now - reported).total_seconds() / 3600.0)
            except Exception:
                age_hours = 0.0
            # Exponential age decay: older diversions count less.
            weighted = d.delay_mins * math.exp(-DECAY_CONSTANT * age_hours)
            weighted_delay += weighted
            diversion_details.append(
                {
                    "diversion_id": d.diversion_id,
                    "road_name": d.road_name,
                    "hazard_type": d.hazard_type,
                    "delay_mins": d.delay_mins,
                    "age_hours": round(age_hours, 2),
                    "weighted_delay_mins": round(weighted, 2),
                }
            )

        ml_delay = self.ml_baseline(
            corridor_id, hour, minute_bucket, day_of_week, is_weekend, active_diversions, is_raining
        )
        total_delay = ml_delay + weighted_delay

        return {
            "corridor_id": corridor_id,
            "hour": hour,
            "ml_baseline_delay_mins": round(ml_delay, 2),
            "weighted_diversion_delay_mins": round(weighted_delay, 2),
            "total_predicted_delay_mins": round(total_delay, 2),
            "active_diversions": active_diversions,
            "diversions": diversion_details,
        }

    # ------------------------------------------------------------------ #
    # Departure optimization sweep
    # ------------------------------------------------------------------ #
    def optimize_departure(
        self,
        requested_departure: str,
        corridor_id: str,
        base_travel_mins: int,
        day_of_week: int = 1,
        is_weekend: int = 0,
        is_raining: int = 0,
        travel_date: Optional[str] = None,
        offsets: Optional[List[int]] = None,
    ) -> Dict[str, Any]:
        """
        Evaluate candidate departures and return the one minimizing total time.

        Candidate offsets come from config.DEPARTURE_OFFSETS (default: [-25, -15, 0, 15]).
        day_of_week / is_weekend are computed dynamically from travel_date when
        provided; otherwise the explicit parameters are used.
        """
        # Compute day_of_week / is_weekend dynamically from travel_date.
        if travel_date:
            dt = self._parse_travel_date(travel_date)
            day_of_week = self._day_of_week_from_dt(dt)
            is_weekend = self._is_weekend_from_dt(dt)

        candidate_offsets = offsets if offsets is not None else DEPARTURE_OFFSETS

        candidates = [(f"T {delta:+d}m", delta) for delta in candidate_offsets]

        results: List[Dict[str, Any]] = []
        for label, delta in candidates:
            cand_time = self._add_minutes(requested_departure, delta)
            hour = int(cand_time.split(":")[0])
            minute = int(cand_time.split(":")[1])
            minute_bucket = (minute // 15) * 15

            hd = self.hybrid_delay(
                corridor_id, hour, minute_bucket, day_of_week, is_weekend, is_raining
            )
            total_time = base_travel_mins + hd["total_predicted_delay_mins"]

            results.append(
                {
                    "label": label,
                    "delta_mins": delta,
                    "departure_time": cand_time,
                    "hour": hour,
                    "minute_bucket": minute_bucket,
                    "predicted_delay_mins": hd["total_predicted_delay_mins"],
                    "total_travel_mins": round(total_time, 2),
                }
            )

        best = min(results, key=lambda r: r["total_travel_mins"])
        return {
            "requested_departure": requested_departure,
            "best_departure": best["departure_time"],
            "best_label": best["label"],
            "best_delta_mins": best["delta_mins"],
            "candidates": results,
        }