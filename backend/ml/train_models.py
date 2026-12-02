"""PuneSync Stage 2 ML training pipeline.

Trains and saves two models:

* ``choke_delay_model.joblib`` — ``GradientBoostingRegressor`` predicting
  ``delay_mins`` from choke-point features.
* ``pmpml_crowd_model.joblib`` — ``RandomForestClassifier`` predicting
  ``crowd_label`` from PMPML feeder features.

Both models (plus encoder mappings/metadata) are saved into
``backend/ml/artifacts/``.

Call :func:`ensure_models_trained()` from Stage 3 microservices to auto-train
on startup when ``.joblib`` artifacts are missing.
"""

import json
import os
import sys
from typing import Tuple

import joblib
import numpy as np
import pandas as pd
from sklearn.ensemble import GradientBoostingRegressor, RandomForestClassifier
from sklearn.model_selection import train_test_split
from sklearn.metrics import mean_absolute_error, r2_score, accuracy_score, f1_score

# Make ``backend`` importable when this file is run directly:
#   cd backend && python ml/train_models.py
BACKEND_DIR = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if BACKEND_DIR not in sys.path:
    sys.path.insert(0, BACKEND_DIR)

from ml.generate_dataset import (  # noqa: E402
    CHOKES_CSV,
    PMPML_CSV,
    generate_all_datasets,
    corridor_index_map,
    route_index_map,
)

ML_DIR = os.path.dirname(os.path.abspath(__file__))
ARTIFACT_DIR = os.path.join(ML_DIR, "artifacts")

CHOKES_MODEL_PATH = os.path.join(ARTIFACT_DIR, "choke_delay_model.joblib")
PMPML_MODEL_PATH = os.path.join(ARTIFACT_DIR, "pmpml_crowd_model.joblib")
CHOKES_META_PATH = os.path.join(ARTIFACT_DIR, "choke_delay_meta.json")
PMPML_META_PATH = os.path.join(ARTIFACT_DIR, "pmpml_crowd_meta.json")

CHOKES_FEATURE_COLS = [
    "corridor_idx",
    "hour",
    "minute_bucket",
    "day_of_week",
    "is_weekend",
    "active_diversions",
    "is_raining",
]

PMPML_FEATURE_COLS = [
    "route_idx",
    "hour",
    "day_of_week",
    "is_weekend",
    "headway_mins",
    "is_raining",
]


def _ensure_artifact_dir() -> None:
    os.makedirs(ARTIFACT_DIR, exist_ok=True)


def _artifacts_exist() -> bool:
    return (
        os.path.isfile(CHOKES_MODEL_PATH)
        and os.path.isfile(PMPML_MODEL_PATH)
        and os.path.isfile(CHOKES_META_PATH)
        and os.path.isfile(PMPML_META_PATH)
    )


def train_choke_delay_model(df: pd.DataFrame) -> Tuple:
    """Train GradientBoostingRegressor for choke-point delay. Returns (model, metrics, meta)."""
    X = df[CHOKES_FEATURE_COLS]
    y = df["delay_mins"]

    X_train, X_test, y_train, y_test = train_test_split(
        X, y, test_size=0.2, random_state=42
    )

    model = GradientBoostingRegressor(
        n_estimators=200,
        learning_rate=0.1,
        max_depth=4,
        random_state=42,
    )
    model.fit(X_train, y_train)

    y_pred = model.predict(X_test)
    mae = mean_absolute_error(y_test, y_pred)
    r2 = r2_score(y_test, y_pred)

    meta = {
        "model_type": "GradientBoostingRegressor",
        "target": "delay_mins",
        "feature_columns": CHOKES_FEATURE_COLS,
        "corridor_index_map": corridor_index_map()[1],
        "metrics": {"MAE": round(float(mae), 4), "R2": round(float(r2), 4)},
    }
    return model, {"MAE": mae, "R2": r2}, meta


