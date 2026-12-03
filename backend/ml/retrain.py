"""
PuneSync Continuous ML Retrain Pipeline (Stage 5B + Stage 6).

``retrain_from_live_telemetry(repository)``:

1. Extracts newly accumulated ``pmpml_pulse_history``, ``live_diversions``,
   and completed ``active_trips`` from ``PuneSyncRepository``.
2. Pulls un-ingested rows from ``ml_feedback_logs`` (the auto-learning
   feature sink written by ``ml/feedback_sink.py``).
3. Merges feedback rows onto the baseline training datasets with sample
   weights for fresh real-world telemetry.
4. Re-runs ``train_models()`` cleanly, hot-reloads the updated ``.joblib``
   models into ``DelayPredictor`` and ``CrowdEngine`` in memory without
   restarting the server.
5. Marks feedback rows as ingested and records the new model version +
   metrics into ``ml_model_registry``.

Returns updated validation metrics (``new_mae``, ``new_r2``,
``new_accuracy``, ``samples_added``).
"""

import json
import os
import sys
from datetime import datetime, timezone
from typing import Any, Dict, List, Optional, Tuple

import joblib
import numpy as np
import pandas as pd

BACKEND_DIR = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if BACKEND_DIR not in sys.path:
    sys.path.insert(0, BACKEND_DIR)

from shared.repository import PuneSyncRepository  # noqa: E402
from ml.train_models import (  # noqa: E402
    train_and_save,
    load_choke_model,
    load_pmpml_model,
    CHOKES_MODEL_PATH,
    PMPML_MODEL_PATH,
    CHOKES_META_PATH,
    PMPML_META_PATH,
    ARTIFACT_DIR,
)
from ml.generate_dataset import (  # noqa: E402
    CHOKES_CSV,
    PMPML_CSV,
    corridor_index_map,
    route_index_map,
)

# In-memory hot-reload handles for the running engines.
_hot_choke_model: Optional[Tuple[Any, Dict[str, Any]]] = None
_hot_pmpml_model: Optional[Tuple[Any, Dict[str, Any]]] = None


def _load_csv(path: str) -> pd.DataFrame:
    if os.path.isfile(path):
        return pd.read_csv(path)
    return pd.DataFrame()


def _save_csv(df: pd.DataFrame, path: str) -> None:
    os.makedirs(os.path.dirname(path), exist_ok=True)
    df.to_csv(path, index=False)


def _extract_choke_feedback_rows(repo: PuneSyncRepository) -> List[Dict[str, Any]]:
    """
    Extract choke-point delay feedback from completed active_trips and
    live_diversions. Each completed trip with a corridor_id and total_time_mins
    becomes a feedback row.
    """
    rows: List[Dict[str, Any]] = []
    corridor_idx_map = corridor_index_map()[1]

    for trip in repo.list_active_trips():
        if trip.get("status") not in ("completed", "planned"):
            continue
        corridor_id = trip.get("corridor_id")
        if not corridor_id or corridor_id not in corridor_idx_map:
            continue
        total_time = trip.get("total_time_mins")
        if total_time is None:
            continue
        # Use total_time as the observed delay proxy (baseline + delay).
        rows.append(
            {
                "corridor_idx": corridor_idx_map[corridor_id],
                "hour": int(trip.get("departure_time", "09:00").split(":")[0]),
                "minute_bucket": 0,
                "day_of_week": 1,
                "is_weekend": 0,
                "active_diversions": len(repo.list_active_diversions()),
                "is_raining": 0,
                "delay_mins": float(total_time),
                "_source": "live_trip",
            }
        )

    # Diversions also contribute delay feedback.
    for div in repo.list_active_diversions():
        corridor_id = div.affected_corridor_id
        if corridor_id not in corridor_idx_map:
            continue
        rows.append(
            {
                "corridor_idx": corridor_idx_map[corridor_id],
                "hour": 9,
                "minute_bucket": 0,
                "day_of_week": 1,
                "is_weekend": 0,
                "active_diversions": 1,
                "is_raining": 0,
                "delay_mins": float(div.delay_mins),
                "_source": "live_diversion",
            }
        )

    return rows


