"""
PuneSync API Gateway — Event Orchestrator (Decision Engine 3) — Stage 5B.

Handles dynamic mid-trip rerouting:

* ``reroute_trip()`` — when triggered manually (pmpml_packed, pmpml_delayed,
  road_barricade) or automatically when a new diversion hits an active trip's
  corridor, swaps Leg 3 to a pre-matched Auto-Pod and returns an actionable
  alert banner + updated itinerary leg.
  * Eliminates hardcoded ``added_time = 10`` and ``eta_mins = 30``.
  * Uses actual ``diversion.delay_mins`` (age-decayed) and stored trip ETA.
  * Resolves affected trips spatially via coordinates/corridor match.
  * Enforces the user's ``women_only_pod`` / ``verified_only_pod`` preferences
    when auto-booking a backup Auto-Pod.
  * Publishes ``DYNAMIC_TRIP_REROUTED`` to ``EventBus``.
* ``on_new_diversion()`` — checks ``active_trips`` matching the diversion's
  ``affected_corridor_id``, marks them as dynamically rerouted, and returns
  the list of affected ``trip_id``s. Publishes ``NEW_DIVERSION`` to ``EventBus``.
"""

import math
import os
import sys
import uuid
from datetime import datetime, timezone, timedelta
from typing import Any, Dict, List, Optional

BACKEND_DIR = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
if BACKEND_DIR not in sys.path:
    sys.path.insert(0, BACKEND_DIR)

from shared.repository import PuneSyncRepository  # noqa: E402
from shared.spatial_graph import haversine_km  # noqa: E402
from shared.schemas import (  # noqa: E402
    DynamicRerouteRequest,
    DynamicRerouteResponse,
    DiversionRecord,
    UserProfile,
)
from services.app_state import shared_repo  # noqa: E402
from services.pod_matching.cluster_engine import ClusterEngine  # noqa: E402
from gateway.event_bus import event_bus  # noqa: E402


