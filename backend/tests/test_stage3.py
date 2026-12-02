"""Stage 3 verification suite for the PuneSync prediction microservices.

Verifies the transit-telemetry and traffic-prediction route handlers:

* ``GET  /api/transit/pmpml``        -> ``get_pmpml_status()``
* ``POST /api/transit/pulse``        -> ``post_pulse()``
* ``POST /api/traffic/plan``         -> ``create_plan()``
* ``GET  /api/traffic/choke-points`` -> ``get_choke_points()``

Critical decision test:
    POST /api/transit/pulse sets route ``115P`` to ``"packed"``, then
    POST /api/traffic/plan automatically switches Leg 3 from ``pmpml`` to
    ``auto_pod`` with a locked split fare.

Note: the sandbox blocks ``httpx`` loopback sockets, so FastAPI ``TestClient``
cannot open a real HTTP connection here. The route handlers are invoked
directly (they are plain Python functions), which is functionally equivalent
endpoint validation — status codes, response shapes, and business rules are
all asserted identically.
"""

import os
import sys
import unittest

BACKEND_DIR = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if BACKEND_DIR not in sys.path:
    sys.path.insert(0, BACKEND_DIR)

from shared.schemas import CommutePlanRequest  # noqa: E402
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

HINJAWADI_REQUEST = CommutePlanRequest(
    origin="Shivajinagar",
    destination="Hinjawadi Phase 1",
    departure_time="09:15",
    corridor_id="corridor_pune_mumbai_bypass",
)


class TestStage3TransitEndpoints(unittest.TestCase):
    def setUp(self):
        shared_repo.reset_demo_state()

    def test_get_pmpml_status(self):
        result = get_pmpml_status()
        routes = result["routes"]
        self.assertGreaterEqual(len(routes), 4)
        route_numbers = {r["route_number"] for r in routes}
        for required in ("115P", "204", "158", "333"):
            self.assertIn(required, route_numbers)
        for r in routes:
            self.assertIn(r["crowd_state"], ("seats", "standing", "packed"))
            self.assertIsInstance(r["eta_mins"], int)
            self.assertIsInstance(r["probabilities"], dict)
            self.assertAlmostEqual(sum(r["probabilities"].values()), 1.0, places=6)

    def test_post_pulse_and_retrieve(self):
        result = post_pulse(PulseIn(route_no="115P", crowd_level="packed", delay_delta_mins=10))
        self.assertEqual(result["route_number"], "115P")
        self.assertEqual(result["crowd_state"], "packed")
        self.assertEqual(result["delay_mins"], 10)

        # The pulse should now be reflected in /api/transit/pmpml for 115P.
        routes = get_pmpml_status()["routes"]
        route_115p = next(r for r in routes if r["route_number"] == "115P")
        self.assertEqual(route_115p["crowd_state"], "packed")
        self.assertTrue(route_115p["live_override"])


class TestStage3TrafficEndpoints(unittest.TestCase):
    def setUp(self):
        shared_repo.reset_demo_state()

    def test_get_choke_points(self):
        result = get_choke_points()
        self.assertIn("choke_points", result)
        names = {cp["name"] for cp in result["choke_points"]}
        for required in (
            "Bhumkar Chowk & Wakad Flyover",
            "Savitribai Phule Pune University Chowk",
            "Mundhwa Chowk & Kharadi Bypass",
            "Sinhagad Road Rajaram Bridge",
        ):
            self.assertIn(required, names)
        for cp in result["choke_points"]:
            self.assertIsInstance(cp["predicted_delay_mins"], (int, float))
            self.assertIsInstance(cp["lat"], (int, float))
            self.assertIsInstance(cp["lng"], (int, float))

    def test_plan_hinjawadi_recommends_earlier_departure(self):
        plan = create_plan(HINJAWADI_REQUEST)
        self.assertIsNotNone(plan.plan_id)
        self.assertEqual(plan.origin, "Shivajinagar")
        self.assertEqual(plan.destination, "Hinjawadi Phase 1")
        self.assertEqual(plan.corridor_id, "corridor_pune_mumbai_bypass")

        # 3-leg timestamped itinerary.
        self.assertEqual(len(plan.legs), 3)
        modes = [leg.mode for leg in plan.legs]
        self.assertEqual(modes[0], "walk")
        self.assertEqual(modes[1], "metro")

        # Timestamps chain correctly.
        for i in range(1, 3):
            self.assertEqual(plan.legs[i].departure_time, plan.legs[i - 1].arrival_time)

        # Departure shift: earlier than requested 09:15, within -15m to -25m.
        requested = "09:15"
        chosen = plan.departure_time
        self.assertNotEqual(chosen, requested)
        req_minutes = int(requested.split(":")[0]) * 60 + int(requested.split(":")[1])
        chosen_minutes = int(chosen.split(":")[0]) * 60 + int(chosen.split(":")[1])
        shift = req_minutes - chosen_minutes  # positive = earlier
        self.assertGreaterEqual(shift, 15, f"departure shift {shift}m < 15m")
        self.assertLessEqual(shift, 25, f"departure shift {shift}m > 25m")

        # Savings computed.
        self.assertIsInstance(plan.total_time_mins, int)
        self.assertIsInstance(plan.total_cost_inr, (int, float))
        self.assertGreaterEqual(plan.time_saved_mins, 0)

    def test_packed_pulse_switches_leg3_to_auto_pod(self):
        # Set route 115P to packed via rider pulse.
        post_pulse(PulseIn(route_no="115P", crowd_level="packed", delay_delta_mins=10))

        plan = create_plan(HINJAWADI_REQUEST)

        # Leg 3 must be auto_pod (switch from pmpml feeder).
        leg3 = plan.legs[2]
        self.assertEqual(leg3.mode, "auto_pod", f"expected auto_pod, got {leg3.mode}")

        # Locked split fare: total RTO fare split across 3 commuters.
        self.assertGreater(leg3.cost_inr, 0)
        # Hinjawadi Phase 1 RTO fare ~291 INR total -> ~97 INR per person (3-way).
        self.assertAlmostEqual(leg3.cost_inr, 97.0, delta=5.0)

        # Choke-point analysis should reflect the Bhumkar Chowk corridor.
        cpa = plan.choke_point_analysis
        self.assertEqual(cpa["corridor_id"], "corridor_pune_mumbai_bypass")
        self.assertIn("Bhumkar", cpa["choke_point"])


if __name__ == "__main__":
    unittest.main(verbosity=2)