def _extract_crowd_feedback_rows(repo: PuneSyncRepository) -> List[Dict[str, Any]]:
    """
    Extract crowd-state feedback from pmpml_pulse_history. Each pulse becomes
    a feedback row with the reported crowd_state as the label.
    """
    rows: List[Dict[str, Any]] = []
    route_idx_map = route_index_map()[1]

    crowd_label_map = {"seats": 0, "standing": 1, "packed": 2}

    for key, history in repo.pmpml_pulse_history.items():
        # key is "route_number::PulseHistory"
        route_number = key.split("::")[0]
        if route_number not in route_idx_map:
            continue
        for entry in history:
            crowd_state = entry.get("crowd_state", "standing")
            if crowd_state not in crowd_label_map:
                continue
            reported_at = entry.get("reported_at", "")
            try:
                reported = datetime.fromisoformat(reported_at)
                if reported.tzinfo is None:
                    reported = reported.replace(tzinfo=timezone.utc)
                hour = reported.hour
                day_of_week = reported.weekday()
                is_weekend = 1 if day_of_week >= 5 else 0
            except Exception:
                hour = 9
                day_of_week = 1
                is_weekend = 0

            rows.append(
                {
                    "route_idx": route_idx_map[route_number],
                    "hour": hour,
                    "day_of_week": day_of_week,
                    "is_weekend": is_weekend,
                    "headway_mins": 15,
                    "is_raining": 0,
                    "crowd_label": crowd_label_map[crowd_state],
                    "_source": "live_pulse",
                }
            )

    return rows


def _extract_ml_feedback_rows(repo: PuneSyncRepository) -> Tuple[List[Dict], List[Dict]]:
    """
    Extract un-ingested feedback rows from ml_feedback_logs.

    Returns (choke_rows, crowd_rows) where each row is a dict with the
    feature columns needed for training plus a ``sample_weight`` field.
    """
    choke_rows: List[Dict[str, Any]] = []
    crowd_rows: List[Dict[str, Any]] = []

    feedback = repo.fetch_uningested_feedback(limit=10000)
    for entry in feedback:
        model_target = entry.get("model_target")
        features = entry.get("features", {})
        sample_weight = entry.get("sample_weight", 1.0)

        if model_target == "choke":
            # Features: corridor_idx, hour, minute_bucket, day_of_week,
            #           is_weekend, active_diversions, is_raining
            # Target: actual_delay_mins
            delay = entry.get("actual_delay_mins")
            if delay is None:
                continue
            row = dict(features)
            row["delay_mins"] = float(delay)
            row["sample_weight"] = float(sample_weight)
            row["_source"] = "ml_feedback"
            choke_rows.append(row)

        elif model_target == "crowd":
            # Features: route_idx, hour, day_of_week, is_weekend,
            #           headway_mins, is_raining
            # Target: crowd_label
            label = entry.get("crowd_label")
            if label is None:
                continue
            row = dict(features)
            row["crowd_label"] = int(label)
            row["sample_weight"] = float(sample_weight)
            row["_source"] = "ml_feedback"
            crowd_rows.append(row)

    return choke_rows, crowd_rows


