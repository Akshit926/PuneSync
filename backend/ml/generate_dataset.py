"""Deterministic Pune training-dataset generator for Stage 2.

Reads reference metadata from ``backend/shared/data/choke_points.json`` and
``backend/shared/data/pmpml_feeders.json`` so corridor IDs and route numbers
match Stage 1 exactly. Generates two seeded CSVs into ``backend/ml/data/``:

* ``pune_choke_history.csv``  (10,000 rows) — features + ``delay_mins`` target
* ``pmpml_crowd_history.csv`` (8,000 rows)  — features + ``crowd_label`` target

All generation is deterministic via ``np.random.seed(42)``.
"""

import json
import os
from typing import Dict, List, Tuple

import numpy as np
import pandas as pd

# --------------------------------------------------------------------------- #
# Paths
# --------------------------------------------------------------------------- #
ML_DIR = os.path.dirname(os.path.abspath(__file__))
BACKEND_DIR = os.path.dirname(ML_DIR)
SHARED_DATA_DIR = os.path.join(BACKEND_DIR, "shared", "data")
ML_DATA_DIR = os.path.join(ML_DIR, "data")

CHOKES_PATH = os.path.join(SHARED_DATA_DIR, "choke_points.json")
FEEDERS_PATH = os.path.join(SHARED_DATA_DIR, "pmpml_feeders.json")

CHOKES_CSV = os.path.join(ML_DATA_DIR, "pune_choke_history.csv")
PMPML_CSV = os.path.join(ML_DATA_DIR, "pmpml_crowd_history.csv")

# Rush-hour windows (Pune bimodal curve) used for the delay curve multiplier.
MORNING_PEAK_START, MORNING_PEAK_END = 8, 10   # 08:00–10:45
EVENING_PEAK_START, EVENING_PEAK_END = 17, 20  # 17:30–20:30

WEEKEND_REDUCTION = 0.55   # ~45% lower delay on weekends
RAIN_MULTIPLIER = 1.30     # +30% delay when raining

np.random.seed(42)


# --------------------------------------------------------------------------- #
# Reference-data loaders
# --------------------------------------------------------------------------- #
def _load_choke_points() -> List[dict]:
    with open(CHOKES_PATH, "r", encoding="utf-8") as fh:
        return json.load(fh)["choke_points"]


def _load_feeders() -> List[dict]:
    with open(FEEDERS_PATH, "r", encoding="utf-8") as fh:
        return json.load(fh)["routes"]


def corridor_index_map() -> Tuple[List[str], Dict[str, int]]:
    """Return (ordered corridor_ids, {corridor_id: idx}) from choke_points.json."""
    chokes = _load_choke_points()
    corridor_ids = sorted({c["corridor_id"] for c in chokes})
    return corridor_ids, {cid: i for i, cid in enumerate(corridor_ids)}


def route_index_map() -> Tuple[List[str], Dict[str, int]]:
    """Return (ordered route_numbers, {route_number: idx}) from pmpml_feeders.json."""
    feeders = _load_feeders()
    route_numbers = sorted({f["route_number"] for f in feeders})
    return route_numbers, {rn: i for i, rn in enumerate(route_numbers)}


def choke_point_by_corridor() -> Dict[str, dict]:
    """Return {corridor_id: choke_point_dict} using the first entry per corridor."""
    chokes = _load_choke_points()
    result: Dict[str, dict] = {}
    for c in chokes:
        result.setdefault(c["corridor_id"], c)
    return result


def feeder_by_route() -> Dict[str, dict]:
    """Return {route_number: feeder_dict} from pmpml_feeders.json."""
    feeders = _load_feeders()
    return {f["route_number"]: f for f in feeders}


# --------------------------------------------------------------------------- #
# Peak-window helpers
# --------------------------------------------------------------------------- #
def _in_rush_hour(hour: int) -> bool:
    """Bimodal Pune rush-hour curve."""
    return (MORNING_PEAK_START <= hour <= MORNING_PEAK_END) or (
        EVENING_PEAK_START <= hour <= EVENING_PEAK_END
    )


def _in_choke_peak(hour: int, peak_windows: List[str]) -> bool:
    """True when ``hour`` falls inside any of the choke point's peak windows."""
    for pw in peak_windows:
        start_s, end_s = pw.split("-")
        sh = int(start_s.split(":")[0])
        eh = int(end_s.split(":")[0])
        if sh <= hour < eh:
            return True
    return False


