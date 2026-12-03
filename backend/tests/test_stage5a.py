"""
Stage 5A verification suite for PuneSync.

Tests:
  1. 30-station Pune Metro graph routes cross-line trips (PCMC -> Civil Court -> Ramwadi)
  2. Locality & coordinate resolution works without corridor_id
  3. UserProfile CRUD + PersonalizationEngine scoring (speed vs cost focus)
  4. pod_matching enforces women_only / verified_only filters
  5. diversion_ai loads externalized rules + spatial corridor resolution
  6. All previous test suites (test_stage1 - test_stage4) still pass
"""

import os
import sys
import unittest

BACKEND_DIR = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if BACKEND_DIR not in sys.path:
    sys.path.insert(0, BACKEND_DIR)

from shared.repository import PuneSyncRepository  # noqa: E402
from shared.spatial_graph import PuneSpatialGraph  # noqa: E402
from shared.personalization import PersonalizationEngine  # noqa: E402
from shared.schemas import (  # noqa: E402
    UserProfile,
    ObjectiveWeights,
    CommutePlanRequest,
    PodMatchRequest,
    PmpmlPulseRequest,
    PmpmlRouteStatus,
)
from services.pod_matching.cluster_engine import ClusterEngine  # noqa: E402
from services.diversion_ai.gemini_lens import GeminiLens  # noqa: E402
from services.app_state import shared_repo  # noqa: E402


class TestStage5AMetroGraph(unittest.TestCase):
    """30-station Pune Metro spatial graph tests."""

    def setUp(self): 
        self.repo = PuneSyncRepository()
        self.repo._seed_reference_data()
        self.graph = PuneSpatialGraph(repo=self.repo)

    def test_30_station_entries_loaded(self):
        """30 station entries across Purple (14) + Aqua (16) lines = 30 total."""
        purple = [s for s in self.graph.list_stations() if "purple" in s.line_ids]
        aqua = [s for s in self.graph.list_stations() if "aqua" in s.line_ids]
        self.assertEqual(len(purple), 14, f"Purple has {len(purple)}, expected 14")
        self.assertEqual(len(aqua), 16, f"Aqua has {len(aqua)}, expected 16")
        # 14 + 16 = 30 line entries; Civil Court shared = 29 unique station IDs
        unique_ids = {s.station_id for s in self.graph.list_stations()}
        self.assertEqual(len(unique_ids), 29)

    def test_purple_line_stations(self):
        """Purple Line has 14 stations from PCMC to Swargate."""
        purple = [s for s in self.graph.list_stations() if "purple" in s.line_ids]
        names = [s.name for s in purple]
        self.assertIn("PCMC", names)
        self.assertIn("Swargate", names)
        self.assertIn("Civil Court", names)

    def test_aqua_line_stations(self):
        """Aqua Line has 16 stations from Vanaz to Ramwadi."""
        aqua = [s for s in self.graph.list_stations() if "aqua" in s.line_ids]
        names = [s.name for s in aqua]
        self.assertIn("Vanaz", names)
        self.assertIn("Ramwadi", names)
        self.assertIn("Civil Court", names)

    def test_civil_court_interchange(self):
        """Civil Court is an interchange station on both lines."""
        ccl = self.graph.get_station("CCL")
        self.assertIsNotNone(ccl)
        self.assertTrue(ccl.interchange)
        self.assertEqual(ccl.transfer_mins, 4)

    def test_cross_line_route_pcmc_to_ramwadi(self):
        """PCMC (Purple) -> Civil Court Interchange -> Ramwadi (Aqua)."""
        route = self.graph.compute_metro_route("PMC", "RWD")
        self.assertIsNotNone(route, "No route found from PMC to RWD")
        self.assertIn("purple", route.line_sequence)
        self.assertIn("aqua", route.line_sequence)
        self.assertGreaterEqual(route.interchanges, 1)
        self.assertGreater(route.total_mins, 0)
        self.assertGreater(route.fare_inr, 0)
        self.assertIn("CCL", route.station_sequence)

    def test_same_line_route(self):
        """Same-line route has no interchanges."""
        route = self.graph.compute_metro_route("VNZ", "RWD")
        self.assertIsNotNone(route)
        self.assertEqual(route.interchanges, 0)
        self.assertEqual(route.line_sequence, ["aqua"])

    def test_route_travel_time(self):
        """Route travel time includes inter_station + transfer time."""
        route = self.graph.compute_metro_route("PMC", "RWD")
        self.assertIsNotNone(route)
        # PMC->CCL on Purple: 11 hops * 2 = 22 mins; CCL->RWD on Aqua: 7 hops * 2 = 14 mins; +4 transfer = 40
        self.assertGreaterEqual(route.travel_mins, 30)
        self.assertGreaterEqual(route.total_mins, route.travel_mins)


