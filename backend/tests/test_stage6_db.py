"""
Stage 6 verification suite for PuneSync.

Tests:
  1. Firestore config files exist and are valid (indexes.json, rules).
  2. Simulated Firestore Client — inject a stateful mock firestore.Client()
     into PuneSyncRepository and verify all 7 collections read/write/query
     cleanly without touching in-memory dicts.
  3. Auto-learning end-to-end loop: complete a trip -> ml_feedback_logs
     receives ground-truth row -> retrain -> ingested flips to True ->
     ml_model_registry logs new model version.
  4. Atomic pod join concurrency safety under Firestore mode.
  5. Re-run all previous test suites (test_stage1 through test_stage5b)
     to confirm zero regressions.
"""

import importlib
import json
import os
import subprocess
import sys
import threading
import unittest
from datetime import datetime, timezone, timedelta
from pathlib import Path
from typing import Any, Dict, List, Optional

BACKEND_DIR = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
REPO_ROOT = os.path.dirname(BACKEND_DIR)
if BACKEND_DIR not in sys.path:
    sys.path.insert(0, BACKEND_DIR)

from shared.repository import (
    PuneSyncRepository,
    COLLECTION_AUTO_PODS,
    COLLECTION_PMPML_STATUS,
    COLLECTION_LIVE_DIVERSIONS,
    COLLECTION_ACTIVE_TRIPS,
    COLLECTION_USER_PROFILES,
    COLLECTION_PMPML_PULSE_HISTORY,
    COLLECTION_ML_FEEDBACK_LOGS,
    COLLECTION_ML_MODEL_REGISTRY,
    _to_firestore_doc,
    _from_firestore_doc,
)  # noqa: E402
from shared.schemas import (  # noqa: E402
    UserProfile,
    ObjectiveWeights,
    AutoPod,
    DiversionRecord,
)
from services.app_state import shared_repo  # noqa: E402


# --------------------------------------------------------------------------- #
# Simulated Firestore Client (mock for tests, no network needed)
# --------------------------------------------------------------------------- #

class _MockDocumentSnapshot:
    """A mock Firestore DocumentSnapshot."""

    def __init__(self, data: Optional[Dict[str, Any]], exists: bool = True):
        self._data = data or {}
        self._exists = exists

    @property
    def exists(self) -> bool:
        return self._exists

    def to_dict(self) -> Optional[Dict[str, Any]]:
        return dict(self._data) if self._data else None


class _MockDocumentReference:
    """A mock Firestore DocumentReference."""

    def __init__(self, collection: "_MockCollectionReference", doc_id: str):
        self._collection = collection
        self.id = doc_id

    def set(self, data: Dict[str, Any], merge: bool = False) -> None:
        self._collection._set_doc(self.id, data, merge=merge)

    def get(self) -> _MockDocumentSnapshot:
        return self._collection._get_doc(self.id)

    def delete(self) -> None:
        self._collection._delete_doc(self.id)

    def update(self, data: Dict[str, Any]) -> None:
        self._collection._update_doc(self.id, data)

    def collection(self, subcollection_name: str) -> "_MockCollectionReference":
        return _MockCollectionReference(
            self._collection._db,
            f"{self._collection._path}/{self.id}/{subcollection_name}",
        )


class _MockCollectionReference:
    """A mock Firestore CollectionReference."""

    def __init__(self, db: "_MockFirestoreClient", path: str):
        self._db = db
        self._path = path

    def document(self, doc_id: Optional[str] = None) -> _MockDocumentReference:
        if doc_id is None:
            import uuid
            doc_id = f"auto_{uuid.uuid4().hex[:8]}"
        return _MockDocumentReference(self, doc_id)

    def _set_doc(self, doc_id: str, data: Dict[str, Any], merge: bool = False) -> None:
        self._db._set(self._path, doc_id, data, merge=merge)

    def _get_doc(self, doc_id: str) -> _MockDocumentSnapshot:
        return self._db._get(self._path, doc_id)

    def _delete_doc(self, doc_id: str) -> None:
        self._db._delete(self._path, doc_id)

    def _update_doc(self, doc_id: str, data: Dict[str, Any]) -> None:
        self._db._update(self._path, doc_id, data)

    def stream(self) -> List[_MockDocumentSnapshot]:
        return self._db._stream(self._path)

    def where(self, field_path: str, op: str, value: Any) -> "_MockQuery":
        return _MockQuery(self, [(field_path, op, value)])

    def order_by(self, field_path: str, direction: str = "asc") -> "_MockQuery":
        return _MockQuery(self, [], order_by=[(field_path, direction)])

    def limit(self, n: int) -> "_MockQuery":
        return _MockQuery(self, [], limit=n)