# --------------------------------------------------------------------------- #
# Dataset generators
# --------------------------------------------------------------------------- #
def generate_choke_dataset(n_rows: int = 10_000) -> pd.DataFrame:
    """Generate the choke-point delay history dataset."""
    np.random.seed(42)
    chokes = _load_choke_points()
    corridor_ids, corridor_idx = corridor_index_map()
    choke_by_corridor = choke_point_by_corridor()

    rows: List[dict] = []
    for _ in range(n_rows):
        cp = chokes[np.random.randint(len(chokes))]
        corridor_id = cp["corridor_id"]
        cidx = corridor_idx[corridor_id]

        hour = int(np.random.randint(0, 24))
        minute_bucket = int(np.random.choice([0, 15, 30, 45]))
        day_of_week = int(np.random.randint(0, 7))
        is_weekend = 1 if day_of_week >= 5 else 0
        active_diversions = int(np.random.randint(0, 4))
        is_raining = int(np.random.randint(0, 2))

        # Base delay from choke-point metadata (peak vs off-peak).
        in_peak = _in_choke_peak(hour, cp["peak_windows"])
        base_delay = (
            cp["baseline_peak_delay_mins"] if in_peak else cp["baseline_offpeak_delay_mins"]
        )

        # Bimodal rush-hour curve multiplier.
        rush_mult = 1.6 if _in_rush_hour(hour) else 0.6

        # Weekend reduction (~45%).
        weekend_mult = WEEKEND_REDUCTION if is_weekend else 1.0

        # Rain multiplier (+30%).
        rain_mult = RAIN_MULTIPLIER if is_raining else 1.0

        # Metro Line 3 diversion spike — each active diversion adds delay.
        diversion_mult = 1.0 + 0.25 * active_diversions

        delay = base_delay * rush_mult * weekend_mult * rain_mult * diversion_mult
        delay += np.random.normal(0, 1.5)  # moderate noise
        delay = float(max(0.0, round(delay, 1)))

        rows.append(
            {
                "corridor_idx": cidx,
                "hour": hour,
                "minute_bucket": minute_bucket,
                "day_of_week": day_of_week,
                "is_weekend": is_weekend,
                "active_diversions": active_diversions,
                "is_raining": is_raining,
                "delay_mins": delay,
            }
        )

    df = pd.DataFrame(rows)
    os.makedirs(ML_DATA_DIR, exist_ok=True)
    df.to_csv(CHOKES_CSV, index=False)
    return df


def generate_pmpml_dataset(n_rows: int = 8_000) -> pd.DataFrame:
    """Generate the PMPML crowd-state history dataset."""
    np.random.seed(42)
    feeders = _load_feeders()
    route_numbers, route_idx = route_index_map()
    feeder_by_route_map = feeder_by_route()

    rows: List[dict] = []
    for _ in range(n_rows):
        f = feeders[np.random.randint(len(feeders))]
        route_number = f["route_number"]
        ridx = route_idx[route_number]

        hour = int(np.random.randint(0, 24))
        day_of_week = int(np.random.randint(0, 7))
        is_weekend = 1 if day_of_week >= 5 else 0

        # Headway: peak vs off-peak from feeder metadata.
        in_rush = _in_rush_hour(hour)
        headway_mins = int(
            f["peak_headway_mins"] if in_rush else f["off_peak_headway_mins"]
        )
        # Add slight jitter so headway isn't perfectly deterministic.
        headway_mins = int(max(5, headway_mins + np.random.randint(-3, 4)))

        is_raining = int(np.random.randint(0, 2))

        # ---- Crowd-label probability model ----
        in_rush_hour = _in_rush_hour(hour)

        seats_score = 1.0
        standing_score = 0.4
        packed_score = 0.15

        if in_rush_hour:
            seats_score *= 0.15
            standing_score *= 1.8
            packed_score *= 4.5

        if is_weekend:
            seats_score *= 2.0
            standing_score *= 0.6
            packed_score *= 0.3

        if is_raining:
            seats_score *= 0.6
            standing_score *= 1.4
            packed_score *= 1.6

        # Shorter headway = more frequent buses = slightly less crowd per bus,
        # but during rush even short headways pack up.
        headway_factor = 1.0 + (headway_mins - 15) * 0.02
        packed_score *= headway_factor
        seats_score /= headway_factor

        total = seats_score + standing_score + packed_score
        probs = [seats_score / total, standing_score / total, packed_score / total]

        crowd_label = int(np.random.choice([0, 1, 2], p=probs))

        rows.append(
            {
                "route_idx": ridx,
                "hour": hour,
                "day_of_week": day_of_week,
                "is_weekend": is_weekend,
                "headway_mins": headway_mins,
                "is_raining": is_raining,
                "crowd_label": crowd_label,
            }
        )

    df = pd.DataFrame(rows)
    os.makedirs(ML_DATA_DIR, exist_ok=True)
    df.to_csv(PMPML_CSV, index=False)
    return df


def generate_all_datasets() -> Tuple[pd.DataFrame, pd.DataFrame]:
    """Generate both datasets (idempotent — overwrites existing CSVs)."""
    choke_df = generate_choke_dataset()
    pmpml_df = generate_pmpml_dataset()
    return choke_df, pmpml_df


if __name__ == "__main__":
    choke_df, pmpml_df = generate_all_datasets()
    print(f"Generated {CHOKES_CSV}: {choke_df.shape}")
    print(f"Generated {PMPML_CSV}: {pmpml_df.shape}")
