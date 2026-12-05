"""
PuneSync repository layer — dual-mode persistence (Firestore + in-memory).

The :class:`PuneSyncRepository` is thread-safe and works in two modes:

* **Firestore mode** — when ``FIREBASE_CREDENTIALS_PATH`` points to a valid
  service-account JSON (or a mock/simulated ``firestore.Client()`` is injected
  for tests), all 7 collections are persisted to Firestore:
  ``auto_pods``, ``pmpml_status``, ``live_diversions``, ``active_trips``,
  ``user_profiles``, ``pmpml_pulse_history``, ``ml_feedback_logs``,
  ``ml_model_registry``.
* **In-memory fallback mode** — when no credentials are available, an identical
  in-memory state store is used, seeded from ``backend/shared/data/demo_seed.json``.

Demo seed data (pods, diversions) is externalized in ``demo_seed.json``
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
COLLECTION_ML_FEEDBACK_LOGS = "ml_feedback_logs"
COLLECTION_ML_MODEL_REGISTRY = "ml_model_registry"

# All live (seedable) collections, in reset order.
LIVE_COLLECTIONS = (
    COLLECTION_AUTO_PODS,
    COLLECTION_PMPML_STATUS,
    COLLECTION_LIVE_DIVERSIONS,
    COLLECTION_ACTIVE_TRIPS,
    COLLECTION_USER_PROFILES,
    COLLECTION_PMPML_PULSE_HISTORY,
    COLLECTION_ML_FEEDBACK_LOGS,
    COLLECTION_ML_MODEL_REGISTRY,
)


def _utc_now() -> str:
    return datetime.now(timezone.utc).isoformat()


def _load_json(name: str) -> Any:
    with open(DATA_DIR / name, "r", encoding="utf-8") as fh:
        return json.load(fh)


def _load_demo_seed() -> Dict[str, Any]:
    with open(DEMO_SEED_PATH, "r", encoding="utf-8") as fh:
        return json.load(fh)


# --------------------------------------------------------------------------- #
# Firestore availability flag
# --------------------------------------------------------------------------- #
try:
    from firebase_admin import firestore as _firestore_module
    FIRESTORE_AVAILABLE = True
except Exception:
    FIRESTORE_AVAILABLE = False


def _to_firestore_doc(data: Dict[str, Any]) -> Dict[str, Any]:
    """
    Convert a Python dict (possibly containing Pydantic models, datetimes,
    nested dicts/lists) into Firestore-safe primitives.

    * ``datetime`` -> ISO 8601 UTC string
    * Pydantic BaseModel -> ``.model_dump()``
    * Nested dicts/lists are recursed.
    """
    out: Dict[str, Any] = {}
    for key, value in data.items():
        out[key] = _serialize_value(value)
    return out


def _serialize_value(value: Any) -> Any:
    if isinstance(value, datetime):
        return value.isoformat()
    if hasattr(value, "model_dump"):  # Pydantic v2 BaseModel
        return _to_firestore_doc(value.model_dump())
    if isinstance(value, dict):
        return _to_firestore_doc(value)
    if isinstance(value, list):
        return [_serialize_value(v) for v in value]
    if isinstance(value, tuple):
        return [_serialize_value(v) for v in value]
    return value


def _from_firestore_doc(data: Optional[Dict[str, Any]]) -> Optional[Dict[str, Any]]:
    """
    Convert a Firestore document dict back into Python-native types.

    ISO 8601 strings remain strings (callers parse as needed).  This is mainly
    a pass-through that ensures ``None`` stays ``None`` and nested dicts are
    copied rather than referenced.
    """
    if data is None:
        return None
    return {k: _deserialize_value(v) for k, v in data.items()}


def _deserialize_value(value: Any) -> Any:
    if isinstance(value, dict):
        return _from_firestore_doc(value)
    if isinstance(value, list):
        return [_deserialize_value(v) for v in value]
    return value


class PuneSyncRepository:
    """Thread-safe repository with dual-mode persistence (Firestore + in-memory)."""

    def __init__(self, db: Optional[Any] = None) -> None:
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

        # Live state stores (in-memory fallback).
        self.auto_pods: Dict[str, Dict[str, Any]] = {}
        self.pmpml_status: Dict[str, Dict[str, Any]] = {}
        self.live_diversions: Dict[str, Dict[str, Any]] = {}
        self.active_trips: Dict[str, Dict[str, Any]] = {}
        self.user_profiles: Dict[str, Dict[str, Any]] = {}
        self.pmpml_pulse_history: Dict[str, List[Dict[str, Any]]] = {}
        self.ml_feedback_logs: Dict[str, Dict[str, Any]] = {}
        self.ml_model_registry: Dict[str, Dict[str, Any]] = {}

        # If a db client was injected (e.g. a simulated Firestore client for
        # tests), use it directly and skip credential-based initialisation.
        if db is not None:
            self._db = db
            self._use_firestore = True
        else:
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
                self._db.collection(collection).document(doc_id).set(
                    _to_firestore_doc(data)
                )
            else:
                getattr(self, collection)[doc_id] = dict(data)

    def _doc_get(self, collection: str, doc_id: str) -> Optional[Dict[str, Any]]:
        with self._lock:
            if self._use_firestore:
                snap = self._db.collection(collection).document(doc_id).get()
                return _from_firestore_doc(snap.to_dict()) if snap.exists else None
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
                return [
                    _from_firestore_doc(doc.to_dict())
                    for doc in self._db.collection(collection).stream()
                ]
            return [dict(v) for v in getattr(self, collection).values()]

    def _col_clear(self, collection: str) -> None:
        with self._lock:
            if self._use_firestore:
                for doc in self._db.collection(collection).stream():
                    doc.reference.delete()
            else:
                getattr(self, collection).clear()

    def _col_query(
        self,
        collection: str,
        filters: Optional[List[tuple]] = None,
        order_by: Optional[List[tuple]] = None,
        limit: Optional[int] = None,
    ) -> List[Dict[str, Any]]:
        """
        Query a collection with optional filters, ordering, and limit.

        ``filters`` is a list of ``(field_path, operator, value)`` tuples.
        ``order_by`` is a list of ``(field_path, direction)`` tuples where
        direction is "asc" or "desc".

        In Firestore mode this builds a real query; in in-memory mode it
        performs a naive client-side filter/sort.
        """
        with self._lock:
            if self._use_firestore and FIRESTORE_AVAILABLE:
                from firebase_admin import firestore

                query = self._db.collection(collection)
                if filters:
                    for field_path, op, value in filters:
                        query = query.where(field_path, op, value)
                if order_by:
                    for field_path, direction in order_by:
                        direction_firestore = (
                            firestore.Query.DESCENDING
                            if direction == "desc"
                            else firestore.Query.ASCENDING
                        )
                        query = query.order_by(field_path, direction=direction_firestore)
                if limit is not None:
                    query = query.limit(limit)
                return [
                    _from_firestore_doc(doc.to_dict()) for doc in query.stream()
                ]
            if self._use_firestore and not FIRESTORE_AVAILABLE:
                # Mock/simulated Firestore client — use its query API directly.
                query = self._db.collection(collection)
                if filters:
                    for field_path, op, value in filters:
                        query = query.where(field_path, op, value)
                if order_by:
                    for field_path, direction in order_by:
                        query = query.order_by(field_path, direction=direction)
                if limit is not None:
                    query = query.limit(limit)
                return [
                    _from_firestore_doc(snap.to_dict())
                    for snap in query.stream()
                ]
            # In-memory naive implementation.
            results = [dict(v) for v in getattr(self, collection).values()]
            if filters:
                filtered = []
                for doc in results:
                    match = True
                    for field_path, op, value in filters:
                        doc_val = doc.get(field_path)
                        if op == "==" and doc_val != value:
                            match = False
                            break
                        if op == ">=" and not (doc_val is not None and doc_val >= value):
                            match = False
                            break
                        if op == "<=" and not (doc_val is not None and doc_val <= value):
                            match = False
                            break
                        if op == "!=" and doc_val == value:
                            match = False
                            break
                    if match:
                        filtered.append(doc)
                results = filtered
            if order_by:
                for field_path, direction in reversed(order_by):
                    reverse = direction == "desc"
                    results.sort(
                        key=lambda d: d.get(field_path) or "",
                        reverse=reverse,
                    )
            if limit is not None:
                results = results[:limit]
            return results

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
    # Auto-Pods (with atomic join)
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

    def atomic_join_pod(
        self, pod_id: str, rider_id: str, max_capacity: int = 3
    ) -> Optional[AutoPod]:
        """
        Atomically add a rider to a pod, guaranteeing ``len(riders) <=
        max_capacity`` under concurrent joins.

        * Firestore mode: uses a Firestore transaction for read-modify-write
          atomicity.
        * In-memory mode: uses ``threading.RLock`` for the same guarantee.

        Returns the updated :class:`AutoPod`, or None if the pod is full or
        does not exist.
        """
        if self._use_firestore:
            return self._atomic_join_pod_firestore(pod_id, rider_id, max_capacity)
        return self._atomic_join_pod_memory(pod_id, rider_id, max_capacity)

    def _atomic_join_pod_memory(
        self, pod_id: str, rider_id: str, max_capacity: int
    ) -> Optional[AutoPod]:
        with self._lock:
            current = self.get_auto_pod(pod_id)
            if current is None:
                return None
            matched = list(current.matched_commuters)
            if rider_id in matched:
                return current
            if len(matched) >= max_capacity:
                return None
            matched.append(rider_id)
            updated = current.model_copy(update={"matched_commuters": matched})
            self._doc_set(COLLECTION_AUTO_PODS, pod_id, updated.model_dump())
            return updated

    def _atomic_join_pod_firestore(
        self, pod_id: str, rider_id: str, max_capacity: int
    ) -> Optional[AutoPod]:
        if FIRESTORE_AVAILABLE:
            return self._atomic_join_pod_firestore_real(pod_id, rider_id, max_capacity)
        return self._atomic_join_pod_mock(pod_id, rider_id, max_capacity)

    def _atomic_join_pod_firestore_real(
        self, pod_id: str, rider_id: str, max_capacity: int
    ) -> Optional[AutoPod]:
        from firebase_admin import firestore

        @firestore.transactional
        def _join_in_transaction(transaction):
            doc_ref = self._db.collection(COLLECTION_AUTO_PODS).document(pod_id)
            snap = doc_ref.get(transaction=transaction)
            if not snap.exists:
                return None
            data = _from_firestore_doc(snap.to_dict())
            matched = list(data.get("matched_commuters", []))
            if rider_id in matched:
                return AutoPod(**{k: v for k, v in data.items() if k != "created_at"})
            if len(matched) >= max_capacity:
                return None
            matched.append(rider_id)
            data["matched_commuters"] = matched
            transaction.update(doc_ref, _to_firestore_doc(data))
            return AutoPod(**{k: v for k, v in data.items() if k != "created_at"})

        transaction = self._db.transaction()
        return _join_in_transaction(transaction)

    def _atomic_join_pod_mock(
        self, pod_id: str, rider_id: str, max_capacity: int
    ) -> Optional[AutoPod]:
        """Mock transactional join for simulated Firestore client."""
        # Simulate a transaction: read, check, write atomically via lock.
        with self._lock:
            doc_ref = self._db.collection(COLLECTION_AUTO_PODS).document(pod_id)
            snap = doc_ref.get()
            if not snap.exists:
                return None
            data = _from_firestore_doc(snap.to_dict())
            matched = list(data.get("matched_commuters", []))
            if rider_id in matched:
                return AutoPod(**{k: v for k, v in data.items() if k != "created_at"})
            if len(matched) >= max_capacity:
                return None
            matched.append(rider_id)
            data["matched_commuters"] = matched
            doc_ref.update(_to_firestore_doc(data))
            return AutoPod(**{k: v for k, v in data.items() if k != "created_at"})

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

    def add_diversion(
        self,
        diversion_id: str,
        road_name: str,
        blocked_direction: str,
        hazard_type: str,
        delay_mins: int,
        detour_advice: str,
        affected_corridor_id: str,
        reported_at: Optional[str] = None,
        source: str = "rider_ping",
        active: bool = True,
    ) -> DiversionRecord:
        """Create and persist a new diversion record."""
        diversion = DiversionRecord(
            diversion_id=diversion_id,
            road_name=road_name,
            blocked_direction=blocked_direction,
            hazard_type=hazard_type,
            delay_mins=delay_mins,
            detour_advice=detour_advice,
            affected_corridor_id=affected_corridor_id,
            reported_at=reported_at or _utc_now(),
            source=source,  # type: ignore[arg-type]
            active=active,
        )
        self._doc_set(COLLECTION_LIVE_DIVERSIONS, diversion_id, diversion.model_dump())
        return diversion

    def get_diversion(self, diversion_id: str) -> Optional[DiversionRecord]:
        data = self._doc_get(COLLECTION_LIVE_DIVERSIONS, diversion_id)
        if data is None:
            return None
        return DiversionRecord(**data)

    def list_active_diversions(self) -> List[DiversionRecord]:
        now = _utc_now()
        results: List[DiversionRecord] = []
        for d in self._col_list(COLLECTION_LIVE_DIVERSIONS):
            if not d.get("active", True):
                continue
            # TTL expiry: if the diversion has an expiry_ts and it's past, skip.
            expiry = d.get("expiry_ts")
            if expiry:
                try:
                    exp_dt = datetime.fromisoformat(expiry)
                    if exp_dt.tzinfo is None:
                        exp_dt = exp_dt.replace(tzinfo=timezone.utc)
                    if datetime.now(timezone.utc) > exp_dt:
                        continue
                except Exception:
                    pass
            results.append(DiversionRecord(**d))
        return results

    def get_active_diversions(self) -> List[DiversionRecord]:
        """Alias for list_active_diversions with TTL expiry filtering."""
        return self.list_active_diversions()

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
    def save_active_trip(self, trip_id: str, trip: Dict[str, Any]) -> Dict[str, Any]:
        """Create or overwrite an active trip record."""
        payload = dict(trip)
        payload["trip_id"] = trip_id
        payload["created_at"] = _utc_now()
        self._doc_set(COLLECTION_ACTIVE_TRIPS, trip_id, payload)
        return payload

    def create_active_trip(self, trip_id: str, trip: Dict[str, Any]) -> Dict[str, Any]:
        """Alias for save_active_trip (backward compatibility)."""
        return self.save_active_trip(trip_id, trip)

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

    def complete_trip(
        self,
        trip_id: str,
        actual_duration_mins: Optional[int] = None,
        status: str = "completed",
    ) -> Optional[Dict[str, Any]]:
        """Mark a trip as completed, optionally recording actual duration."""
        with self._lock:
            current = self.get_active_trip(trip_id)
            if current is None:
                return None
            patch: Dict[str, Any] = {
                "status": status,
                "completed_at": _utc_now(),
            }
            if actual_duration_mins is not None:
                patch["actual_duration_mins"] = actual_duration_mins
            current.update(patch)
            self._doc_set(COLLECTION_ACTIVE_TRIPS, trip_id, current)
            return current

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

        if self._use_firestore:
            # In Firestore mode, each pulse is its own document under the
            # route_number subcollection for efficient TTL queries.
            pulse_ref = (
                self._db.collection(COLLECTION_PMPML_PULSE_HISTORY)
                .document(route_number)
                .collection("pulses")
                .document()
            )
            pulse_ref.set(_to_firestore_doc({**entry, "pulse_id": pulse_ref.id}))
        else:
            with self._lock:
                history = self.pmpml_pulse_history.get(key, [])
                history.append(entry)
                # Keep only last 100 entries per route to bound memory
                if len(history) > 100:
                    history = history[-100:]
                self.pmpml_pulse_history[key] = history

    def get_recent_pmpml_pulses(
        self,
        route_number: str,
        within_mins: int = 30,
    ) -> List[Dict[str, Any]]:
        """Return recent pulses for a route within the TTL window."""
        from datetime import timedelta

        now = datetime.now(timezone.utc)
        cutoff = now - timedelta(minutes=within_mins)
        cutoff_iso = cutoff.isoformat()

        if self._use_firestore:
            # Query the pulses subcollection for this route, filtering by
            # reported_at >= cutoff, ordered by reported_at descending.
            if FIRESTORE_AVAILABLE:
                from firebase_admin import firestore

                pulses_ref = (
                    self._db.collection(COLLECTION_PMPML_PULSE_HISTORY)
                    .document(route_number)
                    .collection("pulses")
                )
                query = pulses_ref.where("reported_at", ">=", cutoff_iso).order_by(
                    "reported_at", direction=firestore.Query.DESCENDING
                )
                return [_from_firestore_doc(doc.to_dict()) for doc in query.stream()]
            else:
                # Mock/simulated Firestore client.
                pulses_ref = (
                    self._db.collection(COLLECTION_PMPML_PULSE_HISTORY)
                    .document(route_number)
                    .collection("pulses")
                )
                query = pulses_ref.where("reported_at", ">=", cutoff_iso).order_by(
                    "reported_at", direction="desc"
                )
                return [
                    _from_firestore_doc(snap.to_dict()) for snap in query.stream()
                ]

        key = self._pmpml_key(route_number, "PulseHistory")
        history = self.pmpml_pulse_history.get(key, [])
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
    # ML feedback logs (auto-learning feature sink)
    # ------------------------------------------------------------------ #
    def append_ml_feedback(self, entry: Dict[str, Any]) -> str:
        """Append a feedback row to ml_feedback_logs. Returns the doc ID."""
        import uuid

        doc_id = f"fb_{uuid.uuid4().hex[:12]}"
        payload = dict(entry)
        payload["feedback_id"] = doc_id
        payload["ingested"] = False
        payload["timestamp"] = payload.get("timestamp", _utc_now())
        self._doc_set(COLLECTION_ML_FEEDBACK_LOGS, doc_id, payload)
        return doc_id

    def fetch_uningested_feedback(
        self, model_target: Optional[str] = None, limit: int = 1000,
        order_by: Optional[List[tuple]] = None
    ) -> List[Dict[str, Any]]:
        """Fetch feedback rows where ingested=False, optionally filtered by model_target."""
        filters: List[tuple] = [("ingested", "==", False)]
        if model_target:
            filters.append(("model_target", "==", model_target))
        return self._col_query(
            COLLECTION_ML_FEEDBACK_LOGS,
            filters=filters,
            order_by=order_by,
            limit=limit,
        )

    def mark_feedback_ingested(self, feedback_id: str) -> bool:
        """Mark a feedback row as ingested=True."""
        with self._lock:
            data = self._doc_get(COLLECTION_ML_FEEDBACK_LOGS, feedback_id)
            if data is None:
                return False
            data["ingested"] = True
            self._doc_set(COLLECTION_ML_FEEDBACK_LOGS, feedback_id, data)
            return True

    def mark_feedback_ingested_batch(self, feedback_ids: List[str]) -> int:
        """Mark multiple feedback rows as ingested. Returns count updated."""
        count = 0
        for fid in feedback_ids:
            if self.mark_feedback_ingested(fid):
                count += 1
        return count

    def get_uningested_feedback_count(self) -> int:
        """Return the count of un-ingested feedback rows."""
        return len(self.fetch_uningested_feedback(limit=10000, order_by=None))

    # ------------------------------------------------------------------ #
    # ML model registry
    # ------------------------------------------------------------------ #
    def register_model_version(
        self,
        model_target: str,
        version: str,
        metrics: Dict[str, float],
        artifact_path: str,
        is_active: bool = False,
    ) -> str:
        """Register a new model version in ml_model_registry."""
        import uuid

        doc_id = f"model_{uuid.uuid4().hex[:12]}"
        payload = {
            "model_id": doc_id,
            "model_target": model_target,
            "version": version,
            "metrics": metrics,
            "artifact_path": artifact_path,
            "is_active": is_active,
            "registered_at": _utc_now(),
        }
        self._doc_set(COLLECTION_ML_MODEL_REGISTRY, doc_id, payload)
        return doc_id

    def get_latest_model_metadata(
        self, model_target: str
    ) -> Optional[Dict[str, Any]]:
        """Return the most recently registered model metadata for a target."""
        results = self._col_query(
            COLLECTION_ML_MODEL_REGISTRY,
            filters=[("model_target", "==", model_target)],
            order_by=[("registered_at", "desc")],
            limit=1,
        )
        return results[0] if results else None

    def set_active_model(self, model_target: str, model_id: str) -> bool:
        """Mark a model as active and deactivate others for the same target."""
        with self._lock:
            # Deactivate all models for this target.
            for data in self._col_list(COLLECTION_ML_MODEL_REGISTRY):
                if data.get("model_target") == model_target:
                    data["is_active"] = False
                    self._doc_set(COLLECTION_ML_MODEL_REGISTRY, data["model_id"], data)
            # Activate the specified one.
            data = self._doc_get(COLLECTION_ML_MODEL_REGISTRY, model_id)
            if data is None:
                return False
            data["is_active"] = True
            self._doc_set(COLLECTION_ML_MODEL_REGISTRY, model_id, data)
            return True

    # ------------------------------------------------------------------ #
    # Demo reset
    # ------------------------------------------------------------------ #
    def reset_demo_state(self) -> None:
        """Restore the initial seed state (clears all live collections)."""
        with self._lock:
            for collection in LIVE_COLLECTIONS:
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