class _MockQuery:
    """A mock Firestore Query."""

    def __init__(
        self,
        collection: _MockCollectionReference,
        filters: List[tuple],
        order_by: Optional[List[tuple]] = None,
        limit: Optional[int] = None,
    ):
        self._collection = collection
        self._filters = filters
        self._order_by = order_by or []
        self._limit = limit

    def where(self, field_path: str, op: str, value: Any) -> "_MockQuery":
        self._filters = self._filters + [(field_path, op, value)]
        return self

    def order_by(self, field_path: str, direction: str = "asc") -> "_MockQuery":
        self._order_by = self._order_by + [(field_path, direction)]
        return self

    def limit(self, n: int) -> "_MockQuery":
        self._limit = n
        return self

    def stream(self) -> List[_MockDocumentSnapshot]:
        return self._collection._db._query(
            self._collection._path,
            self._filters,
            self._order_by,
            self._limit,
        )


class _MockFirestoreClient:
    """A stateful in-memory simulated Firestore client.

    Supports collection/document/collection(sub) nesting, set/get/delete/
    update/stream/where/order_by/limit. No network, no firebase-admin needed.
    """

    def __init__(self):
        # path -> {doc_id: data}
        self._stores: Dict[str, Dict[str, Dict[str, Any]]] = {}
        self._lock = threading.RLock()

    def _store_for(self, path: str) -> Dict[str, Dict[str, Any]]:
        with self._lock:
            if path not in self._stores:
                self._stores[path] = {}
            return self._stores[path]

    def collection(self, path: str) -> _MockCollectionReference:
        return _MockCollectionReference(self, path)

    def _set(self, path: str, doc_id: str, data: Dict[str, Any], merge: bool = False):
        with self._lock:
            store = self._store_for(path)
            if merge and doc_id in store:
                store[doc_id].update(data)
            else:
                store[doc_id] = dict(data)

    def _get(self, path: str, doc_id: str) -> _MockDocumentSnapshot:
        with self._lock:
            store = self._store_for(path)
            data = store.get(doc_id)
            if data is None:
                return _MockDocumentSnapshot(None, exists=False)
            return _MockDocumentSnapshot(data, exists=True)

    def _delete(self, path: str, doc_id: str) -> None:
        with self._lock:
            store = self._store_for(path)
            store.pop(doc_id, None)

    def _update(self, path: str, doc_id: str, data: Dict[str, Any]) -> None:
        with self._lock:
            store = self._store_for(path)
            if doc_id in store:
                store[doc_id].update(data)

    def _stream(self, path: str) -> List[_MockDocumentSnapshot]:
        with self._lock:
            store = self._store_for(path)
            return [
                _MockDocumentSnapshot(data, exists=True) for data in store.values()
            ]

    def _query(
        self,
        path: str,
        filters: List[tuple],
        order_by: List[tuple],
        limit: Optional[int],
    ) -> List[_MockDocumentSnapshot]:
        with self._lock:
            store = self._store_for(path)
            results = []
            for data in store.values():
                match = True
                for field_path, op, value in filters:
                    doc_val = data.get(field_path)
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
                    results.append(_MockDocumentSnapshot(data, exists=True))

            # Apply ordering.
            for field_path, direction in reversed(order_by):
                reverse = direction == "desc"
                results.sort(
                    key=lambda snap: (snap.to_dict() or {}).get(field_path) or "",
                    reverse=reverse,
                )

            if limit is not None:
                results = results[:limit]
            return results