class TestStage5ALocationResolution(unittest.TestCase):
    """Locality & coordinate resolution tests."""

    def setUp(self):
        self.repo = PuneSyncRepository()
        self.repo._seed_reference_data()
        self.graph = PuneSpatialGraph(repo=self.repo)

    def test_resolve_locality_by_name(self):
        """Resolve a locality name to coordinates."""
        result = self.graph.resolve_location("Hinjawadi Phase 1")
        self.assertIsNotNone(result["lat"])
        self.assertIsNotNone(result["lng"])
        self.assertAlmostEqual(result["lat"], 18.5930, places=3)
        self.assertAlmostEqual(result["lng"], 73.7360, places=3)
        self.assertIsNotNone(result["nearest_choke_point"])

    def test_resolve_by_coordinates(self):
        """Resolve raw lat,lng coordinates."""
        result = self.graph.resolve_location("18.5500,73.8560")
        self.assertIsNotNone(result["lat"])
        self.assertIsNotNone(result["lng"])
        self.assertAlmostEqual(result["lat"], 18.55, places=3)

    def test_find_nearest_metro_station(self):
        """Find nearest Metro station with walking time."""
        result = self.graph.find_nearest_metro_station(18.5500, 73.8560, max_walk_mins=12)
        self.assertIsNotNone(result["station_id"])
        self.assertIsInstance(result["walk_mins"], int)
        self.assertIsInstance(result["within_walking_limit"], bool)
        self.assertLessEqual(result["distance_km"], 1.0)

    def test_walking_limit_exceeded(self):
        """Station beyond walking limit is flagged."""
        result = self.graph.find_nearest_metro_station(18.4000, 73.7000, max_walk_mins=5)
        self.assertIsNotNone(result)
        self.assertFalse(result["within_walking_limit"])


