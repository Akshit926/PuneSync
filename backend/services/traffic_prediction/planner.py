"""PuneSync Traffic Prediction — Commute Planner (Decision Engine 1).

Builds the complete **Timestamped Door-to-Door Execution Plan**
(``CommutePlanResponse``):

* Compares the **Direct Road Route** (full choke-point delay + active
  diversions) against the **PuneSync Synchronized Multimodal Plan**
  (``Walk -> Pune Metro -> Last-Mile Feeder / Shared Auto-Pod``).
* **Automatic Crowd & ETA Decision Rule:** queries the crowd engine for the
  corridor's PMPML feeder. If the feeder's live/predicted status is
  ``"packed"`` **or** ``eta_mins > 12``, Leg 3 is automatically switched from
  PMPML Bus to a **Pre-Matched Shared Auto-Pod** using the Pune RTO split fare
  from ``rto_fare_matrix.json``.
* Computes exact ``start_time``, ``end_time``, ``duration_mins``,
  ``cost_inr`` and net time/money saved, and persists the trip to
  ``PuneSyncRepository.active_trips``.
"""

import os
import sys
import uuid
from datetime import datetime, timezone, timedelta
from typing import Any, Dict, List, Optional, Tuple

BACKEND_DIR = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
if BACKEND_DIR not in sys.path:
    sys.path.insert(0, BACKEND_DIR)

from shared.repository import PuneSyncRepository  # noqa: E402
from shared.schemas import (  # noqa: E402
    CommutePlanRequest,
    CommutePlanResponse,
    ItineraryLeg,
)
from services.traffic_prediction.predictor import DelayPredictor  # noqa: E402
from services.transit_telemetry.crowd_engine import CrowdEngine  # noqa: E402

# Default planning reference day (no date is supplied in Stage 3 requests).
PLAN_DAY_OF_WEEK = 1  # Tuesday
PLAN_IS_WEEKEND = 0

# Fixed leg assumptions (minutes / INR).
WALK_TO_METRO_MINS = 8
WALK_COST = 0.0
METRO_MINS = 20
METRO_COST = 30.0
METRO_DISTANCE_KM = 12.0

# Direct-road base travel duration (mins) used when no live road data exists.
DIRECT_ROAD_BASE_MINS = 50
DIRECT_ROAD_COST_INR = 320.0  # full taxi/auto fare for comparison

# Confidence scores.
CONFIDENCE_HIGH = 0.92
CONFIDENCE_MED = 0.75