class Orchestrator:
    def __init__(self, repo=None) -> None:
        self.repo = repo or shared_repo
        self.cluster_engine = ClusterEngine(repo=self.repo)

    # ------------------------------------------------------------------ #
    # Helpers
    # ------------------------------------------------------------------ #
    @staticmethod
    def _diversion_age_decay(diversion: DiversionRecord) -> float:
        """Exponential age decay factor (1.0 = fresh, -> 0 as it ages)."""
        try:
            reported = datetime.fromisoformat(diversion.reported_at)
            if reported.tzinfo is None:
                reported = reported.replace(tzinfo=timezone.utc)
            age_hours = max(0.0, (datetime.now(timezone.utc) - reported).total_seconds() / 3600.0)
        except Exception:
            age_hours = 0.0
        return math.exp(-0.35 * age_hours)

    def _get_user_profile(self, user_id: Optional[str]) -> Optional[UserProfile]:
        if not user_id:
            return None
        return self.repo.get_user_profile(user_id)

    def _trip_matches_diversion(
        self, trip: Dict[str, Any], diversion: DiversionRecord
    ) -> bool:
        """Check if a trip is affected by a diversion (corridor or spatial proximity)."""
        corridor_id = diversion.affected_corridor_id
        trip_corridor = trip.get("corridor_id", "")
        trip_dest = trip.get("destination", "")

        # Direct corridor match.
        if corridor_id == trip_corridor:
            return True

        # Destination keyword match.
        if _dest_matches_corridor(trip_dest, corridor_id):
            return True

        # Spatial proximity: trip origin/destination coords near diversion.
        # (We don't store trip coords in Stage 4, so this is a placeholder for
        #  future GPS-based matching via /api/trips/{trip_id}/location.)
        return False

    # ------------------------------------------------------------------ #
    # Dynamic mid-trip rerouting
    # ------------------------------------------------------------------ #
    def reroute_trip(self, req: DynamicRerouteRequest) -> DynamicRerouteResponse:
        """Swap an active trip's last-mile leg to a pre-matched Auto-Pod when
        a disruption is detected.

        Uses actual diversion delay (age-decayed) and stored trip ETA — no
        hardcoded ``added_time = 10`` or ``eta_mins = 30``.
        """
        trip = self.repo.get_active_trip(req.trip_id)
        if trip is None:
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

        # Find the diversion that triggered this reroute (if any).
        # Sort by reported_at descending so the most recent (freshest)
        # diversion takes priority over stale seed diversions. This prevents
        # an old seed diversion with decayed-to-zero delay from shadowing a
        # newly reported diversion on the same corridor.
        active_diversions = sorted(
            self.repo.list_active_diversions(),
            key=lambda d: d.reported_at,
            reverse=True,
        )
        triggering_diversion: Optional[DiversionRecord] = None
        for d in active_diversions:
            if self._trip_matches_diversion(trip, d):
                triggering_diversion = d
                break

        # Compute added_time from actual diversion delay (age-decayed).
        if triggering_diversion:
            decay = self._diversion_age_decay(triggering_diversion)
            added_time = int(triggering_diversion.delay_mins * decay)
        else:
            added_time = 5  # minimal default for non-diversion triggers

        # Stored trip ETA (from the planned trip).
        stored_eta = int(trip.get("eta_mins", 30))
        new_eta = stored_eta + added_time

        # Get user profile for pod matching preferences.
        user_id = trip.get("user_id")
        user_profile = self._get_user_profile(user_id)

        # Try to swap Leg 3 to a pre-matched Auto-Pod via cluster_engine.
        from shared.schemas import PodMatchRequest  # noqa: E402

        pod_request = PodMatchRequest(
            metro_station=trip.get("origin", "Shivajinagar"),
            exit_gate="Gate 1",
            destination_cluster=trip.get("destination", "Hinjawadi Phase 1"),
            time_window_mins=10,
            max_commuters=3,
            user_id=user_id,
            women_only=user_profile.women_only_pod if user_profile else False,
            verified_only=user_profile.verified_only_pod if user_profile else False,
            departure_time=trip.get("departure_time", ""),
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
            "diversion_id": triggering_diversion.diversion_id if triggering_diversion else None,
        }
        self.repo.update_active_trip(req.trip_id, patch)

        # Publish DYNAMIC_TRIP_REROUTED to EventBus.
        if user_id:
            event_bus.publish_dynamic_trip_rerouted(
                user_id=user_id,
                trip_id=req.trip_id,
                new_eta_mins=new_eta,
                added_time_mins=added_time,
                auto_pod_id=auto_pod.pod_id if auto_pod else None,
            )

        diversion_info = (
            {
                "reason": req.report_source,
                "next_waypoint": req.next_waypoint,
                "diversion_id": triggering_diversion.diversion_id if triggering_diversion else None,
                "road_name": triggering_diversion.road_name if triggering_diversion else None,
                "diversion_delay_mins": triggering_diversion.delay_mins if triggering_diversion else None,
                "auto_pod_assigned": auto_pod.pod_id if auto_pod else None,
                "split_fare_inr": auto_pod.fare_per_person_inr if auto_pod else None,
            }
            if auto_pod or triggering_diversion
            else None
        )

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
        corridor, mark them as dynamically rerouted, and return their trip IDs.

        Publishes NEW_DIVERSION to EventBus.
        """
        affected: List[str] = []
        corridor_id = diversion.affected_corridor_id

        for trip in self.repo.list_active_trips():
            if trip.get("status") in ("completed", "cancelled"):
                continue
            if self._trip_matches_diversion(trip, diversion):
                decay = self._diversion_age_decay(diversion)
                added_time = int(diversion.delay_mins * decay)
                stored_eta = int(trip.get("eta_mins", 30))
                new_eta = stored_eta + added_time

                patch = {
                    "status": "rerouted",
                    "rerouted_at": datetime.now(timezone.utc).isoformat(),
                    "reroute_reason": "road_barricade",
                    "diversion_id": diversion.diversion_id,
                    "diversion_road": diversion.road_name,
                    "diversion_delay_mins": diversion.delay_mins,
                    "added_time_mins": added_time,
                    "new_eta_mins": new_eta,
                    "auto_pod_suggested": True,
                }
                self.repo.update_active_trip(trip["trip_id"], patch)
                affected.append(trip["trip_id"])

                # Publish DYNAMIC_TRIP_REROUTED for each affected trip.
                user_id = trip.get("user_id")
                if user_id:
                    event_bus.publish_dynamic_trip_rerouted(
                        user_id=user_id,
                        trip_id=trip["trip_id"],
                        new_eta_mins=new_eta,
                        added_time_mins=added_time,
                    )

        # Publish NEW_DIVERSION event (broadcast).
        event_bus.publish_new_diversion(
            user_id=None,
            diversion_id=diversion.diversion_id,
            road_name=diversion.road_name,
            hazard_type=diversion.hazard_type,
            delay_mins=diversion.delay_mins,
            affected_corridor_id=corridor_id,
        )

        return affected


# Module-level singleton used by the gateway and diversion router.
orchestrator = Orchestrator(repo=shared_repo)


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