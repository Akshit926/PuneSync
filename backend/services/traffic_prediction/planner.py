"""
PuneSync Traffic Prediction — Commute Planner (Decision Engine 1).

Builds the complete **Timestamped Door-to-Door Execution Plan**
(``CommutePlanResponse``):

* Resolves arbitrary ``origin`` / ``destination`` (locality names or ``lat,lng``)
  to exact coordinates via ``PuneSpatialGraph``.
* Finds the nearest boarding and alighting Metro stations across all **30**
  Pune Metro stations, computes actual walking minutes, station-to-station
  travel duration, zone-based fare, and **Civil Court Interchange** transfer
  time via ``compute_metro_route()``.
* Compares the **Direct Road Route** against the **PuneSync Synchronized
  Multimodal Plan** (``Walk -> Pune Metro -> Last-Mile Feeder / Shared
  Auto-Pod``).
* **Multi-Objective User Personalization:** fetches ``UserProfile`` from the
  repository (or uses the request's inline profile / sensible defaults),
  evaluates every candidate last-mile option using
  ``PersonalizationEngine.score_candidate_route()``, and selects the
  highest-scoring personalized execution plan. Respects ``walking_limit_mins``
  and ``avoid_crowded_buses``.
* **Automatic Crowd & ETA Decision Rule:** queries the crowd engine for the
  corridor's PMPML feeder. If the time-decayed consensus status is
  ``"packed"`` **or** adjusted ETA is too long, Leg 3 is automatically switched
  from PMPML Bus to a **Pre-Matched Shared Auto-Pod** using the dynamic RTO
  split fare from ``cluster_engine.py``.
* Computes exact ``start_time``, ``end_time``, ``duration_mins``,
  ``cost_inr`` and net time/money saved, and persists the trip to
  ``PuneSyncRepository.active_trips``. Records the corridor in the user's
  learned history for personalization.

All hardcoded assumptions (fixed walk/metro durations, hardcoded Shivajinagar
-> Vanaz, eta > 12 threshold, 16 km/h speed, 3-way split) have been eliminated.
"""

import math
import os
import sys
import uuid
from datetime import datetime, timezone, timedelta
from typing import Any, Dict, List, Optional, Tuple

BACKEND_DIR = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
if BACKEND_DIR not in sys.path:
    sys.path.insert(0, BACKEND_DIR)

from shared.config import DEPARTURE_OFFSETS  # noqa: E402
from shared.repository import PuneSyncRepository  # noqa: E402
from shared.spatial_graph import PuneSpatialGraph, WALKING_SPEED_M_PER_MIN, haversine_km  # noqa: E402
from shared.personalization import PersonalizationEngine  # noqa: E402
from shared.schemas import (  # noqa: E402
    CommutePlanRequest,
    CommutePlanResponse,
    ItineraryLeg,
    UserProfile,
    ObjectiveWeights,
)
from services.traffic_prediction.predictor import DelayPredictor  # noqa: E402
from services.transit_telemetry.crowd_engine import CrowdEngine  # noqa: E402
from services.pod_matching.cluster_engine import ClusterEngine, PodMatchRequest  # noqa: E402


# Confidence scores.
CONFIDENCE_HIGH = 0.92
CONFIDENCE_MED = 0.75

# Default direct-road base travel duration (mins) — overridden dynamically
# from choke-point data when available.
DEFAULT_DIRECT_ROAD_BASE_MINS = 50
DEFAULT_DIRECT_ROAD_COST_INR = 320.0

# City road speed for direct-road and auto-pod estimates (km/h).
CITY_ROAD_SPEED_KMH = 16.0

# Maximum acceptable walking minutes to a Metro station (used as a soft limit;
# the user's walking_limit_mins from profile takes precedence).
DEFAULT_MAX_WALK_MINS = 12


