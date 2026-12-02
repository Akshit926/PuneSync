"""Stage 4 verification suite for PuneSync execution microservices + gateway.

Tests (invoking route handlers / orchestrator functions directly, since the
sandbox blocks httpx loopback sockets):

1. POST /api/pods/match & POST /api/pods/simulate-join — lock a 3-rider pod
   (ready_to_board) with valid RTO split fare.
2. POST /api/diversions/report — Marathi barricade report parses cleanly into
   corridor_univ and persists.
3. Cross-service orchestration — create an active trip via POST /api/traffic/plan,
   then report a diversion / call POST /api/traffic/reroute and verify the trip
   dynamically swaps to an Auto-Pod.
4. GET /api/health, GET /api/corridors, POST /api/demo/reset.
"""

import os
import sys
import unittest

BACKEND_DIR = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if BACKEND_DIR not in sys.path:
    sys.path.insert(0, BACKEND_DIR)

from shared.schemas import (  # noqa: E402
    CommutePlanRequest,
    PodMatchRequest,
    DynamicRerouteRequest,
    DiversionRecord,
)
from services.app_state import shared_repo  # noqa: E402
from services.transit_telemetry.router import (  # noqa: E402
    get_pmpml_status,
    post_pulse,
    PulseIn,
)
from services.traffic_prediction.router import (  # noqa: E402
    create_plan,
    get_choke_points,
)
from services.pod_matching.router import (  # noqa: E402
    list_pods,
    match_pod,
    simulate_join,
)
from services.diversion_ai.router import (  # noqa: E402
    list_diversions,
    report_diversion,
)
from gateway.main import (  # noqa: E402
    health,
    corridors,
    reroute,
    demo_reset,
)
from gateway.orchestrator import (  # noqa: E402
    orchestrator,
)

HINJAWADI_REQUEST = CommutePlanRequest(
    origin="Shivajinagar",
    destination="Hinjawadi Phase 1",
    departure_time="09:15",
    corridor_id="corridor_pune_mumbai_bypass",
)


class TestStage4PodMatching(unittest.TestCase):
    def setUp(self):
        shared_repo.reset_demo_state()

    def test_match_and_simulate_join_locks_3_rider_pod(self):
        # First match creates a pod (Rider 1 takes seat 1 of 3).
        resp1 = match_pod(
            PodMatchRequest(
                metro_station="Vanaz",
                exit_gate="Gate 2",
                destination_cluster="Hinjawadi Phase 1",
                time_window_mins=10,
                max_commuters=3,
            )
        )
        self.assertIsNotNone(resp1)
        pod = resp1.pods[0]
        self.assertEqual(pod.status, "forming")
        self.assertEqual(pod.seats_available, 2)
        self.assertEqual(len(pod.matched_commuters), 1)
        # Locked RTO split fare: Hinjawadi Phase 1 ~291 INR total -> ~97 per person.
        self.assertAlmostEqual(pod.fare_per_person_inr, 97.0, delta=5.0)
        self.assertAlmostEqual(pod.total_fare_inr, 291.0, delta=5.0)
        self.assertTrue(pod.split_meter_locked)

        # Simulate two more riders joining -> 3/3 ready_to_board.
        sim1 = simulate_join(pod.pod_id)
        self.assertEqual(sim1["status"], "forming")
        self.assertEqual(sim1["seats_available"], 1)
        self.assertEqual(len(sim1["matched_commuters"]), 2)

        sim2 = simulate_join(pod.pod_id)
        self.assertEqual(sim2["status"], "ready_to_board")
        self.assertEqual(sim2["seats_available"], 0)
        self.assertEqual(len(sim2["matched_commuters"]), 3)
        self.assertIsNotNone(sim2["boarding_pass_code"])

    def test_list_pods_returns_seed_pods(self):
        pods = list_pods()
        self.assertGreaterEqual(len(pods), 2)
        pod_ids = {p["pod_id"] for p in pods}
        self.assertIn("pod_001", pod_ids)
        self.assertIn("pod_002", pod_ids)


class TestStage4DiversionAI(unittest.TestCase):
    def setUp(self):
        shared_repo.reset_demo_state()

    def test_marathi_barricade_report_parses_and_persists(self):
        # Marathi: "University chowk madhe metro kamamule rasta band aahe"
        # (University chowk, road blocked due to metro work)
        result = report_diversion(
            note="University chowk madhe metro kamamule rasta band aahe",
            corridor_id="corridor_ganeshkhind_road",
            lat=18.52,
            lng=73.80,
        )
        self.assertIsNotNone(result)
        diversion = result["diversion"]
        self.assertEqual(diversion["affected_corridor_id"], "corridor_ganeshkhind_road")
        self.assertEqual(diversion["road_name"], "Savitribai Phule Pune University Chowk")
        self.assertEqual(diversion["hazard_type"], "barricade")
        self.assertGreater(diversion["delay_mins"], 0)
        self.assertTrue(diversion["active"])
        self.assertEqual(result["affected_trips"], [])

        # Verify it appears in active diversions list.
        all_divs = list_diversions()
        div_ids = {d["diversion_id"] for d in all_divs}
        self.assertIn(diversion["diversion_id"], div_ids)

    def test_hindi_waterlogging_report(self):
        result = report_diversion(
            note="Kharadi bypass par pani bhara hua hai, rasta band hai",
            corridor_id="corridor_kharadi_bypass",
            lat=18.54,
            lng=73.92,
        )
        diversion = result["diversion"]
        self.assertEqual(diversion["hazard_type"], "waterlogging")
        self.assertEqual(diversion["affected_corridor_id"], "corridor_kharadi_bypass")


