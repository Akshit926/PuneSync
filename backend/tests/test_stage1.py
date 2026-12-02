"""Stage 1 verification script for PuneSync.

Validates:
  1. All 4 reference JSON datasets load without schema errors.
  2. PuneSyncRepository initialises and gracefully falls back to in-memory mode.
  3. Auto-Pod creation / lookup / status update.
  4. PMPML status update / lookup.
  5. Diversion insertion / active list / deactivation.
  6. reset_demo_state() restores initial seed state.

Run:  python backend/tests/test_stage1.py
"""

import json
import os
import sys
import unittest

# Ensure `backend/` is importable as the `shared` package root.
sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))

from shared.config import is_firebase_configured  # noqa: E402
from shared.repository import PuneSyncRepository  # noqa: E402
from shared.schemas import (  # noqa: E402
    AutoPod,
    CommutePlanRequest,
    CommutePlanResponse,
    DiversionGeminiSchema,
    DiversionRecord,
    DynamicRerouteRequest,
    DynamicRerouteResponse,
    ItineraryLeg,
    PmpmlPulseRequest,
    PmpmlRouteStatus,
    PodMatchRequest,
    PodMatchResponse,
)

DATA_DIR = os.path.join(os.path.dirname(__file__), "..", "shared", "data")
DATA_FILES = [
    "pune_metro_gtfs.json",
    "pmpml_feeders.json",
    "choke_points.json",
    "rto_fare_matrix.json",
]


class TestStage1Datasets(unittest.TestCase):
    def test_all_datasets_load(self):
        for fname in DATA_FILES:
            path = os.path.join(DATA_DIR, fname)
            self.assertTrue(os.path.isfile(path), f"{fname} missing")
            with open(path, "r", encoding="utf-8") as fh:
                data = json.load(fh)
            self.assertIsInstance(data, dict, f"{fname} should be a JSON object")

    def test_metro_dataset_schema(self):
        with open(os.path.join(DATA_DIR, "pune_metro_gtfs.json")) as fh:
            data = json.load(fh)
        self.assertIn("lines", data)
        line_ids = {l["line_id"] for l in data["lines"]}
        self.assertIn("aqua", line_ids)
        self.assertIn("purple", line_ids)
        # Every station needs lat/lng and exit_gates.
        for line in data["lines"]:
            for st in line["stations"]:
                self.assertIsInstance(st["lat"], (int, float))
                self.assertIsInstance(st["lng"], (int, float))
                self.assertIsInstance(st["exit_gates"], list)
                self.assertGreater(len(st["exit_gates"]), 0)
        # Key exit gates documented.
        self.assertEqual(data["key_exit_gates"]["Vanaz"], "Gate 2")
        self.assertEqual(data["key_exit_gates"]["Shivajinagar"], "Gate 1")
        self.assertEqual(data["key_exit_gates"]["Ramwadi"], "Gate 3")

    def test_pmpml_feeders_schema(self):
        with open(os.path.join(DATA_DIR, "pmpml_feeders.json")) as fh:
            data = json.load(fh)
        route_numbers = {r["route_number"] for r in data["routes"]}
        for required in ("115P", "204", "158", "333"):
            self.assertIn(required, route_numbers)
        for r in data["routes"]:
            for field in (
                "route_number",
                "metro_station",
                "exit_gate",
                "destination_cluster",
                "base_headway_mins",
                "duration_mins",
                "base_fare_inr",
            ):
                self.assertIn(field, r)

    def test_choke_points_schema(self):
        with open(os.path.join(DATA_DIR, "choke_points.json")) as fh:
            data = json.load(fh)
        names = {cp["name"] for cp in data["choke_points"]}
        for required in (
            "Bhumkar Chowk & Wakad Flyover",
            "Savitribai Phule Pune University Chowk",
            "Mundhwa Chowk & Kharadi Bypass",
            "Sinhagad Road Rajaram Bridge",
        ):
            self.assertIn(required, names)
        for cp in data["choke_points"]:
            self.assertIsInstance(cp["lat"], (int, float))
            self.assertIsInstance(cp["lng"], (int, float))
            self.assertIsInstance(cp["peak_windows"], list)
            self.assertIsInstance(cp["baseline_peak_delay_mins"], int)
            self.assertIsInstance(cp["recommended_departure_shift_mins"], int)

    def test_rto_fare_matrix_schema(self):
        with open(os.path.join(DATA_DIR, "rto_fare_matrix.json")) as fh:
            data = json.load(fh)
        rule = data["tariff_rule"]
        self.assertEqual(rule["base_distance_km"], 1.5)
        self.assertIsInstance(rule["per_km_rate_inr"], int)
        cluster_ids = {c["cluster_id"] for c in data["destination_clusters"]}
        for required in ("hinjawadi_ph1", "hinjawadi_ph2", "balewadi_high_street", "eon_it_park", "magarpatta_city"):
            self.assertIn(required, cluster_ids)