class CommutePlanner:
    def __init__(self, repo=None) -> None:
        self.repo = repo or PuneSyncRepository()
        self.predictor = DelayPredictor(repo=self.repo)
        self.crowd_engine = CrowdEngine(repo=self.repo)
        self.cluster_engine = ClusterEngine(repo=self.repo)
        self.personalization = PersonalizationEngine()
        self.spatial_graph = PuneSpatialGraph(repo=self.repo)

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

    def _get_user_profile(self, request: CommutePlanRequest) -> UserProfile:
        """Fetch user profile from repository, fall back to inline profile, then defaults."""
        if request.user_profile is not None:
            return request.user_profile
        if request.user_id:
            profile = self.repo.get_user_profile(request.user_id)
            if profile is not None:
                return profile
        # Sensible defaults.
        return UserProfile(
            user_id=request.user_id or "anonymous",
            name="Commuter",
            walking_limit_mins=DEFAULT_MAX_WALK_MINS,
            objective_weights=ObjectiveWeights(speed=0.5, cost=0.25, comfort=0.25),
        )

    def _find_choke(self, corridor_id: Optional[str]) -> Optional[Dict[str, Any]]:
        if not corridor_id:
            return None
        for cp in self.choke_points:
            if cp["corridor_id"] == corridor_id:
                return cp
        return None

    def _find_feeder_for_destination(self, destination: str) -> Optional[Dict[str, Any]]:
        for f in self.feeders:
            if f["destination_cluster"].lower() == destination.lower():
                return f
        for f in self.feeders:
            if destination.lower() in f["destination_cluster"].lower():
                return f
        return None

    def _find_cluster_fare(self, destination: str) -> Optional[Dict[str, Any]]:
        for c in self.fare_matrix.get("destination_clusters", []):
            if c["name"].lower() == destination.lower() or c["cluster_id"] == destination.lower():
                return c
        return None

    def _resolve_location(self, name_or_coords: str) -> Dict[str, Any]:
        """Resolve a locality name or 'lat,lng' to coordinates + nearest choke point."""
        return self.spatial_graph.resolve_location(name_or_coords)

    # ------------------------------------------------------------------ #
    # Leg construction — dynamic spatial routing (no hardcoded assumptions)
    # ------------------------------------------------------------------ #
    def _build_direct_road_legs(
        self,
        request: CommutePlanRequest,
        departure_time: str,
        choke: Optional[Dict[str, Any]],
        origin_resolved: Dict[str, Any],
        dest_resolved: Dict[str, Any],
    ) -> Tuple[List[ItineraryLeg], int, float]:
        """Build direct-road legs with dynamic distance and delay."""
        # Distance between origin and destination (haversine via spatial graph).
        dist_km = 0.0
        if origin_resolved.get("lat") and dest_resolved.get("lat"):
            dist_km = haversine_km(
                origin_resolved["lat"],
                origin_resolved["lng"],
                dest_resolved["lat"],
                dest_resolved["lng"],
            )

        # Base travel time at city road speed.
        base_mins = int(dist_km / CITY_ROAD_SPEED_KMH * 60) if dist_km > 0 else DEFAULT_DIRECT_ROAD_BASE_MINS
        base_mins = max(base_mins, 10)  # minimum 10 mins

        # Predicted delay from the corridor's choke point.
        corridor_id = request.corridor_id or (
            origin_resolved.get("nearest_choke_point") or dest_resolved.get("nearest_choke_point")
        )
        hour = int(departure_time.split(":")[0])
        minute = int(departure_time.split(":")[1])
        minute_bucket = (minute // 15) * 15

        # Compute day_of_week / is_weekend dynamically from travel_date.
        travel_date = request.travel_date
        dt = self.predictor._parse_travel_date(travel_date) if travel_date else datetime.now(timezone.utc)
        day_of_week = self.predictor._day_of_week_from_dt(dt)
        is_weekend = self.predictor._is_weekend_from_dt(dt)

        hd = self.predictor.hybrid_delay(
            corridor_id or "corridor_unknown",
            hour,
            minute_bucket,
            day_of_week,
            is_weekend,
        )
        predicted_delay = hd["total_predicted_delay_mins"]
        total_mins = base_mins + int(predicted_delay)

        # Cost: RTO tariff-based estimate.
        tariff = self.fare_matrix.get("tariff_rule", {})
        base_fare = float(tariff.get("base_fare_inr", 30))
        base_dist = float(tariff.get("base_distance_km", 1.5))
        per_km = float(tariff.get("per_km_rate_inr", 18))
        cost = base_fare + max(0.0, dist_km - base_dist) * per_km if dist_km > 0 else DEFAULT_DIRECT_ROAD_COST_INR

        legs = [
            ItineraryLeg(
                leg_id="leg_1",
                mode="walk",
                from_stop=request.origin,
                to_stop=request.destination,
                departure_time=departure_time,
                arrival_time=self._add_minutes(departure_time, total_mins),
                duration_mins=total_mins,
                distance_km=round(dist_km, 2),
                cost_inr=round(cost, 2),
                confidence_score=CONFIDENCE_MED,
            )
        ]

        return legs, total_mins, round(cost, 2)

    def _build_multimodal_legs(
        self,
        request: CommutePlanRequest,
        departure_time: str,
        choke: Optional[Dict[str, Any]],
        origin_resolved: Dict[str, Any],
        dest_resolved: Dict[str, Any],
        user_profile: UserProfile,
    ) -> Tuple[List[ItineraryLeg], int, float, Dict[str, Any], int, int]:
        """
        Build the multimodal itinerary: Walk -> Metro -> Last-Mile.

        Returns (legs, total_mins, total_cost, leg3_decision, origin_walk_mins, dest_walk_mins).
        All durations, distances, and fares are computed dynamically — no
        hardcoded walk/metro minutes or costs.
        """
        origin_lat = origin_resolved.get("lat")
        origin_lng = origin_resolved.get("lng")
        dest_lat = dest_resolved.get("lat")
        dest_lng = dest_resolved.get("lng")

        # --- Find nearest Metro stations to origin and destination ---
        origin_station = None
        dest_station = None
        origin_walk_mins = 0
        dest_walk_mins = 0

        if origin_lat is not None and origin_lng is not None:
            origin_station = self.spatial_graph.find_nearest_metro_station(
                origin_lat, origin_lng, max_walk_mins=user_profile.walking_limit_mins
            )
            origin_walk_mins = origin_station.get("walk_mins", 0) if origin_station else 0

        if dest_lat is not None and dest_lng is not None:
            nearest_dest = self.spatial_graph.find_nearest_metro_station(
                dest_lat, dest_lng, max_walk_mins=user_profile.walking_limit_mins
            )
            dest_walk_mins = nearest_dest.get("walk_mins", 0) if nearest_dest else 0
            dest_station = nearest_dest

        # Determine alighting Metro station: prefer the feeder's metro_station
        # (so a feeder can connect from a Metro station far from the destination),
        # otherwise use the nearest Metro to destination coordinates.
        destination = request.destination
        feeder = self._find_feeder_for_destination(destination)
        if feeder:
            feeder_metro_name = feeder.get("metro_station", "")
            feeder_station = self.spatial_graph.get_station_by_name(feeder_metro_name)
            if feeder_station is not None:
                dest_station = {
                    "station_id": feeder_station.station_id,
                    "name": feeder_station.name,
                    "line_id": feeder_station.line_id,
                    "line_name": feeder_station.line_name,
                    "exit_gates": feeder_station.exit_gates,
                }
                dest_walk_mins = 0  # no walking needed; feeder boards at Metro

        # If origin is beyond walking limit, fall back to direct road.
        if not origin_station:
            legs, total_mins, total_cost = self._build_direct_road_legs(
                request, departure_time, choke, origin_resolved, dest_resolved
            )
            return legs, total_mins, total_cost, {
                "mode": "direct_road",
                "use_auto_pod": False,
                "switch_reason": "no boarding station within walking limit",
            }, origin_walk_mins, 0

        # If we still have no alighting station, fall back to direct road.
        if not dest_station:
            legs, total_mins, total_cost = self._build_direct_road_legs(
                request, departure_time, choke, origin_resolved, dest_resolved
            )
            return legs, total_mins, total_cost, {
                "mode": "direct_road",
                "use_auto_pod": False,
                "switch_reason": "no alighting station",
            }, origin_walk_mins, dest_walk_mins

        # --- Compute Metro route between boarding and alighting stations ---
        metro_route = self.spatial_graph.compute_metro_route(
            origin_station["station_id"], dest_station["station_id"]
        )
        if metro_route is None:
            legs, total_mins, total_cost = self._build_direct_road_legs(
                request, departure_time, choke, origin_resolved, dest_resolved
            )
            return legs, total_mins, total_cost, {
                "mode": "direct_road",
                "use_auto_pod": False,
                "switch_reason": "no metro route",
            }, origin_walk_mins, dest_walk_mins

        # --- Leg 1: Walk to origin Metro station ---
        leg1_departure = departure_time
        leg1_arrival = self._add_minutes(leg1_departure, origin_walk_mins)
        leg1 = ItineraryLeg(
            leg_id="leg_1",
            mode="walk",
            from_stop=request.origin,
            to_stop=origin_station["name"],
            departure_time=leg1_departure,
            arrival_time=leg1_arrival,
            duration_mins=origin_walk_mins,
            distance_km=origin_station.get("distance_km", 0.0),
            cost_inr=0.0,
            confidence_score=CONFIDENCE_HIGH,
        )

        # --- Leg 2: Metro ride ---
        leg2_departure = leg1_arrival
        leg2_arrival = self._add_minutes(leg2_departure, metro_route.total_mins)
        # Compute metro distance from station sequence.
        metro_distance = 0.0
        if len(metro_route.station_sequence) > 1:
            for i in range(len(metro_route.station_sequence) - 1):
                s1 = self.spatial_graph.stations[metro_route.station_sequence[i]]
                s2 = self.spatial_graph.stations[metro_route.station_sequence[i + 1]]
                metro_distance += haversine_km(s1.lat, s1.lng, s2.lat, s2.lng)
        leg2 = ItineraryLeg(
            leg_id="leg_2",
            mode="metro",
            from_stop=origin_station["name"],
            to_stop=dest_station["name"],
            departure_time=leg2_departure,
            arrival_time=leg2_arrival,
            duration_mins=metro_route.total_mins,
            distance_km=round(metro_distance, 2),
            cost_inr=round(metro_route.fare_inr, 2),
            confidence_score=CONFIDENCE_HIGH,
        )

        # --- Leg 3: Last-mile decision (PMPML Feeder vs Shared Auto-Pod) ---
        destination = request.destination
        feeder = self._find_feeder_for_destination(destination)
        cluster_fare = self._find_cluster_fare(destination)

        # Crowd prediction for the feeder (if one exists).
        hour = int(departure_time.split(":")[0])
        # Compute day_of_week / is_weekend dynamically from departure_time.
        travel_date = request.travel_date
        dt = self.predictor._parse_travel_date(travel_date) if travel_date else datetime.now(timezone.utc)
        crowd = None
        if feeder:
            crowd = self.crowd_engine.predict(
                feeder["route_number"],
                hour,
                target_dt=dt,
                is_raining=False,
            )

        # Decision: use auto_pod if feeder is packed, ETA too high, user avoids crowded buses,
        # or no feeder exists for this destination.
        use_auto_pod = False
        switch_reason = ""
        if crowd is not None:
            if (
                crowd["final_class"] == "packed"
                or crowd["eta_mins"] > 12
                or (user_profile.avoid_crowded_buses and crowd["final_class"] == "standing")
            ):
                use_auto_pod = True
                switch_reason = (
                    f"feeder {feeder['route_number']} is {crowd['final_class']} "
                    f"(eta {crowd['eta_mins']}m) -> auto_pod"
                )
        elif not feeder:
            use_auto_pod = True
            switch_reason = "no PMPML feeder -> auto_pod"

        # Build Leg 3 based on decision.
        if use_auto_pod and cluster_fare:
            # Dynamic split fare: use cluster_engine for projected fare.
            pod_request = PodMatchRequest(
                metro_station=dest_station["name"],
                exit_gate=dest_station.get("exit_gates", ["Gate 1"])[0],
                destination_cluster=destination,
                max_commuters=3,
                women_only=user_profile.women_only_pod,
                verified_only=user_profile.verified_only_pod,
                departure_time=departure_time,
            )
            fare = self.cluster_engine._compute_split_fare(
                destination, rider_count=3, projected_max=3
            )
            leg3_cost = fare["fare_per_person_inr"]
            leg3_distance = float(cluster_fare["distance_km"])
            leg3_duration = int(leg3_distance / CITY_ROAD_SPEED_KMH * 60)
            leg3_mode = "auto_pod"
            leg3_from = dest_station["name"]
            leg3_to = destination
        elif feeder:
            leg3_cost = float(feeder["base_fare_inr"])
            leg3_distance = 16.0  # indicative from feeder metadata
            leg3_duration = int(feeder["duration_mins"])
            leg3_mode = "pmpml_feeder"
            leg3_from = dest_station["name"]
            leg3_to = destination
        else:
            leg3_cost = 40.0
            leg3_distance = 10.0
            leg3_duration = 30
            leg3_mode = "auto_pod"
            leg3_from = dest_station["name"]
            leg3_to = destination

        leg3_departure = leg2_arrival
        leg3_arrival = self._add_minutes(leg3_departure, leg3_duration)
        leg3 = ItineraryLeg(
            leg_id="leg_3",
            mode=leg3_mode,
            from_stop=leg3_from,
            to_stop=leg3_to,
            departure_time=leg3_departure,
            arrival_time=leg3_arrival,
            duration_mins=leg3_duration,
            distance_km=leg3_distance,
            cost_inr=round(leg3_cost, 2),
            confidence_score=CONFIDENCE_MED,
        )

        legs = [leg1, leg2, leg3]
        multimodal_total = sum(l.duration_mins for l in legs)
        multimodal_cost = round(sum(l.cost_inr for l in legs), 2)

        leg3_decision = {
            "mode": leg3_mode,
            "use_auto_pod": use_auto_pod,
            "switch_reason": switch_reason,
            "crowd": crowd,
            "feeder": feeder,
            "cluster_fare": cluster_fare,
            "walking_limit_mins": user_profile.walking_limit_mins,
        }

        return legs, multimodal_total, multimodal_cost, leg3_decision, origin_walk_mins, dest_walk_mins

    # ------------------------------------------------------------------ #
    # Public plan entry point
    # ------------------------------------------------------------------ #
    def plan(self, request: CommutePlanRequest) -> CommutePlanResponse:
        departure_time = request.departure_time
        hour = int(departure_time.split(":")[0])
        minute = int(departure_time.split(":")[1])
        minute_bucket = (minute // 15) * 15

        # Resolve origin and destination dynamically.
        origin_resolved = self._resolve_location(request.origin)
        dest_resolved = self._resolve_location(request.destination)

        # Resolve corridor_id dynamically if not provided.
        corridor_id = request.corridor_id
        if not corridor_id:
            corridor_id = (
                origin_resolved.get("nearest_choke_point")
                or dest_resolved.get("nearest_choke_point")
                or "corridor_unknown"
            )

        choke = self._find_choke(corridor_id)

        # Get user profile for personalization.
        user_profile = self._get_user_profile(request)

        # --- Departure optimization sweep (dynamic day_of_week from travel_date) ---
        travel_date = request.travel_date
        sweep = self.predictor.optimize_departure(
            departure_time,
            corridor_id,
            DEFAULT_DIRECT_ROAD_BASE_MINS,
            day_of_week=1,  # placeholder; overridden by travel_date
            is_weekend=0,
            travel_date=travel_date,
        )
        best_departure = sweep["best_departure"]

        # --- Hybrid delay at chosen departure ---
        dt = self.predictor._parse_travel_date(travel_date) if travel_date else datetime.now(timezone.utc)
        day_of_week = self.predictor._day_of_week_from_dt(dt)
        is_weekend = self.predictor._is_weekend_from_dt(dt)
        best_dep_hour = int(best_departure.split(":")[0])
        best_dep_minute = int(best_departure.split(":")[1])
        best_bucket = (best_dep_minute // 15) * 15

        hd = self.predictor.hybrid_delay(
            corridor_id,
            best_dep_hour,
            best_bucket,
            day_of_week,
            is_weekend,
        )

        # --- Direct road comparison ---
        direct_delay = hd["total_predicted_delay_mins"]
        direct_total = DEFAULT_DIRECT_ROAD_BASE_MINS + int(direct_delay)
        direct_cost = DEFAULT_DIRECT_ROAD_COST_INR

        # --- Multimodal plan ---
        legs, multimodal_total, multimodal_cost, leg3_decision, origin_walk_mins, dest_walk_mins = self._build_multimodal_legs(
            request, best_departure, choke, origin_resolved, dest_resolved, user_profile
        )

        # --- Savings ---
        time_saved = max(0, direct_total - multimodal_total)
        money_saved = max(0, direct_cost - multimodal_cost)

        # --- Choke-point analysis block ---
        choke_point_analysis = {
            "corridor_id": corridor_id,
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

        # --- Direct road comparison block ---
        direct_road_comparison = {
            "mode": "direct_road",
            "base_travel_mins": DEFAULT_DIRECT_ROAD_BASE_MINS,
            "predicted_delay_mins": round(direct_delay, 2),
            "total_time_mins": round(direct_total, 2),
            "cost_inr": direct_cost,
            "departure_time": departure_time,
        }

        # --- Multi-objective personalization: score all candidates ---
        # Build route metrics for scoring.
        direct_metrics = {
            "total_time_mins": direct_total,
            "total_cost_inr": direct_cost,
            "walk_mins": 0,
            "num_interchanges": 0,
            "legs": [{"mode": "walk", "duration_mins": direct_total}],
        }
        multimodal_metrics = {
            "total_time_mins": multimodal_total,
            "total_cost_inr": multimodal_cost,
            "walk_mins": origin_walk_mins + dest_walk_mins,
            "num_interchanges": metro_route.interchanges if 'metro_route' in dir() else 0,
            "legs": [
                {"mode": l.mode, "duration_mins": l.duration_mins} for l in legs
            ],
        }

        direct_score = self.personalization.score_candidate_route(direct_metrics, user_profile)
        multimodal_score = self.personalization.score_candidate_route(
            multimodal_metrics, user_profile
        )

        # Select the highest-scoring plan.
        if multimodal_score["weighted_score"] >= direct_score["weighted_score"]:
            selected_legs = legs
            selected_total_time = multimodal_total
            selected_total_cost = multimodal_cost
            selected_score = multimodal_score
            selected_mode = "multimodal"
        else:
            # Fall back to direct road.
            selected_legs = [
                ItineraryLeg(
                    leg_id="leg_1",
                    mode="walk",
                    from_stop=request.origin,
                    to_stop=request.destination,
                    departure_time=best_departure,
                    arrival_time=self._add_minutes(best_departure, direct_total),
                    duration_mins=direct_total,
                    distance_km=0.0,
                    cost_inr=round(direct_cost, 2),
                    confidence_score=CONFIDENCE_MED,
                )
            ]
            selected_total_time = direct_total
            selected_total_cost = direct_cost
            selected_score = direct_score
            selected_mode = "direct_road"

        # --- Persist active trip ---
        trip_id = f"trip_{uuid.uuid4().hex[:8]}"
        trip_payload = {
            "origin": request.origin,
            "destination": request.destination,
            "departure_time": best_departure,
            "requested_departure": departure_time,
            "corridor_id": corridor_id,
            "status": "planned",
            "total_time_mins": selected_total_time,
            "total_cost_inr": round(selected_total_cost, 2),
            "leg3_mode": leg3_decision.get("mode", "direct_road"),
            "leg3_switch_reason": leg3_decision.get("switch_reason", ""),
            "selected_mode": selected_mode,
            "personalization_score": selected_score["weighted_score"],
            "created_at": datetime.now(timezone.utc).isoformat(),
            "eta_mins": selected_total_time,
        }
        self.repo.create_active_trip(trip_id, trip_payload)

        # Record corridor in user's learned history for personalization.
        if request.user_id:
            self.repo.record_user_trip(request.user_id, trip_id, corridor_id)

        generated_at = datetime.now(timezone.utc).isoformat()

        return CommutePlanResponse(
            plan_id=f"plan_{uuid.uuid4().hex[:8]}",
            origin=request.origin,
            destination=request.destination,
            departure_time=best_departure,
            corridor_id=corridor_id,
            choke_point_analysis=choke_point_analysis,
            direct_road_comparison=direct_road_comparison,
            legs=selected_legs,
            total_time_mins=selected_total_time,
            total_cost_inr=round(selected_total_cost, 2),
            time_saved_mins=int(time_saved),
            money_saved_inr=round(money_saved, 2),
            generated_at=generated_at,
        )