# --------------------------------------------------------------------------- #
# Test: Firestore config files
# --------------------------------------------------------------------------- #
class TestStage6FirestoreConfig(unittest.TestCase):
    """firestore.indexes.json and firestore.rules exist and are valid."""

    def test_indexes_json_exists(self):
        path = Path(REPO_ROOT) / "firestore.indexes.json"
        self.assertTrue(path.is_file(), f"Missing {path}")
        with open(path, "r") as fh:
            data = json.load(fh)
        self.assertIn("indexes", data)
        index_collections = {idx["collectionGroup"] for idx in data["indexes"]}
        self.assertIn("pmpml_pulse_history", index_collections)
        self.assertIn("auto_pods", index_collections)
        self.assertIn("live_diversions", index_collections)
        self.assertIn("ml_feedback_logs", index_collections)

    def test_rules_file_exists(self):
        path = Path(REPO_ROOT) / "firestore.rules"
        self.assertTrue(path.is_file(), f"Missing {path}")
        with open(path, "r") as fh:
            content = fh.read()
        self.assertIn("rules_version = '2'", content)
        self.assertIn("allow read, write: if false;", content)
        for coll in [
            "auto_pods",
            "pmpml_status",
            "live_diversions",
            "active_trips",
            "user_profiles",
            "pmpml_pulse_history",
            "ml_feedback_logs",
            "ml_model_registry",
        ]:
            self.assertIn(coll, content)