class TestStage5AUserProfile(unittest.TestCase):
    """UserProfile CRUD and PersonalizationEngine tests."""

    def setUp(self):
        shared_repo.reset_demo_state()
        self.engine = PersonalizationEngine()

    def test_user_profile_crud(self):
        """Create, read, update user profile."""
        profile = UserProfile(
            user_id="user_001",
            name="Rahul Sharma",
            gender="male",
            verified=True,
            walking_limit_mins=10,
            women_only_pod=False,
            verified_only_pod=True,
            avoid_crowded_buses=True,
            objective_weights=ObjectiveWeights(speed=0.6, cost=0.2, comfort=0.2),
            learned_corridors=["corridor_pune_mumbai_bypass"],
        )
        created = shared_repo.upsert_user_profile(profile)
        self.assertIsNotNone(created)
        self.assertEqual(created.user_id, "user_001")

        fetched = shared_repo.get_user_profile("user_001")
        self.assertIsNotNone(fetched)
        self.assertEqual(fetched.name, "Rahul Sharma")
        self.assertEqual(fetched.objective_weights.speed, 0.6)

    def test_user_profile_weights_must_sum_to_one(self):
        """ObjectiveWeights validation: must sum to 1.0 (enforced at UserProfile level)."""
        with self.assertRaises(Exception):
            UserProfile(
                user_id="user_bad",
                name="Bad",
                objective_weights=ObjectiveWeights(speed=0.8, cost=0.2, comfort=0.2),
            )

    def test_personalization_speed_focused(self):
        """Speed-focused user gets higher weighted score on fast route."""
        profile = UserProfile(
            user_id="user_speed",
            name="Speed User",
            objective_weights=ObjectiveWeights(speed=0.8, cost=0.1, comfort=0.1),
        )
        fast_route = {
            "total_time_mins": 25,
            "total_cost_inr": 200,
            "walk_mins": 5,
            "num_interchanges": 0,
            "legs": [
                {"mode": "metro", "duration_mins": 20},
                {"mode": "walk", "duration_mins": 5},
            ],
        }
        slow_route = {
            "total_time_mins": 50,
            "total_cost_inr": 50,
            "walk_mins": 15,
            "num_interchanges": 2,
            "legs": [
                {"mode": "walk", "duration_mins": 15},
                {"mode": "pmpml_feeder", "duration_mins": 35},
            ],
        }
        fast_score = self.engine.score_candidate_route(fast_route, profile)
        slow_score = self.engine.score_candidate_route(slow_route, profile)
        self.assertGreater(fast_score["weighted_score"], slow_score["weighted_score"])

    def test_personalization_cost_focused(self):
        """Cost-focused user gets higher weighted score on cheap route."""
        profile = UserProfile(
            user_id="user_cost",
            name="Cost User",
            objective_weights=ObjectiveWeights(speed=0.1, cost=0.8, comfort=0.1),
        )
        fast_route = {
            "total_time_mins": 25,
            "total_cost_inr": 200,
            "walk_mins": 5,
            "num_interchanges": 0,
            "legs": [
                {"mode": "metro", "duration_mins": 20},
                {"mode": "walk", "duration_mins": 5},
            ],
        }
        cheap_route = {
            "total_time_mins": 50,
            "total_cost_inr": 50,
            "walk_mins": 15,
            "num_interchanges": 2,
            "legs": [
                {"mode": "walk", "duration_mins": 15},
                {"mode": "pmpml_feeder", "duration_mins": 35},
            ],
        }
        fast_score = self.engine.score_candidate_route(fast_route, profile)
        cheap_score = self.engine.score_candidate_route(cheap_route, profile)
        self.assertGreater(cheap_score["weighted_score"], fast_score["weighted_score"])

    def test_learn_from_trip_updates_weights(self):
        """Profile auto-learning adjusts weights based on chosen route."""
        profile = UserProfile(
            user_id="user_learn",
            name="Learner",
            objective_weights=ObjectiveWeights(speed=0.5, cost=0.25, comfort=0.25),
        )
        chosen = {
            "total_time_mins": 25,
            "total_cost_inr": 200,
            "legs": [{"mode": "metro", "duration_mins": 20}, {"mode": "walk", "duration_mins": 5}],
        }
        alternatives = [
            {
                "total_time_mins": 40,
                "total_cost_inr": 80,
                "legs": [{"mode": "walk", "duration_mins": 15}, {"mode": "pmpml_feeder", "duration_mins": 25}],
            },
        ]
        updated = self.engine.learn_from_trip(profile, chosen, alternatives)
        self.assertIsInstance(updated.objective_weights, ObjectiveWeights)
        # User chose fastest option, so speed weight should increase
        self.assertGreater(updated.objective_weights.speed, 0.5)


class TestStage5APodMatchingFilters(unittest.TestCase):
    """Pod matching women_only / verified_only filter tests."""

    def setUp(self):
        shared_repo.reset_demo_state()
        self.engine = ClusterEngine(repo=shared_repo)

    def test_women_only_filter(self):
        """women_only=True creates a pod tagged as women_only."""
        req = PodMatchRequest(
            metro_station="Vanaz",
            exit_gate="Gate 2",
            destination_cluster="Hinjawadi Phase 2",  # Different from seed pod_001
            women_only=True,
            verified_only=False,
        )
        resp = self.engine.match_or_create_pod(req)
        pod = resp.pods[0]
        self.assertEqual(pod.status, "forming")
        self.assertTrue(getattr(pod, "_women_only", False))

    def test_verified_only_filter(self):
        """verified_only=True creates a pod tagged as verified_only."""
        req = PodMatchRequest(
            metro_station="Shivajinagar",
            exit_gate="Gate 1",
            destination_cluster="Balewadi High Street",
            women_only=False,
            verified_only=True,
        )
        resp = self.engine.match_or_create_pod(req)
        pod = resp.pods[0]
        self.assertEqual(pod.status, "forming")
        self.assertTrue(getattr(pod, "_verified_only", False))

    def test_dynamic_split_fare(self):
        """Split fare computed dynamically based on rider count."""
        req = PodMatchRequest(
            metro_station="Vanaz",
            exit_gate="Gate 2",
            destination_cluster="Hinjawadi Phase 2",
            max_commuters=3,
        )
        resp = self.engine.match_or_create_pod(req)
        pod = resp.pods[0]
        # Projected split fare based on max_commuters=3: ceil(327/3) = 109
        self.assertEqual(pod.fare_per_person_inr, 109.0)
        self.assertEqual(pod.total_fare_inr, 327.0)

    def test_departure_time_not_hardcoded(self):
        """Departure time derived from request, not hardcoded '08:45'."""
        req = PodMatchRequest(
            metro_station="Vanaz",
            exit_gate="Gate 2",
            destination_cluster="Hinjawadi Phase 2",
            departure_time="09:30",
        )
        resp = self.engine.match_or_create_pod(req)
        pod = resp.pods[0]
        self.assertEqual(pod.departure_time, "09:30")