def retrain_from_live_telemetry(repo: Optional[PuneSyncRepository] = None) -> Dict[str, Any]:
    """
    Retrain both ML models using live repository telemetry appended to the
    baseline datasets, then hot-reload the updated models in memory.

    Also pulls un-ingested rows from ml_feedback_logs, merges them with
    baseline CSVs using sample weights, marks them as ingested, and
    records the new model version + metrics into ml_model_registry.

    Returns:
        {
            "new_mae": float,
            "new_r2": float,
            "new_accuracy": float,
            "samples_added": int,
            "choke_samples_added": int,
            "crowd_samples_added": int,
            "feedback_samples_added": int,
            "hot_reloaded": bool,
            "model_registered": bool,
        }
    """
    repo = repo or PuneSyncRepository()

    # --- Extract live feedback rows ---
    choke_feedback = _extract_choke_feedback_rows(repo)
    crowd_feedback = _extract_crowd_feedback_rows(repo)

    # --- Extract un-ingested ML feedback from feature sink ---
    ml_choke_rows, ml_crowd_rows = _extract_ml_feedback_rows(repo)
    ml_choke_count = len(ml_choke_rows)
    ml_crowd_count = len(ml_crowd_rows)

    choke_feedback.extend(ml_choke_rows)
    crowd_feedback.extend(ml_crowd_rows)

    choke_samples_added = len(choke_feedback)
    crowd_samples_added = len(crowd_feedback)
    total_added = choke_samples_added + crowd_samples_added
    feedback_samples_added = ml_choke_count + ml_crowd_count

    # --- Append to baseline datasets with sample weights ---
    choke_df = _load_csv(CHOKES_CSV)
    pmpml_df = _load_csv(PMPML_CSV)

    if choke_feedback:
        choke_fb_df = pd.DataFrame(choke_feedback)
        # Drop the internal _source column before saving.
        save_cols = [c for c in choke_fb_df.columns if c != "_source"]
        choke_fb_df = choke_fb_df[save_cols]
        choke_df = pd.concat([choke_df, choke_fb_df], ignore_index=True)
        _save_csv(choke_df, CHOKES_CSV)

    if crowd_feedback:
        crowd_fb_df = pd.DataFrame(crowd_feedback)
        save_cols = [c for c in crowd_fb_df.columns if c != "_source"]
        crowd_fb_df = crowd_fb_df[save_cols]
        pmpml_df = pd.concat([pmpml_df, crowd_fb_df], ignore_index=True)
        _save_csv(pmpml_df, PMPML_CSV)

    # --- Re-train models ---
    metrics = train_and_save()

    # --- Mark feedback as ingested ---
    ingested_ids: List[str] = []
    for entry in repo.fetch_uningested_feedback(limit=10000):
        fid = entry.get("feedback_id")
        if fid:
            repo.mark_feedback_ingested(fid)
            ingested_ids.append(fid)

    # --- Hot-reload updated models into memory ---
    global _hot_choke_model, _hot_pmpml_model
    try:
        _hot_choke_model = load_choke_model()
        _hot_pmpml_model = load_pmpml_model()
        hot_reloaded = True
    except Exception:
        hot_reloaded = False

    # --- Register new model versions in ml_model_registry ---
    model_registered = False
    try:
        choke_meta_path = CHOKES_META_PATH
        pmpml_meta_path = PMPML_META_PATH

        with open(choke_meta_path, "r", encoding="utf-8") as fh:
            choke_meta = json.load(fh)
        with open(pmpml_meta_path, "r", encoding="utf-8") as fh:
            pmpml_meta = json.load(fh)

        version = datetime.now(timezone.utc).strftime("%Y%m%d_%H%M%S")

        repo.register_model_version(
            model_target="choke",
            version=version,
            metrics=choke_meta.get("metrics", {}),
            artifact_path=CHOKES_MODEL_PATH,
            is_active=True,
        )
        repo.register_model_version(
            model_target="crowd",
            version=version,
            metrics=pmpml_meta.get("metrics", {}),
            artifact_path=PMPML_MODEL_PATH,
            is_active=True,
        )
        model_registered = True
    except Exception:
        model_registered = False

    return {
        "new_mae": metrics["choke"]["MAE"],
        "new_r2": metrics["choke"]["R2"],
        "new_accuracy": metrics["pmpml"]["Accuracy"],
        "samples_added": total_added,
        "choke_samples_added": choke_samples_added,
        "crowd_samples_added": crowd_samples_added,
        "feedback_samples_added": feedback_samples_added,
        "hot_reloaded": hot_reloaded,
        "model_registered": model_registered,
    }


def get_hot_choke_model():
    """Return the hot-reloaded choke model, or fall back to disk-loaded model."""
    if _hot_choke_model is not None:
        return _hot_choke_model
    return load_choke_model()


def get_hot_pmpml_model():
    """Return the hot-reloaded PMPML model, or fall back to disk-loaded model."""
    if _hot_pmpml_model is not None:
        return _hot_pmpml_model
    return load_pmpml_model()