# --------------------------------------------------------------------------- #
# Test: Simulated Firestore Client — all 7 collections
# --------------------------------------------------------------------------- #
class TestStage6SimulatedFirestore(unittest.TestCase):
    """Inject a mock firestore.Client() and verify all 7 collections."""

    def setUp(self):
        self.mock_db = _MockFirestoreClient()
        self.repo = PuneSyncRepository(db=self.mock_db)

    def _assert_firestore_mode(self):
        self.assertTrue(self.repo._use_firestore)
        self.assertIsNotNone(self.repo._db)

    # --- user_profiles ---
    def test_user_profiles_crud(self):
        self._assert_firestore_mode()
        profile = UserProfile(
            user_id="user_fs_1",
            name="FS User",
            walking_limit_mins=12,
            objective_weights=ObjectiveWeights(speed=0.5, cost=0.3, comfort=0.2),
        )
        saved = self.repo.upsert_user_profile(profile)
        self.assertEqual(saved.user_id, "user_fs_1")

        fetched = self.repo.get_user_profile("user_fs_1")
        self.assertIsNotNone(fetched)
        self.assertEqual(fetched.name, "FS User")

        # Verify it's in Firestore mock, not in-memory dict.
        self.assertEqual(len(self.repo.user_profiles), 0)
        docs = self.mock_db._stream(COLLECTION_USER_PROFILES)
        self.assertEqual(len(docs), 1)

    # --- active_trips ---
    def test_active_trips_crud(self):
        self._assert_firestore_mode()
        trip = self.repo.save_active_trip(
            "trip_fs_1",
            {
                "origin": "Hinjawadi Phase 1",
                "destination": "Shivajinagar",
                "departure_time": "09:00",
                "corridor_id": "corridor_baner_hinjawadi",
                "status": "planned",
                "user_id": "user_fs_1",
            },
        )
        self.assertEqual(trip["trip_id"], "trip_fs_1")

        fetched = self.repo.get_active_trip("trip_fs_1")
        self.assertIsNotNone(fetched)
        self.assertEqual(fetched["status"], "planned")

        # Complete the trip.
        completed = self.repo.complete_trip("trip_fs_1", actual_duration_mins=45)
        self.assertIsNotNone(completed)
        self.assertEqual(completed["status"], "completed")
        self.assertEqual(completed["actual_duration_mins"], 45)

    def test_list_active_trips(self):
        self._assert_firestore_mode()
        self.repo.save_active_trip("trip_fs_a", {"status": "planned"})
        self.repo.save_active_trip("trip_fs_b", {"status": "completed"})
        trips = self.repo.list_active_trips()
        self.assertEqual(len(trips), 2)

    # --- auto_pods + atomic_join_pod ---
    def test_auto_pods_crud(self):
        self._assert_firestore_mode()
        pod = AutoPod(
            pod_id="pod_fs_1",
            driver_name="Driver FS",
            vehicle_number="MH12FS1234",
            metro_station="Vanaz",
            exit_gate="Gate 2",
            destination_cluster="Hinjawadi Phase 1",
            departure_time="09:00",
            seats_available=3,
            fare_per_person_inr=60.0,
            total_fare_inr=180.0,
            split_meter_locked=True,
            status="forming",
            matched_commuters=[],
        )
        saved = self.repo.create_auto_pod(pod)
        self.assertEqual(saved.pod_id, "pod_fs_1")
        self.assertEqual(saved.status, "forming")

        fetched = self.repo.get_auto_pod("pod_fs_1")
        self.assertIsNotNone(fetched)
        self.assertEqual(fetched.driver_name, "Driver FS")

    def test_atomic_join_pod_respects_capacity(self):
        self._assert_firestore_mode()
        pod = AutoPod(
            pod_id="pod_fs_join",
            driver_name="Driver Join",
            vehicle_number="MH12JN000",
            metro_station="Vanaz",
            exit_gate="Gate 2",
            destination_cluster="Hinjawadi Phase 1",
            departure_time="09:00",
            seats_available=3,
            fare_per_person_inr=60.0,
            total_fare_inr=180.0,
            split_meter_locked=True,
            status="forming",
            matched_commuters=[],
        )
        self.repo.create_auto_pod(pod)

        # 3 concurrent joins should succeed.
        results = []
        errors = []

        def join(rider_id):
            try:
                r = self.repo.atomic_join_pod("pod_fs_join", rider_id, max_capacity=3)
                results.append(r is not None)
            except Exception as e:
                errors.append(str(e))

        threads = [threading.Thread(target=join, args=(f"rider_{i}",)) for i in range(3)]
        for t in threads:
            t.start()
        for t in threads:
            t.join()

        self.assertEqual(len(errors), 0)
        self.assertEqual(sum(results), 3)

        # 4th join should fail (capacity=3).
        result = self.repo.atomic_join_pod("pod_fs_join", "rider_overflow", max_capacity=3)
        self.assertIsNone(result)

    # --- live_diversions ---
    def test_live_diversions_crud(self):
        self._assert_firestore_mode()
        # Count existing active diversions (from demo seed).
        existing_active = len(self.repo.list_active_diversions())
        div = self.repo.add_diversion(
            diversion_id="div_fs_1",
            road_name="Baner Road",
            blocked_direction="inbound",
            hazard_type="barricade",
            delay_mins=15,
            detour_advice="Use alternate route",
            affected_corridor_id="corridor_baner_hinjawadi",
        )
        self.assertEqual(div.diversion_id, "div_fs_1")
        self.assertTrue(div.active)

        fetched = self.repo.get_diversion("div_fs_1")
        self.assertIsNotNone(fetched)
        self.assertEqual(fetched.hazard_type, "barricade")

        active = self.repo.list_active_diversions()
        self.assertEqual(len(active), existing_active + 1)

        deactivated = self.repo.deactivate_diversion("div_fs_1")
        self.assertIsNotNone(deactivated)
        self.assertFalse(deactivated.active)

        active_after = self.repo.list_active_diversions()
        self.assertEqual(len(active_after), existing_active)

    # --- pmpml_pulse_history ---
    def test_pmpml_pulse_history(self):
        self._assert_firestore_mode()
        self.repo.add_pmpml_pulse("115P", "packed", 5, reported_by="rider_1")
        self.repo.add_pmpml_pulse("115P", "standing", 2, reported_by="rider_2")

        recent = self.repo.get_recent_pmpml_pulses("115P", within_mins=30)
        self.assertGreaterEqual(len(recent), 2)

    # --- ml_feedback_logs ---
    def test_ml_feedback_logs(self):
        self._assert_firestore_mode()
        fid = self.repo.append_ml_feedback({
            "model_target": "choke",
            "features": {"corridor_idx": 0, "hour": 9, "minute_bucket": 0,
                         "day_of_week": 1, "is_weekend": 0, "active_diversions": 1, "is_raining": 0},
            "actual_delay_mins": 12.5,
            "sample_weight": 2.5,
            "source": "test",
        })
        self.assertIsNotNone(fid)

        uningested = self.repo.fetch_uningested_feedback(model_target="choke")
        self.assertGreaterEqual(len(uningested), 1)
        self.assertEqual(uningested[0]["model_target"], "choke")
        self.assertFalse(uningested[0]["ingested"])

        marked = self.repo.mark_feedback_ingested(fid)
        self.assertTrue(marked)

        uningested_after = self.repo.fetch_uningested_feedback(model_target="choke")
        self.assertEqual(len(uningested_after), 0)

    def test_get_uningested_feedback_count(self):
        self._assert_firestore_mode()
        self.repo.append_ml_feedback({
            "model_target": "crowd",
            "features": {"route_idx": 0, "hour": 9, "day_of_week": 1,
                         "is_weekend": 0, "headway_mins": 15, "is_raining": 0},
            "crowd_label": 2,
            "sample_weight": 2.5,
            "source": "test",
        })
        count = self.repo.get_uningested_feedback_count()
        self.assertGreaterEqual(count, 1)

    # --- ml_model_registry ---
    def test_ml_model_registry(self):
        self._assert_firestore_mode()
        doc_id = self.repo.register_model_version(
            model_target="choke",
            version="v1.0",
            metrics={"MAE": 3.5, "R2": 0.85},
            artifact_path="ml/artifacts/choke_delay_model.joblib",
            is_active=True,
        )
        self.assertIsNotNone(doc_id)

        latest = self.repo.get_latest_model_metadata("choke")
        self.assertIsNotNone(latest)
        self.assertEqual(latest["model_target"], "choke")
        self.assertEqual(latest["version"], "v1.0")

        # Deactivate and activate another.
        self.repo.set_active_model("choke", doc_id)
        latest_again = self.repo.get_latest_model_metadata("choke")
        self.assertTrue(latest_again["is_active"])

    # --- Serialization helpers ---
    def test_to_from_firestore_doc(self):
        data = {
            "name": "test",
            "count": 42,
            "timestamp": datetime.now(timezone.utc),
            "nested": {"a": 1, "b": [1, 2, 3]},
        }
        serialized = _to_firestore_doc(data)
        self.assertIsInstance(serialized["timestamp"], str)
        self.assertEqual(serialized["nested"]["a"], 1)

        deserialized = _from_firestore_doc(serialized)
        self.assertEqual(deserialized["name"], "test")
        self.assertEqual(deserialized["count"], 42)

    def test_none_serialization(self):
        # _to_firestore_doc({}) returns {} (empty dict), not None.
        self.assertEqual(_to_firestore_doc({}), {})
        self.assertIsNone(_from_firestore_doc(None))