class TestStage1Schemas(unittest.TestCase):
    def test_pydantic_models_instantiate(self):
        req = CommutePlanRequest(
            origin="Shivajinagar",
            destination="Hinjawadi Phase 1",
            departure_time="08:30",
            corridor_id="corridor_ganeshkhind_road",
        )
        self.assertEqual(req.departure_time, "08:30")

        with self.assertRaises(Exception):
            CommutePlanRequest(
                origin="A", destination="B", departure_time="25:00", corridor_id="x"
            )

        leg = ItineraryLeg(
            leg_id="leg_1",
            mode="metro",
            from_stop="Vanaz",
            to_stop="Shivajinagar",
            departure_time="08:00",
            arrival_time="08:20",
            duration_mins=20,
            distance_km=12.0,
            cost_inr=30.0,
            confidence_score=0.95,
        )
        resp = CommutePlanResponse(
            plan_id="plan_1",
            origin="Shivajinagar",
            destination="Hinjawadi Phase 1",
            departure_time="08:30",
            corridor_id="corridor_x",
            choke_point_analysis={},
            direct_road_comparison={},
            legs=[leg],
            total_time_mins=45,
            total_cost_inr=120.0,
            time_saved_mins=15,
            money_saved_inr=40.0,
            generated_at="2026-12-02T08:00:00+05:30",
        )
        self.assertEqual(resp.total_time_mins, 45)

        pod_req = PodMatchRequest(
            metro_station="Vanaz",
            exit_gate="Gate 2",
            destination_cluster="Hinjawadi Phase 1",
        )
        self.assertEqual(pod_req.time_window_mins, 10)

        pod = AutoPod(
            pod_id="pod_t",
            driver_name="Driver",
            vehicle_number="MH12 XX 0000",
            metro_station="Vanaz",
            exit_gate="Gate 2",
            destination_cluster="Hinjawadi Phase 1",
            departure_time="08:45",
            seats_available=3,
            fare_per_person_inr=97.0,
            total_fare_inr=291.0,
            split_meter_locked=True,
            status="forming",
        )
        pod_resp = PodMatchResponse(
            match_id="match_1",
            metro_station="Vanaz",
            exit_gate="Gate 2",
            destination_cluster="Hinjawadi Phase 1",
            pods=[pod],
            boarding_pass_url=None,
            created_at="2026-12-02T08:00:00+05:30",
        )
        self.assertEqual(len(pod_resp.pods), 1)

        pulse = PmpmlPulseRequest(
            route_number="115P",
            stop_name="Vanaz Gate 2",
            crowd_state="packed",
            delay_mins=8,
        )
        status = PmpmlRouteStatus(
            route_number="115P",
            stop_name="Vanaz Gate 2",
            crowd_state="packed",
            delay_mins=8,
            last_updated="2026-12-02T08:00:00+05:30",
            suggested_alternate="auto_pod",
        )
        self.assertEqual(status.crowd_state, "packed")

        div_schema = DiversionGeminiSchema(
            road_name="Baner Road",
            blocked_direction="both",
            hazard_type="construction",
            delay_mins=15,
            detour_advice="Use alternate highway.",
            affected_corridor_id="corridor_baner_hinjawadi",
        )
        diversion = DiversionRecord(
            diversion_id="div_1",
            road_name="Baner Road",
            blocked_direction="both",
            hazard_type="construction",
            delay_mins=15,
            detour_advice="Use alternate highway.",
            affected_corridor_id="corridor_baner_hinjawadi",
            reported_at="2026-12-02T08:00:00+05:30",
            source="gemini_vision",
        )
        self.assertTrue(diversion.active)

        rr_req = DynamicRerouteRequest(
            trip_id="trip_1",
            current_lat=18.54,
            current_lng=73.81,
            next_waypoint="Hinjawadi",
            report_source="gemini_vision",
        )
        rr_resp = DynamicRerouteResponse(
            reroute_id="rr_1",
            trip_id="trip_1",
            hazard_detected=True,
            diversion={"road_name": "Baner Road"},
            new_eta_mins=50,
            added_time_mins=10,
            status="rerouted",
        )
        self.assertEqual(rr_resp.status, "rerouted")


