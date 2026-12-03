"""
PuneSync repository layer — dual-mode persistence (Firestore + in-memory).

The :class:`PuneSyncRepository` is thread-safe and works in two modes:

* **Firestore mode** — when ``FIREBASE_CREDENTIALS_PATH`` points to a valid
  service-account JSON, ``firebase_admin`` is initialised and
  ``auto_pods``, ``pmpml_status``, ``live_diversions`` and ``active_trips``
  are persisted to Firestore.
* **In-memory fallback mode** — when no credentials are available, an identical
  in-memory state store is used, seeded from ``backend/shared/data/demo_seed.json``.

Demo seed data (pods, diversions) is now externalized in ``demo_seed.json``
instead of being hardcoded in Python.

Later stages (microservices) depend only on this class, so swapping the
underlying storage is transparent.
"""

import json
import os
import threading
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Dict, List, Optional

from shared.config import FIREBASE_CREDENTIALS_PATH, is_firebase_configured
from shared.schemas import (
    AutoPod,
    DiversionRecord,
    PmpmlRouteStatus,
    UserProfile,
)

DATA_DIR = Path(__file__).resolve().parent / "data"
DEMO_SEED_PATH = DATA_DIR / "demo_seed.json"

# Collections persisted in both modes.
COLLECTION_AUTO_PODS = "auto_pods"
COLLECTION_PMPML_STATUS = "pmpml_status"
COLLECTION_LIVE_DIVERSIONS = "live_diversions"
COLLECTION_ACTIVE_TRIPS = "active_trips"
COLLECTION_USER_PROFILES = "user_profiles"
COLLECTION_PMPML_PULSE_HISTORY = "pmpml_pulse_history"


def _utc_now() -> str:
    return datetime.now(timezone.utc).isoformat()


def _load_json(name: str) -> Any:
    with open(DATA_DIR / name, "r", encoding="utf-8") as fh:
        return json.load(fh)


def _load_demo_seed() -> Dict[str, Any]:
    with open(DEMO_SEED_PATH, "r", encoding="utf-8") as fh:
        return json.load(fh)