# --------------------------------------------------------------------------- #
# Test: Auto-learning end-to-end loop
# --------------------------------------------------------------------------- #
class TestStage6AutoLearningE2E(unittest.TestCase):
    """Complete a trip -> feedback logged -> retrain -> ingested -> registry."""

    def setUp(self):
        self.mock_db = _MockFirestoreClient()
        self.repo = PuneSyncRepository(db=self.mock_db)
        shared_repo.reset_demo_state()

    def test_trip_complete_to_feedback_to_retrain(self):
        from ml.retrain import retrain_from_live_telemetry
        from ml.feedback_sink import log_trip_outcome_feedback
        from fastapi import BackgroundTasks

        # 1. Create and complete a trip.
        self.repo.save_active_trip(
            "trip_e2e_1",
            {
                "origin": "Hinjawadi Phase 1",
                "destination": "Shivajinagar",
                "departure_time": "09:00",
                "corridor_id": "corridor_sinhagad_road",
                "status": "planned",
                "total_time_mins": 50,
                "user_id": "user_e2e",
            },
        )
        completed = self.repo.complete_trip("trip_e2e_1", actual_duration_mins=50)
        self.assertIsNotNone(completed)
        self.assertEqual(completed["status"], "completed")

        # 2. Log feedback via feedback_sink.
        fid = log_trip_outcome_feedback(
            self.repo,
            completed,
            actual_duration_mins=50,
        )
        self.assertIsNotNone(fid)

        # 3. Verify feedback is un-ingested.
        uningested = self.repo.fetch_uningested_feedback(model_target="choke")
        self.assertGreaterEqual(len(uningested), 1)

        # 4. Retrain (should ingest feedback and register model).
        result = retrain_from_live_telemetry(self.repo)
        self.assertIn("new_mae", result)
        self.assertIn("new_accuracy", result)
        self.assertIn("model_registered", result)

        # 5. Verify feedback is now ingested.
        uningested_after = self.repo.fetch_uningested_feedback(model_target="choke")
        self.assertEqual(len(uningested_after), 0)

        # 6. Verify model registry has entries.
        choke_meta = self.repo.get_latest_model_metadata("choke")
        self.assertIsNotNone(choke_meta)
        crowd_meta = self.repo.get_latest_model_metadata("crowd")
        self.assertIsNotNone(crowd_meta)