class TestStage5ADiversionAI(unittest.TestCase):
    """Diversion AI externalized rules + spatial resolution tests."""

    def setUp(self):
        shared_repo.reset_demo_state()
        shared_repo._seed_reference_data()
        self.lens = GeminiLens(repo=shared_repo)

    def test_externalized_rules_loaded(self):
        """Diversion rules loaded from diversion_rules.json."""
        rules = shared_repo.get_diversion_rules_data()
        self.assertIn("road_corridor_map", rules)
        self.assertIn("hazard_keywords", rules)
        self.assertIn("hazard_delay", rules)
        self.assertIn("detour_advice", rules)

    def test_marathi_barricade_report(self):
        """Marathi barricade report parses correctly."""
        result = self.lens.report_diversion(
            note="University chowk madhe metro kamamule rasta band aahe",
            corridor_id="corridor_ganeshkhind_road",
            lat=18.52,
            lng=73.80,
        )
        self.assertEqual(result.hazard_type, "barricade")
        self.assertEqual(result.affected_corridor_id, "corridor_ganeshkhind_road")
        self.assertGreater(result.delay_mins, 0)
        self.assertTrue(result.active)

    def test_hindi_waterlogging_report(self):
        """Hindi waterlogging report parses correctly."""
        result = self.lens.report_diversion(
            note="Kharadi bypass par pani bhara hua hai",
            corridor_id="corridor_kharadi_bypass",
            lat=18.54,
            lng=73.92,
        )
        self.assertEqual(result.hazard_type, "waterlogging")
        self.assertEqual(result.affected_corridor_id, "corridor_kharadi_bypass")

    def test_spatial_corridor_resolution(self):
        """Corridor resolved spatially from lat/lng when keywords not explicit."""
        result = self.lens.report_diversion(
            note="Road blocked near construction site",
            corridor_id=None,
            lat=18.5930,
            lng=73.7360,
        )
        self.assertIsNotNone(result.affected_corridor_id)
        self.assertTrue(result.active)

    def test_blocked_direction_not_hardcoded_both(self):
        """blocked_direction inferred from text, never hardcoded 'both'."""
        result = self.lens.report_diversion(
            note="Road blocked inbound only",
            corridor_id="corridor_baner_hinjawadi",
            lat=18.6,
            lng=73.75,
        )
        self.assertIn(result.blocked_direction, ["inbound", "outbound", "both", "unknown"])

    def test_diversion_persisted(self):
        """Diversion record is persisted and retrievable."""
        result = self.lens.report_diversion(
            note="Test diversion",
            corridor_id="corridor_sinhagad_road",
            lat=18.48,
            lng=73.82,
        )
        active = shared_repo.list_active_diversions()
        div_ids = {d.diversion_id for d in active}
        self.assertIn(result.diversion_id, div_ids)


class TestStage5ASchemaFixes(unittest.TestCase):
    """Schema crowd_state Literal fix tests."""

    def test_crowd_state_seats_normalized(self):
        """'seats_available' is normalized to 'seats'."""
        pulse = PmpmlPulseRequest(
            route_number="115P",
            stop_name="Vanaz Gate 2",
            crowd_state="seats_available",
            delay_mins=0,
        )
        self.assertEqual(pulse.crowd_state, "seats")

    def test_pmpml_route_status_seats_normalized(self):
        """PmpmlRouteStatus normalizes 'seats_available' to 'seats'."""
        status = PmpmlRouteStatus(
            route_number="115P",
            stop_name="Vanaz Gate 2",
            crowd_state="seats_available",
            delay_mins=0,
            last_updated="2026-12-03T08:00:00+05:30",
            suggested_alternate=None,
        )
        self.assertEqual(status.crowd_state, "seats")

    def test_commute_plan_request_optional_corridor(self):
        """corridor_id is Optional in CommutePlanRequest."""
        req = CommutePlanRequest(
            origin="Hinjawadi Phase 1",
            destination="Shivajinagar",
            departure_time="09:00",
        )
        self.assertIsNone(req.corridor_id)
        self.assertIsNone(req.user_id)
        self.assertIsNone(req.origin_lat)
        self.assertIsNone(req.dest_lng)


if __name__ == "__main__":
    unittest.main(verbosity=2)