class PuneSyncRepository:
    """Thread-safe repository with dual-mode persistence."""

    def __init__(self) -> None:
        self._lock = threading.RLock()
        self._use_firestore = False
        self._db = None

        # Reference (read-only) datasets loaded from JSON.
        self.metro_data: Dict[str, Any] = {}
        self.feeders_data: Dict[str, Any] = {}
        self.choke_points_data: Dict[str, Any] = {}
        self.fare_matrix_data: Dict[str, Any] = {}
        self.localities_data: Dict[str, Any] = {}
        self.diversion_rules_data: Dict[str, Any] = {}

        # Live state stores.
        self.auto_pods: Dict[str, Dict[str, Any]] = {}
        self.pmpml_status: Dict[str, Dict[str, Any]] = {}
        self.live_diversions: Dict[str, Dict[str, Any]] = {}
        self.active_trips: Dict[str, Dict[str, Any]] = {}
        self.user_profiles: Dict[str, Dict[str, Any]] = {}
        self.pmpml_pulse_history: Dict[str, List[Dict[str, Any]]] = {}

        self._initialise_storage()
        self._seed_reference_data()
        self._seed_demo_state()

    # ------------------------------------------------------------------ #
    # Storage initialisation
    # ------------------------------------------------------------------ #
    def _initialise_storage(self) -> None:
        if is_firebase_configured():
            try:
                import firebase_admin
                from firebase_admin import credentials, firestore

                if not firebase_admin._apps:
                    cred = credentials.Certificate(FIREBASE_CREDENTIALS_PATH)
                    firebase_admin.initialize_app(cred)
                self._db = firestore.client()
                self._use_firestore = True
            except Exception:  # pragma: no cover - fallback path
                self._use_firestore = False
                self._db = None

    # ------------------------------------------------------------------ #
    # Internal collection helpers (dual-mode)
    # ------------------------------------------------------------------ #
    def _coll(self, name: str):
        """Return a collection handle for the active backend."""
        if self._use_firestore and self._db is not None:
            return self._db.collection(name)
        return None  # in-memory uses the instance dicts directly

    def _doc_set(self, collection: str, doc_id: str, data: Dict[str, Any]) -> None:
        with self._lock:
            if self._use_firestore:
                self._db.collection(collection).document(doc_id).set(data)
            else:
                getattr(self, collection)[doc_id] = dict(data)

    def _doc_get(self, collection: str, doc_id: str) -> Optional[Dict[str, Any]]:
        with self._lock:
            if self._use_firestore:
                snap = self._db.collection(collection).document(doc_id).get()
                return snap.to_dict() if snap.exists else None
            return getattr(self, collection).get(doc_id)

    def _doc_delete(self, collection: str, doc_id: str) -> None:
        with self._lock:
            if self._use_firestore:
                self._db.collection(collection).document(doc_id).delete()
            else:
                getattr(self, collection).pop(doc_id, None)

    def _col_list(self, collection: str) -> List[Dict[str, Any]]:
        with self._lock:
            if self._use_firestore:
                return [doc.to_dict() for doc in self._db.collection(collection).stream()]
            return [dict(v) for v in getattr(self, collection).values()]

    def _col_clear(self, collection: str) -> None:
        with self._lock:
            if self._use_firestore:
                for doc in self._db.collection(collection).stream():
                    doc.reference.delete()
            else:
                getattr(self, collection).clear()

    # ------------------------------------------------------------------ #
    # Seeding
    # ------------------------------------------------------------------ #
    def _seed_reference_data(self) -> None:
        self.metro_data = _load_json("pune_metro_gtfs.json")
        self.feeders_data = _load_json("pmpml_feeders.json")
        self.choke_points_data = _load_json("choke_points.json")
        self.fare_matrix_data = _load_json("rto_fare_matrix.json")
        self.localities_data = _load_json("pune_localities.json")
        self.diversion_rules_data = _load_json("diversion_rules.json")

    def _seed_demo_state(self) -> None:
        """Load demo seed state from demo_seed.json instead of hardcoded values."""
        seed = _load_demo_seed()
        now = _utc_now()

        for pod_data in seed.get("auto_pods", []):
            pod = AutoPod(**pod_data)
            self._create_auto_pod_internal(pod, now)

        for div_data in seed.get("live_diversions", []):
            diversion = DiversionRecord(**div_data)
            self._insert_diversion_internal(diversion)

    # ------------------------------------------------------------------ #
    # Reference data accessors
    # ------------------------------------------------------------------ #
    def get_metro_data(self) -> Dict[str, Any]:
        return dict(self.metro_data)

    def get_feeders_data(self) -> Dict[str, Any]:
        return dict(self.feeders_data)

    def get_choke_points_data(self) -> Dict[str, Any]:
        return dict(self.choke_points_data)

    def get_fare_matrix_data(self) -> Dict[str, Any]:
        return dict(self.fare_matrix_data)

    def get_localities_data(self) -> Dict[str, Any]:
        return dict(self.localities_data)

    def get_diversion_rules_data(self) -> Dict[str, Any]:
        return dict(self.diversion_rules_data)

    # ------------------------------------------------------------------ #
    # Auto-Pods
    # ------------------------------------------------------------------ #
    def _create_auto_pod_internal(self, pod: AutoPod, created_at: str) -> None:
        payload = pod.model_dump()
        payload["created_at"] = created_at
        self._doc_set(COLLECTION_AUTO_PODS, pod.pod_id, payload)

    def create_auto_pod(self, pod: AutoPod) -> AutoPod:
        with self._lock:
            self._create_auto_pod_internal(pod, _utc_now())
            return self.get_auto_pod(pod.pod_id)

    def get_auto_pod(self, pod_id: str) -> Optional[AutoPod]:
        data = self._doc_get(COLLECTION_AUTO_PODS, pod_id)
        if data is None:
            return None
        data.pop("created_at", None)
        return AutoPod(**data)

    def list_auto_pods(self) -> List[AutoPod]:
        pods: List[AutoPod] = []
        for data in self._col_list(COLLECTION_AUTO_PODS):
            data.pop("created_at", None)
            pods.append(AutoPod(**data))
        return pods

    def update_auto_pod_status(self, pod_id: str, status: str) -> Optional[AutoPod]:
        with self._lock:
            current = self.get_auto_pod(pod_id)
            if current is None:
                return None
            current.status = status  # type: ignore[assignment]
            self._doc_set(COLLECTION_AUTO_PODS, pod_id, current.model_dump())
            return current

    # ------------------------------------------------------------------ #
    # PMPML status
    # ------------------------------------------------------------------ #
    def _pmpml_key(self, route_number: str, stop_name: str) -> str:
        return f"{route_number}::{stop_name}"

    def update_pmpml_status(
        self,
        route_number: str,
        stop_name: str,
        crowd_state: str,
        delay_mins: int = 0,
        suggested_alternate: Optional[str] = None,
    ) -> PmpmlRouteStatus:
        key = self._pmpml_key(route_number, stop_name)
        status = PmpmlRouteStatus(
            route_number=route_number,
            stop_name=stop_name,
            crowd_state=crowd_state,  # type: ignore[arg-type]
            delay_mins=delay_mins,
            last_updated=_utc_now(),
            suggested_alternate=suggested_alternate,
        )
        self._doc_set(COLLECTION_PMPML_STATUS, key, status.model_dump())
        return status

    def get_pmpml_status(
        self, route_number: str, stop_name: str
    ) -> Optional[PmpmlRouteStatus]:
        data = self._doc_get(COLLECTION_PMPML_STATUS, self._pmpml_key(route_number, stop_name))
        if data is None:
            return None
        return PmpmlRouteStatus(**data)

    def list_pmpml_status(self) -> List[PmpmlRouteStatus]:
        return [PmpmlRouteStatus(**d) for d in self._col_list(COLLECTION_PMPML_STATUS)]

    # ------------------------------------------------------------------ #
    # Live diversions
    # ------------------------------------------------------------------ #
    def _insert_diversion_internal(self, diversion: DiversionRecord) -> None:
        self._doc_set(COLLECTION_LIVE_DIVERSIONS, diversion.diversion_id, diversion.model_dump())

    def insert_diversion(self, diversion: DiversionRecord) -> DiversionRecord:
        with self._lock:
            self._insert_diversion_internal(diversion)
            return self.get_diversion(diversion.diversion_id)

    def get_diversion(self, diversion_id: str) -> Optional[DiversionRecord]:
        data = self._doc_get(COLLECTION_LIVE_DIVERSIONS, diversion_id)
        if data is None:
            return None
        return DiversionRecord(**data)

    def list_active_diversions(self) -> List[DiversionRecord]:
        return [
            DiversionRecord(**d)
            for d in self._col_list(COLLECTION_LIVE_DIVERSIONS)
            if d.get("active", True)
        ]

    def deactivate_diversion(self, diversion_id: str) -> Optional[DiversionRecord]:
        with self._lock:
            current = self.get_diversion(diversion_id)
            if current is None:
                return None
            current.active = False
            self._doc_set(COLLECTION_LIVE_DIVERSIONS, diversion_id, current.model_dump())
            return current

    # ------------------------------------------------------------------ #
    # Active trips
    # ------------------------------------------------------------------ #
    def create_active_trip(self, trip_id: str, trip: Dict[str, Any]) -> Dict[str, Any]:
        payload = dict(trip)
        payload["trip_id"] = trip_id
        payload["created_at"] = _utc_now()
        self._doc_set(COLLECTION_ACTIVE_TRIPS, trip_id, payload)
        return payload

    def get_active_trip(self, trip_id: str) -> Optional[Dict[str, Any]]:
        return self._doc_get(COLLECTION_ACTIVE_TRIPS, trip_id)

    def update_active_trip(self, trip_id: str, patch: Dict[str, Any]) -> Optional[Dict[str, Any]]:
        with self._lock:
            current = self.get_active_trip(trip_id)
            if current is None:
                return None
            current.update(patch)
            self._doc_set(COLLECTION_ACTIVE_TRIPS, trip_id, current)
            return current

    def list_active_trips(self) -> List[Dict[str, Any]]:
        return [dict(d) for d in self._col_list(COLLECTION_ACTIVE_TRIPS)]

    def update_trip_location(self, trip_id: str, lat: float, lng: float) -> Optional[Dict[str, Any]]:
        """Update the current lat/lng of an active trip."""
        return self.update_active_trip(trip_id, {"current_lat": lat, "current_lng": lng})

    # ------------------------------------------------------------------ #
    # User profiles
    # ------------------------------------------------------------------ #
    def get_user_profile(self, user_id: str) -> Optional[UserProfile]:
        data = self._doc_get(COLLECTION_USER_PROFILES, user_id)
        if data is None:
            return None
        return UserProfile(**data)

    def upsert_user_profile(self, profile: UserProfile) -> UserProfile:
        self._doc_set(COLLECTION_USER_PROFILES, profile.user_id, profile.model_dump())
        return self.get_user_profile(profile.user_id)

    def record_user_trip(self, user_id: str, trip_id: str, corridor_id: str) -> None:
        """Record a completed trip for personalization learning."""
        profile = self.get_user_profile(user_id)
        if profile is None:
            return
        learned = list(profile.learned_corridors)
        if corridor_id not in learned:
            learned.append(corridor_id)
        updated = profile.model_copy(update={"learned_corridors": learned})
        self.upsert_user_profile(updated)

    # ------------------------------------------------------------------ #
    # PMPML pulse history (time-series for Stage 5B multi-pulse consensus)
    # ------------------------------------------------------------------ #
    def add_pmpml_pulse(
        self,
        route_number: str,
        crowd_state: str,
        delay_mins: int,
        reported_by: str = "rider",
    ) -> None:
        """Append a rider pulse to the time-series history for a route."""
        key = self._pmpml_key(route_number, "PulseHistory")
        entry = {
            "route_number": route_number,
            "crowd_state": crowd_state,
            "delay_mins": delay_mins,
            "reported_by": reported_by,
            "reported_at": _utc_now(),
        }
        with self._lock:
            history = self.pmpml_pulse_history.get(key, [])
            history.append(entry)
            # Keep only last 100 entries per route to bound memory
            if len(history) > 100:
                history = history[-100:]
            self.pmpml_pulse_history[key] = history
            if self._use_firestore:
                self._doc_set(COLLECTION_PMPML_PULSE_HISTORY, key, {"pulses": history})

    def get_recent_pmpml_pulses(
        self,
        route_number: str,
        within_mins: int = 30,
    ) -> List[Dict[str, Any]]:
        """Return recent pulses for a route within the TTL window."""
        from datetime import timedelta

        key = self._pmpml_key(route_number, "PulseHistory")
        history = self.pmpml_pulse_history.get(key, [])
        now = datetime.now(timezone.utc)
        cutoff = now - timedelta(minutes=within_mins)
        recent: List[Dict[str, Any]] = []
        for entry in history:
            try:
                reported = datetime.fromisoformat(entry["reported_at"])
                if reported.tzinfo is None:
                    reported = reported.replace(tzinfo=timezone.utc)
                if reported >= cutoff:
                    recent.append(entry)
            except Exception:
                continue
        return recent

    # ------------------------------------------------------------------ #
    # Demo reset
    # ------------------------------------------------------------------ #
    def reset_demo_state(self) -> None:
        """Restore the initial seed state (clears all live collections)."""
        with self._lock:
            for collection in (
                COLLECTION_AUTO_PODS,
                COLLECTION_PMPML_STATUS,
                COLLECTION_LIVE_DIVERSIONS,
                COLLECTION_ACTIVE_TRIPS,
                COLLECTION_USER_PROFILES,
                COLLECTION_PMPML_PULSE_HISTORY,
            ):
                self._col_clear(collection)
            # Re-seed live demo state without reloading reference data.
            now = _utc_now()

            seed = _load_demo_seed()

            for pod_data in seed.get("auto_pods", []):
                pod = AutoPod(**pod_data)
                self._create_auto_pod_internal(pod, now)

            for div_data in seed.get("live_diversions", []):
                diversion = DiversionRecord(**div_data)
                self._insert_diversion_internal(diversion)