class TestStage4Orchestration(unittest.TestCase):
    def setUp(self):
        shared_repo.reset_demo_state()

    def test_cross_service_reroute_swaps_to_auto_pod(self):
        # 1. Create an active trip via the traffic planner.
        plan = create_plan(HINJAWADI_REQUEST)
        self.assertIsNotNone(plan.plan_id)
        self.assertEqual(len(plan.legs), 3)

        # Find the active trip that was created.
        trips = shared_repo.list_active_trips()
        self.assertGreaterEqual(len(trips), 1)
        trip = trips[-1]
        trip_id = trip["trip_id"]

        # 2. Report a diversion on the corridor (Bhumkar Chowk / Wakad Flyover).
        report_diversion(
            note="Bhumkar Chowk wakad flyover barricade road blocked",
            corridor_id="corridor_pune_mumbai_bypass",
            lat=18.60,
            lng=73.75,
        )

        # 3. Call the orchestrator reroute for this trip.
        reroute_req = DynamicRerouteRequest(
            trip_id=trip_id,
            current_lat=18.60,
            current_lng=73.75,
            next_waypoint="Hinjawadi",
            report_source="road_barricade",
        )
        resp = reroute(reroute_req)
        self.assertEqual(resp.status, "rerouted")
        self.assertTrue(resp.hazard_detected)
        self.assertGreater(resp.new_eta_mins, 0)
        self.assertGreater(resp.added_time_mins, 0)

        # 4. Verify the stored trip was updated as rerouted with auto_pod.
        updated = shared_repo.get_active_trip(trip_id)
        self.assertEqual(updated["status"], "rerouted")
        self.assertTrue(updated.get("leg3_switched_to_auto_pod"))
        self.assertIsNotNone(updated.get("auto_pod_id"))

    def test_on_new_diversion_marks_affected_trips(self):
        # Create a trip first.
        plan = create_plan(HINJAWADI_REQUEST)
        trips = shared_repo.list_active_trips()
        trip_id = trips[-1]["trip_id"]

        # Report a diversion matching the trip corridor.
        diversion = shared_repo.insert_diversion(
            DiversionRecord(
                diversion_id="div_test_orch",
                road_name="Baner Road",
                blocked_direction="both",
                hazard_type="construction",
                delay_mins=15,
                detour_advice="Use alternate route.",
                affected_corridor_id="corridor_pune_mumbai_bypass",
                reported_at="2026-12-02T09:00:00+05:30",
                source="rider_ping",
                active=True,
            )
        )

        affected = orchestrator.on_new_diversion(diversion)
        self.assertIn(trip_id, affected)

        updated = shared_repo.get_active_trip(trip_id)
        self.assertEqual(updated["status"], "rerouted")
        self.assertEqual(updated.get("diversion_id"), "div_test_orch")


class TestStage4Gateway(unittest.TestCase):
    def setUp(self):
        shared_repo.reset_demo_state()

    def test_health_endpoint(self):
        result = health()
        self.assertEqual(result["status"], "healthy")
        self.assertEqual(result["version"], "1.0.0")
        self.assertIn("gemini", result)
        self.assertIn("firebase", result)
        self.assertIn("counts", result)
        self.assertGreaterEqual(result["counts"]["active_pods"], 2)

    def test_corridors_endpoint(self):
        result = corridors()
        self.assertIn("metro_lines", result)
        self.assertIn("choke_points", result)
        self.assertIn("pmpml_feeders", result)
        self.assertIn("rto_fare_matrix", result)
        self.assertIn("active_diversions", result)
        # All 4 choke points present.
        self.assertGreaterEqual(len(result["choke_points"]), 4)

    def test_demo_reset(self):
        # Mutate state first.
        shared_repo.update_pmpml_status("115P", "Vanaz Gate 2", "packed", delay_mins=10)
        shared_repo.deactivate_diversion("div_baner_001")

        result = demo_reset()
        self.assertEqual(result["status"], "reset")

        # Verify state restored.
        pods = shared_repo.list_auto_pods()
        self.assertEqual(len(pods), 2)
        divs = shared_repo.list_active_diversions()
        self.assertEqual(len(divs), 1)
        self.assertTrue(divs[0].active)


if __name__ == "__main__":
    unittest.main(verbosity=2)