class TestStage1Repository(unittest.TestCase):
    def setUp(self):
        self.repo = PuneSyncRepository()

    def test_initialisation_in_memory_fallback(self):
        # No Firebase credentials in this environment -> in-memory mode.
        self.assertFalse(is_firebase_configured())
        self.assertFalse(self.repo._use_firestore)
        # Reference data loaded.
        self.assertIn("lines", self.repo.get_metro_data())
        self.assertIn("routes", self.repo.get_feeders_data())
        self.assertIn("choke_points", self.repo.get_choke_points_data())
        self.assertIn("tariff_rule", self.repo.get_fare_matrix_data())
        # Seed state present: 2 forming pods + 1 Baner Road diversion.
        self.assertEqual(len(self.repo.list_auto_pods()), 2)
        self.assertEqual(len(self.repo.list_active_diversions()), 1)

    def test_thread_safe(self):
        import threading

        errors = []

        def worker():
            try:
                for i in range(50):
                    pod = AutoPod(
                        pod_id=f"pod_thread_{i}",
                        driver_name="D",
                        vehicle_number="MH00 0000",
                        metro_station="Vanaz",
                        exit_gate="Gate 1",
                        destination_cluster="Hinjawadi Phase 1",
                        departure_time="09:00",
                        seats_available=1,
                        fare_per_person_inr=50.0,
                        total_fare_inr=50.0,
                        split_meter_locked=True,
                        status="forming",
                    )
                    self.repo.create_auto_pod(pod)
                    self.repo.get_auto_pod(f"pod_thread_{i}")
                    self.repo.update_auto_pod_status(f"pod_thread_{i}", "boarding")
            except Exception as exc:  # noqa: BLE001
                errors.append(exc)

        threads = [threading.Thread(target=worker) for _ in range(5)]
        for t in threads:
            t.start()
        for t in threads:
            t.join()
        self.assertEqual(errors, [])
        # Clean up the thread-created pods so reset state is predictable.
        for i in range(50):
            self.repo._doc_delete("auto_pods", f"pod_thread_{i}")

    def test_pod_create_lookup_update(self):
        pod = AutoPod(
            pod_id="pod_test_1",
            driver_name="Test Driver",
            vehicle_number="MH12 TT 0001",
            metro_station="Ramwadi",
            exit_gate="Gate 3",
            destination_cluster="EON IT Park Kharadi",
            departure_time="09:15",
            seats_available=2,
            fare_per_person_inr=37.0,
            total_fare_inr=74.0,
            split_meter_locked=True,
            status="forming",
        )
        created = self.repo.create_auto_pod(pod)
        self.assertIsNotNone(created)
        self.assertEqual(created.pod_id, "pod_test_1")
        self.assertEqual(created.status, "forming")

        fetched = self.repo.get_auto_pod("pod_test_1")
        self.assertIsNotNone(fetched)
        self.assertEqual(fetched.driver_name, "Test Driver")

        updated = self.repo.update_auto_pod_status("pod_test_1", "boarding")
        self.assertIsNotNone(updated)
        self.assertEqual(updated.status, "boarding")

        self.assertIsNone(self.repo.get_auto_pod("does_not_exist"))

    def test_pmpml_status_update_lookup(self):
        status = self.repo.update_pmpml_status(
            route_number="115P",
            stop_name="Vanaz Gate 2",
            crowd_state="packed",
            delay_mins=10,
            suggested_alternate="auto_pod",
        )
        self.assertEqual(status.crowd_state, "packed")
        self.assertEqual(status.delay_mins, 10)

        fetched = self.repo.get_pmpml_status("115P", "Vanaz Gate 2")
        self.assertIsNotNone(fetched)
        self.assertEqual(fetched.crowd_state, "packed")

        self.assertIsNone(self.repo.get_pmpml_status("999X", "Nowhere"))

    def test_diversion_insert_and_deactivate(self):
        diversion = DiversionRecord(
            diversion_id="div_test_1",
            road_name="Baner Road",
            blocked_direction="both",
            hazard_type="construction",
            delay_mins=15,
            detour_advice="Detour via Balewadi.",
            affected_corridor_id="corridor_baner_hinjawadi",
            reported_at="2026-12-02T08:00:00+05:30",
            source="gemini_vision",
        )
        inserted = self.repo.insert_diversion(diversion)
        self.assertIsNotNone(inserted)
        self.assertEqual(inserted.diversion_id, "div_test_1")

        active = self.repo.list_active_diversions()
        ids = {d.diversion_id for d in active}
        self.assertIn("div_test_1", ids)
        # Baner Road seed diversion should also be present.
        self.assertIn("div_baner_001", ids)

        deactivated = self.repo.deactivate_diversion("div_test_1")
        self.assertIsNotNone(deactivated)
        self.assertFalse(deactivated.active)
        active_after = self.repo.list_active_diversions()
        self.assertNotIn("div_test_1", {d.diversion_id for d in active_after})

    def test_active_trips(self):
        trip = self.repo.create_active_trip(
            "trip_test_1",
            {
                "origin": "Vanaz",
                "destination": "Hinjawadi Phase 1",
                "status": "en_route",
                "current_lat": 18.54,
                "current_lng": 73.81,
            },
        )
        self.assertEqual(trip["trip_id"], "trip_test_1")
        self.assertEqual(trip["status"], "en_route")

        fetched = self.repo.get_active_trip("trip_test_1")
        self.assertIsNotNone(fetched)
        self.assertEqual(fetched["origin"], "Vanaz")

        updated = self.repo.update_active_trip("trip_test_1", {"status": "rerouted"})
        self.assertIsNotNone(updated)
        self.assertEqual(updated["status"], "rerouted")

    def test_reset_demo_state(self):
        # Mutate state.
        self.repo.update_pmpml_status("115P", "Vanaz Gate 2", "standing", delay_mins=5)
        self.repo.deactivate_diversion("div_baner_001")
        self.repo.create_active_trip("trip_tmp", {"status": "en_route"})

        self.repo.reset_demo_state()

        # Reference data intact.
        self.assertIn("lines", self.repo.get_metro_data())
        # Live state restored to seed.
        self.assertEqual(len(self.repo.list_auto_pods()), 2)
        self.assertEqual({p.pod_id for p in self.repo.list_auto_pods()}, {"pod_001", "pod_002"})
        active = self.repo.list_active_diversions()
        self.assertEqual(len(active), 1)
        self.assertEqual(active[0].diversion_id, "div_baner_001")
        self.assertTrue(active[0].active)
        self.assertEqual(len(self.repo.list_active_trips()), 0)


if __name__ == "__main__":
    unittest.main(verbosity=2)