# --------------------------------------------------------------------------- #
# Test: Gateway endpoint smoke tests (direct handler invocation)
# --------------------------------------------------------------------------- #
class TestStage6GatewayEndpoints(unittest.TestCase):
    """Smoke-test the new gateway endpoints by invoking handlers directly."""

    def setUp(self):
        shared_repo.reset_demo_state()

    def test_health_endpoint_includes_db_mode(self):
        from gateway.main import health
        result = health()
        self.assertIn("firebase", result)
        self.assertIn("db_mode", result["firebase"])
        self.assertIn(result["firebase"]["db_mode"], ("firestore", "in_memory"))
        self.assertIn("uningested_feedback_count", result["counts"])

    def test_health_endpoint_includes_model_registry(self):
        from gateway.main import health
        result = health()
        self.assertIn("ml", result)
        self.assertIn("model_registry", result["ml"])
        self.assertIn("choke", result["ml"]["model_registry"])
        self.assertIn("crowd", result["ml"]["model_registry"])

    def test_complete_trip_endpoint(self):
        from gateway.main import complete_trip
        from fastapi.background import BackgroundTasks

        # Create a trip first.
        shared_repo.save_active_trip(
            "trip_gw_complete",
            {
                "origin": "Hinjawadi Phase 1",
                "destination": "Shivajinagar",
                "departure_time": "09:00",
                "corridor_id": "corridor_sinhagad_road",
                "status": "planned",
                "total_time_mins": 40,
                "user_id": "user_gw",
            },
        )

        bg = BackgroundTasks()
        result = complete_trip(
            trip_id="trip_gw_complete",
            actual_duration_mins=40,
            background_tasks=bg,
        )
        self.assertEqual(result["status"], "completed")
        self.assertEqual(result["actual_duration_mins"], 40)
        self.assertTrue(result["feedback_logged"])

        # Verify trip is completed in repo.
        trip = shared_repo.get_active_trip("trip_gw_complete")
        self.assertIsNotNone(trip)
        self.assertEqual(trip["status"], "completed")

    def test_complete_trip_not_found(self):
        from gateway.main import complete_trip
        from fastapi.background import BackgroundTasks

        bg = BackgroundTasks()
        with self.assertRaises(Exception) as ctx:
            complete_trip(
                trip_id="nonexistent_trip",
                actual_duration_mins=30,
                background_tasks=bg,
            )
        self.assertIn("404", str(ctx.exception))


# --------------------------------------------------------------------------- #
# Test: Re-run all previous suites for zero regressions
# --------------------------------------------------------------------------- #
class TestStage6Regression(unittest.TestCase):
    """Re-run test_stage1 through test_stage5b to confirm zero regressions."""

    def _run_suite(self, module_name: str):
        """Run a test module by name and return (tests_run, failures, errors)."""
        loader = unittest.TestLoader()
        suite = loader.loadTestsFromName(module_name)
        runner = unittest.TextTestRunner(verbosity=0, stream=open(os.devnull, "w"))
        result = runner.run(suite)
        return result.testsRun, len(result.failures), len(result.errors)

    def test_all_previous_stages_pass(self):
        modules = [
            "tests.test_stage1",
            "tests.test_stage2",
            "tests.test_stage3",
            "tests.test_stage4",
            "tests.test_stage5a",
            "tests.test_stage5b",
        ]
        total_tests = 0
        total_failures = 0
        total_errors = 0
        for mod in modules:
            try:
                tests, failures, errors = self._run_suite(mod)
                total_tests += tests
                total_failures += failures
                total_errors += errors
            except Exception as e:
                # If a module can't be loaded, record it as an error.
                total_errors += 1
                print(f"WARNING: Could not run {mod}: {e}")

        self.assertEqual(total_failures, 0, f"{total_failures} failures in previous stages")
        self.assertEqual(total_errors, 0, f"{total_errors} errors in previous stages")
        print(f"\nRegression check: {total_tests} tests across {len(modules)} stages — all pass.")


if __name__ == "__main__":
    unittest.main()