class CommutePlanner:
    def __init__(self, repo=None) -> None:
        self.repo = repo or PuneSyncRepository()
        self.predictor = DelayPredictor(repo=self.repo)
        self.crowd_engine = CrowdEngine(repo=self.repo)

        self.choke_points: List[Dict[str, Any]] = self.repo.get_choke_points_data()[
            "choke_points"
        ]
        self.feeders: List[Dict[str, Any]] = self.repo.get_feeders_data()["routes"]
        self.fare_matrix: Dict[str, Any] = self.repo.get_fare_matrix_data()

    # ------------------------------------------------------------------ #
    # Helpers
    # ------------------------------------------------------------------ #
    @staticmethod
    def _add_minutes(time_str: str, delta_mins: int) -> str:
        dt = datetime.strptime(time_str, "%H:%M") + timedelta(minutes=delta_mins)
        return dt.strftime("%H:%M")

    @staticmethod
    def _time_diff_mins(start: str, end: str) -> int:
        s = datetime.strptime(start, "%H:%M")
        e = datetime.strptime(end, "%H:%M")
        if e < s:
            e += timedelta(days=1)
        return int((e - s).total_seconds() // 60)

    def _find_choke(self, corridor_id: str) -> Optional[Dict[str, Any]]:
        for cp in self.choke_points:
            if cp["corridor_id"] == corridor_id:
                return cp
        return None

    def _find_feeder_for_destination(self, destination: str) -> Optional[Dict[str, Any]]:
        for f in self.feeders:
            if f["destination_cluster"].lower() == destination.lower():
                return f
        # Fallback: substring match.
        for f in self.feeders:
            if destination.lower() in f["destination_cluster"].lower():
                return f
        return None

    def _find_cluster_fare(self, destination: str) -> Optional[Dict[str, Any]]:
        for c in self.fare_matrix.get("destination_clusters", []):
            if c["name"].lower() == destination.lower() or c["cluster_id"] == destination.lower():
                return c
        return None

    # ------------------------------------------------------------------ #
    # Leg construction
    # ------------------------------------------------------------------ #
    def _build_multimodal_legs(
        self,
        request: CommutePlanRequest,
        departure_time: str,
        choke: Optional[Dict[str, Any]],
    ) -> Tuple[List[ItineraryLeg], Dict[str, Any]]:
        """Build the 3-leg multimodal itinerary.

        Returns (legs, leg3_decision) where leg3_decision records whether the
        last-mile leg is a PMPML feeder or a shared Auto-Pod and why.
        """
        destination = request.destination
        origin = request.origin

        # Metro stations: fixed reasonable mapping for Pune corridors.
        origin_metro = "Shivajinagar Metro"
        dest_metro = "Vanaz Metro"  # serves Hinjawadi / Balewadi feeders

        leg1_departure = departure_time
        leg1_arrival = self._add_minutes(leg1_departure, WALK_TO_METRO_MINS)

        leg2_departure = leg1_arrival
        leg2_arrival = self._add_minutes(leg2_departure, METRO_MINS)

        # --- Leg 3: last-mile decision -----------------------------------
        feeder = self._find_feeder_for_destination(destination)
        cluster_fare = self._find_cluster_fare(destination)

        hour = int(departure_time.split(":")[0])
        crowd = self.crowd_engine.predict(feeder["route_number"], hour) if feeder else None

        use_auto_pod = False
        switch_reason = ""
        if crowd is not None:
            if crowd["final_class"] == "packed" or crowd["eta_mins"] > 12:
                use_auto_pod = True
                switch_reason = (
                    f"feeder {feeder['route_number']} is {crowd['final_class']} "
                    f"(eta {crowd['eta_mins']}m) -> auto_pod"
                )
        else:
            # No feeder for this destination: default to auto_pod.
            use_auto_pod = True
            switch_reason = "no PMPML feeder -> auto_pod"

        if use_auto_pod and cluster_fare:
            total_fare = float(cluster_fare["estimated_fare_inr"])
            split_per_person = round(total_fare / 3.0, 2)
            leg3_cost = split_per_person
            leg3_distance = float(cluster_fare["distance_km"])
            leg3_duration = int(cluster_fare["distance_km"] / 16 * 60)  # ~16 km/h city
            leg3_mode = "auto_pod"
            leg3_from = dest_metro
            leg3_to = destination
        elif feeder:
            leg3_cost = float(feeder["base_fare_inr"])
            leg3_distance = 16.0  # indicative
            leg3_duration = int(feeder["duration_mins"])
            leg3_mode = "pmpml_feeder"
            leg3_from = dest_metro
            leg3_to = destination
        else:
            leg3_cost = 40.0
            leg3_distance = 10.0
            leg3_duration = 30
            leg3_mode = "auto_pod"
            leg3_from = dest_metro
            leg3_to = destination

        leg3_departure = leg2_arrival
        leg3_arrival = self._add_minutes(leg3_departure, leg3_duration)

        legs = [
            ItineraryLeg(
                leg_id="leg_1",
                mode="walk",
                from_stop=origin,
                to_stop=origin_metro,
                departure_time=leg1_departure,
                arrival_time=leg1_arrival,
                duration_mins=WALK_TO_METRO_MINS,
                distance_km=1.2,
                cost_inr=WALK_COST,
                confidence_score=CONFIDENCE_HIGH,
            ),
            ItineraryLeg(
                leg_id="leg_2",
                mode="metro",
                from_stop=origin_metro,
                to_stop=dest_metro,
                departure_time=leg2_departure,
                arrival_time=leg2_arrival,
                duration_mins=METRO_MINS,
                distance_km=METRO_DISTANCE_KM,
                cost_inr=METRO_COST,
                confidence_score=CONFIDENCE_HIGH,
            ),
            ItineraryLeg(
                leg_id="leg_3",
                mode=leg3_mode,
                from_stop=leg3_from,
                to_stop=leg3_to,
                departure_time=leg3_departure,
                arrival_time=leg3_arrival,
                duration_mins=leg3_duration,
                distance_km=leg3_distance,
                cost_inr=leg3_cost,
                confidence_score=CONFIDENCE_MED,
            ),
        ]

        leg3_decision = {
            "mode": leg3_mode,
            "use_auto_pod": use_auto_pod,
            "switch_reason": switch_reason,
            "crowd": crowd,
            "feeder": feeder,
            "cluster_fare": cluster_fare,
        }
        return legs, leg3_decision

    # ------------------------------------------------------------------ #
    # Public plan entry point
    # ------------------------------------------------------------------ #
    def plan(self, request: CommutePlanRequest) -> CommutePlanResponse:
        departure_time = request.departure_time
        hour = int(departure_time.split(":")[0])
        minute = int(departure_time.split(":")[1])
        minute_bucket = (minute // 15) * 15

        choke = self._find_choke(request.corridor_id)

        # --- Departure optimization sweep --------------------------------
        sweep = self.predictor.optimize_departure(
            departure_time,
            request.corridor_id,
            DIRECT_ROAD_BASE_MINS,
            day_of_week=PLAN_DAY_OF_WEEK,
            is_weekend=PLAN_IS_WEEKEND,
        )
        best_departure = sweep["best_departure"]
        best_dep_hour = int(best_departure.split(":")[0])
        best_dep_minute = int(best_departure.split(":")[1])
        best_bucket = (best_dep_minute // 15) * 15

        # --- Hybrid delay at chosen departure ----------------------------
        hd = self.predictor.hybrid_delay(
            request.corridor_id,
            best_dep_hour,
            best_bucket,
            PLAN_DAY_OF_WEEK,
            PLAN_IS_WEEKEND,
        )

        # --- Direct road comparison --------------------------------------
        direct_delay = hd["total_predicted_delay_mins"]
        direct_total = DIRECT_ROAD_BASE_MINS + direct_delay

        # --- Multimodal plan ---------------------------------------------
        legs, leg3_decision = self._build_multimodal_legs(
            request, best_departure, choke
        )
        multimodal_total = sum(l.duration_mins for l in legs)
        multimodal_cost = sum(l.cost_inr for l in legs)

        # --- Savings -----------------------------------------------------
        time_saved = max(0, direct_total - multimodal_total)
        money_saved = max(0, DIRECT_ROAD_COST_INR - multimodal_cost)

        # --- Choke-point analysis block ----------------------------------
        choke_point_analysis = {
            "corridor_id": request.corridor_id,
            "choke_point": choke["name"] if choke else "Unknown",
            "baseline_peak_delay_mins": choke["baseline_peak_delay_mins"] if choke else 0,
            "baseline_offpeak_delay_mins": choke["baseline_offpeak_delay_mins"] if choke else 0,
            "peak_windows": choke["peak_windows"] if choke else [],
            "recommended_departure_shift_mins": choke["recommended_departure_shift_mins"] if choke else 0,
            "predicted_delay_mins": hd["total_predicted_delay_mins"],
            "ml_baseline_delay_mins": hd["ml_baseline_delay_mins"],
            "weighted_diversion_delay_mins": hd["weighted_diversion_delay_mins"],
            "active_diversions": hd["active_diversions"],
        }

        # --- Direct road comparison block --------------------------------
        direct_road_comparison = {
            "mode": "direct_road",
            "base_travel_mins": DIRECT_ROAD_BASE_MINS,
            "predicted_delay_mins": round(direct_delay, 2),
            "total_time_mins": round(direct_total, 2),
            "cost_inr": DIRECT_ROAD_COST_INR,
            "departure_time": departure_time,
        }

        # --- Persist active trip -----------------------------------------
        trip_id = f"trip_{uuid.uuid4().hex[:8]}"
        trip_payload = {
            "origin": request.origin,
            "destination": request.destination,
            "departure_time": best_departure,
            "requested_departure": departure_time,
            "corridor_id": request.corridor_id,
            "status": "planned",
            "total_time_mins": multimodal_total,
            "total_cost_inr": round(multimodal_cost, 2),
            "leg3_mode": leg3_decision["mode"],
            "leg3_switch_reason": leg3_decision["switch_reason"],
            "created_at": datetime.now(timezone.utc).isoformat(),
        }
        self.repo.create_active_trip(trip_id, trip_payload)

        generated_at = datetime.now(timezone.utc).isoformat()

        return CommutePlanResponse(
            plan_id=f"plan_{uuid.uuid4().hex[:8]}",
            origin=request.origin,
            destination=request.destination,
            departure_time=best_departure,
            corridor_id=request.corridor_id,
            choke_point_analysis=choke_point_analysis,
            direct_road_comparison=direct_road_comparison,
            legs=legs,
            total_time_mins=multimodal_total,
            total_cost_inr=round(multimodal_cost, 2),
            time_saved_mins=int(time_saved),
            money_saved_inr=round(money_saved, 2),
            generated_at=generated_at,
        )