def train_pmpml_crowd_model(df: pd.DataFrame) -> Tuple:
    """Train RandomForestClassifier for PMPML crowd state. Returns (model, metrics, meta)."""
    X = df[PMPML_FEATURE_COLS]
    y = df["crowd_label"]

    X_train, X_test, y_train, y_test = train_test_split(
        X, y, test_size=0.2, random_state=42, stratify=y
    )

    model = RandomForestClassifier(
        n_estimators=200,
        max_depth=10,
        min_samples_leaf=2,
        random_state=42,
        n_jobs=-1,
    )
    model.fit(X_train, y_train)

    y_pred = model.predict(X_test)
    acc = accuracy_score(y_test, y_pred)
    f1 = f1_score(y_test, y_pred, average="macro")

    meta = {
        "model_type": "RandomForestClassifier",
        "target": "crowd_label",
        "feature_columns": PMPML_FEATURE_COLS,
        "class_names": ["seats", "standing", "packed"],
        "route_index_map": route_index_map()[1],
        "metrics": {"Accuracy": round(float(acc), 4), "F1_macro": round(float(f1), 4)},
    }
    return model, {"Accuracy": acc, "F1_macro": f1}, meta


def train_and_save() -> dict:
    """Generate datasets (if needed), train both models, save artifacts, return metrics."""
    # Ensure datasets exist.
    if not (os.path.isfile(CHOKES_CSV) and os.path.isfile(PMPML_CSV)):
        generate_all_datasets()

    choke_df = pd.read_csv(CHOKES_CSV)
    pmpml_df = pd.read_csv(PMPML_CSV)

    choke_model, choke_metrics, choke_meta = train_choke_delay_model(choke_df)
    pmpml_model, pmpml_metrics, pmpml_meta = train_pmpml_crowd_model(pmpml_df)

    _ensure_artifact_dir()
    joblib.dump(choke_model, CHOKES_MODEL_PATH)
    joblib.dump(pmpml_model, PMPML_MODEL_PATH)
    with open(CHOKES_META_PATH, "w", encoding="utf-8") as fh:
        json.dump(choke_meta, fh, indent=2)
    with open(PMPML_META_PATH, "w", encoding="utf-8") as fh:
        json.dump(pmpml_meta, fh, indent=2)

    return {
        "choke": choke_metrics,
        "pmpml": pmpml_metrics,
    }


def ensure_models_trained() -> dict:
    """Public helper for Stage 3: train and save if artifacts are missing.

    Returns the metrics dict. If artifacts already exist, returns their stored
    metrics without retraining.
    """
    if _artifacts_exist():
        with open(CHOKES_META_PATH, "r", encoding="utf-8") as fh:
            choke_meta = json.load(fh)
        with open(PMPML_META_PATH, "r", encoding="utf-8") as fh:
            pmpml_meta = json.load(fh)
        return {
            "choke": choke_meta["metrics"],
            "pmpml": pmpml_meta["metrics"],
            "cached": True,
        }
    return train_and_save()


def load_choke_model():
    """Load the choke-delay model and its metadata."""
    model = joblib.load(CHOKES_MODEL_PATH)
    with open(CHOKES_META_PATH, "r", encoding="utf-8") as fh:
        meta = json.load(fh)
    return model, meta


def load_pmpml_model():
    """Load the PMPML crowd model and its metadata."""
    model = joblib.load(PMPML_MODEL_PATH)
    with open(PMPML_META_PATH, "r", encoding="utf-8") as fh:
        meta = json.load(fh)
    return model, meta


if __name__ == "__main__":
    metrics = train_and_save()
    print("=" * 50)
    print("PuneSync Stage 2 — Model Training Results")
    print("=" * 50)
    print(f"Choke-delay model (GradientBoostingRegressor):")
    print(f"  MAE  = {metrics['choke']['MAE']:.4f} minutes")
    print(f"  R2   = {metrics['choke']['R2']:.4f}")
    print(f"PMPML crowd model (RandomForestClassifier):")
    print(f"  Accuracy = {metrics['pmpml']['Accuracy']:.4f}")
    print(f"  F1 (macro) = {metrics['pmpml']['F1_macro']:.4f}")
    print("=" * 50)
    print(f"Artifacts saved to: {ARTIFACT_DIR}")
