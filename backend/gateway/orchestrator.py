"""PuneSync API Gateway — Event Orchestrator (Decision Engine 3).

Handles dynamic mid-trip rerouting:

* ``reroute_trip()`` — when triggered manually (pmpml_packed, pmpml_delayed,
  road_barricade) or automatically when a new diversion hits an active trip's
  corridor, swaps Leg 3 to a pre-matched Auto-Pod and returns an actionable
  alert banner + updated itinerary leg.
* ``on_new_diversion()`` — checks ``active_trips`` matching the diversion's
  ``affected_corridor_id``, marks them as dynamically rerouted, and returns
  the list of affected ``trip_id``s.
"""

import os
import sys
import uuid
from datetime import datetime, timezone
from typing import Any, Dict, List, Optional

BACKEND_DIR = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
if BACKEND_DIR not in sys.path:
    sys.path.insert(0, BACKEND_DIR)

from shared.repository import PuneSyncRepository  # noqa: E402
from shared.schemas import (  # noqa: E402
    DynamicRerouteRequest,
    DynamicRerouteResponse,
    DiversionRecord,
)
from services.app_state import shared_repo  # noqa: E402
from services.pod_matching.cluster_engine import ClusterEngine  # noqa: E402


class Orchestrator:
    def __init__(self, repo=None) -> None:
        self.repo = repo or shared_repo
        self.cluster_engine = ClusterEngine(repo=self.repo)

    # ------------------------------------------------------------------ #
    # Dynamic mid-trip rerouting
    # ------------------------------------------------------------------ #
    def reroute_trip(self, req: DynamicRerouteRequest) -> DynamicRerouteResponse:
        """Swap an active trip's last-mile leg to a pre-matched Auto-Pod when
        a disruption is detected."""
        trip = self.repo.get_active_trip(req.trip_id)
        if trip is None:
            # No active trip — return a maintained response.
            return DynamicRerouteResponse(
                reroute_id=f"rr_{req.trip_id[:8]}",
                trip_id=req.trip_id,
                hazard_detected=False,
                diversion=None,
                new_eta_mins=0,
                added_time_mins=0,
                status="maintained",
            )

        hazard_detected = True
        added_time = 10  # typical diversion penalty in minutes
        new_eta = int(trip.get("eta_mins", 30)) + added_time

        # Try to swap Leg 3 to a pre-matched Auto-Pod via cluster_engine.
        # Build a synthetic PodMatchRequest from the trip context.
        from shared.schemas import PodMatchRequest  # noqa: E402

        pod_request = PodMatchRequest(
            metro_station=trip.get("origin", "Shivajinagar"),
            exit_gate="Gate 1",
            destination_cluster=trip.get("destination", "Hinjawadi Phase 1"),
            time_window_mins=10,
            max_commuters=3,
        )

        pod_match = self.cluster_engine.match_or_create_pod(pod_request)
        auto_pod = pod_match.pods[0] if pod_match.pods else None

        # Update the stored trip as dynamically rerouted.
        patch: Dict[str, Any] = {
            "status": "rerouted",
            "rerouted_at": datetime.now(timezone.utc).isoformat(),
            "reroute_reason": req.report_source,
            "new_eta_mins": new_eta,
            "added_time_mins": added_time,
            "leg3_switched_to_auto_pod": auto_pod is not None,
            "auto_pod_id": auto_pod.pod_id if auto_pod else None,
            "auto_pod_status": auto_pod.status if auto_pod else None,
        }
        self.repo.update_active_trip(req.trip_id, patch)

        diversion_info = {
            "reason": req.report_source,
            "next_waypoint": req.next_waypoint,
            "auto_pod_assigned": auto_pod.pod_id if auto_pod else None,
            "split_fare_inr": auto_pod.fare_per_person_inr if auto_pod else None,
        } if auto_pod else None

        return DynamicRerouteResponse(
            reroute_id=f"rr_{uuid.uuid4().hex[:8]}",
            trip_id=req.trip_id,
            hazard_detected=hazard_detected,
            diversion=diversion_info,
            new_eta_mins=new_eta,
            added_time_mins=added_time,
            status="rerouted",
        )

    def on_new_diversion(self, diversion: DiversionRecord) -> List[str]:
        """When a new diversion is reported, find active trips on the affected
        corridor, mark them as dynamically rerouted, and return their trip IDs."""
        affected: List[str] = []
        corridor_id = diversion.affected_corridor_id

        for trip in self.repo.list_active_trips():
            if trip.get("status") in ("completed", "cancelled"):
                continue
            # Match if the trip's corridor or destination aligns with the diversion.
            trip_corridor = trip.get("corridor_id", "")
            trip_dest = trip.get("destination", "")
            if corridor_id == trip_corridor or _dest_matches_corridor(trip_dest, corridor_id):
                patch = {
                    "status": "rerouted",
                    "rerouted_at": datetime.now(timezone.utc).isoformat(),
                    "reroute_reason": "road_barricade",
                    "diversion_id": diversion.diversion_id,
                    "diversion_road": diversion.road_name,
                    "diversion_delay_mins": diversion.delay_mins,
                    "auto_pod_suggested": True,
                }
                self.repo.update_active_trip(trip["trip_id"], patch)
                affected.append(trip["trip_id"])

        return affected


def _dest_matches_corridor(destination: str, corridor_id: str) -> bool:
    """Heuristic: does a destination cluster belong to a corridor?"""
    mapping = {
        "corridor_baner_hinjawadi": ["hinjawadi", "balewadi"],
        "corridor_ganeshkhind_road": ["university", "deccan"],
        "corridor_kharadi_bypass": ["kharadi", "eon", "magarpatta"],
        "corridor_pune_mumbai_bypass": ["wakad", "bhumkar", "hinjawadi"],
        "corridor_sinhagad_road": ["sinhagad", "kothrud"],
    }
    keywords = mapping.get(corridor_id, [])
    return any(k in destination.lower() for k in keywords)


# Module-level singleton used by the gateway and diversion router.
orchestrator = Orchestrator(repo=shared_repo)
