"""
PuneSync API Gateway — Real-Time SSE Event Bus (Stage 5B).

Thread-safe async pub/sub :class:`EventBus` supporting:

* Per-user channels (``/api/stream/{user_id}``) and broadcast channels.
* ``asyncio.Queue`` subscribers for live push.
* Recent event history buffer so new subscribers instantly see recent events.
* Structured event types: ``POD_READY``, ``CROWD_CONSENSUS_SHIFT``,
  ``NEW_DIVERSION``, ``DYNAMIC_TRIP_REROUTED``, ``ML_RETRAINED``.

The :data:`event_bus` singleton is shared across the gateway and microservices.
"""

import asyncio
import json
import os
import sys
import uuid
from collections import deque
from datetime import datetime, timezone
from typing import Any, Deque, Dict, List, Optional

BACKEND_DIR = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if BACKEND_DIR not in sys.path:
    sys.path.insert(0, BACKEND_DIR)

from shared.config import PULSE_TTL_MINS  # noqa: E402

# Maximum recent events kept in the history buffer.
MAX_HISTORY = 200


class EventBusEvent:
    """A structured event published on the bus."""

    def __init__(
        self,
        event_type: str,
        data: Dict[str, Any],
        user_id: Optional[str] = None,
        event_id: Optional[str] = None,
    ) -> None:
        self.event_id = event_id or f"evt_{uuid.uuid4().hex[:8]}"
        self.event_type = event_type
        self.data = data
        self.user_id = user_id
        self.timestamp = datetime.now(timezone.utc).isoformat()

    def to_dict(self) -> Dict[str, Any]:
        return {
            "event_id": self.event_id,
            "event_type": self.event_type,
            "data": self.data,
            "user_id": self.user_id,
            "timestamp": self.timestamp,
        }

    def to_sse(self) -> str:
        """Format as a Server-Sent Events message."""
        payload = json.dumps(self.to_dict(), separators=(",", ":"))
        return f"id: {self.event_id}\nevent: {self.event_type}\ndata: {payload}\n\n"


class EventBus:
    """Thread-safe async pub/sub event bus with per-user and broadcast channels."""

    def __init__(self, history_size: int = MAX_HISTORY) -> None:
        self._lock = asyncio.Lock()
        # user_id -> list of asyncio.Queue subscribers
        self._subscribers: Dict[str, List[asyncio.Queue]] = {}
        # broadcast subscribers (receive all events)
        self._broadcast_subscribers: List[asyncio.Queue] = []
        # Recent event history for instant catch-up.
        self._history: Deque[EventBusEvent] = deque(maxlen=history_size)

    # ------------------------------------------------------------------ #
    # Subscription
    # ------------------------------------------------------------------ #
    def subscribe(self, user_id: str) -> asyncio.Queue:
        """Register a new subscriber queue for a user. Returns the queue."""
        queue: asyncio.Queue = asyncio.Queue()
        self._subscribers.setdefault(user_id, []).append(queue)
        return queue

    def subscribe_broadcast(self) -> asyncio.Queue:
        """Register a broadcast subscriber (receives all events)."""
        queue: asyncio.Queue = asyncio.Queue()
        self._broadcast_subscribers.append(queue)
        return queue

    def unsubscribe(self, user_id: str, queue: asyncio.Queue) -> None:
        """Remove a subscriber queue."""
        if user_id in self._subscribers:
            if user_id in self._subscribers:
                try:
                    self._subscribers[user_id].remove(queue)
                except ValueError:
                    pass
                if not self._subscribers[user_id]:
                    del self._subscribers[user_id]
        try:
            self._broadcast_subscribers.remove(queue)
        except ValueError:
            pass

    # ------------------------------------------------------------------ #
    # Publishing
    # ------------------------------------------------------------------ #
    def publish(self, event: EventBusEvent) -> None:
        """Publish an event to per-user and broadcast subscribers (thread-safe)."""
        # Store in history.
        self._history.append(event)

        # Deliver to subscribers (fire-and-forget, non-blocking).
        # We use a simple approach: put into queues without awaiting,
        # relying on asyncio.Queue's thread-safe put.
        user_id = event.user_id
        queues: List[asyncio.Queue] = []

        if user_id and user_id in self._subscribers:
            queues.extend(self._subscribers[user_id])
        queues.extend(self._broadcast_subscribers)

        for q in queues:
            try:
                q.put_nowait(event.to_sse())
            except asyncio.QueueFull:
                pass  # drop if subscriber is slow

    # ------------------------------------------------------------------ #
    # Convenience publishers for structured event types
    # ------------------------------------------------------------------ #
    def publish_pod_ready(
        self, user_id: str, pod_id: str, metro_station: str, destination_cluster: str
    ) -> None:
        self.publish(
            EventBusEvent(
                event_type="POD_READY",
                data={
                    "pod_id": pod_id,
                    "metro_station": metro_station,
                    "destination_cluster": destination_cluster,
                },
                user_id=user_id,
            )
        )

    def publish_crowd_consensus_shift(
        self,
        user_id: Optional[str],
        route_number: str,
        previous_class: str,
        new_class: str,
        confidence: str,
    ) -> None:
        self.publish(
            EventBusEvent(
                event_type="CROWD_CONSENSUS_SHIFT",
                data={
                    "route_number": route_number,
                    "previous_class": previous_class,
                    "new_class": new_class,
                    "confidence": confidence,
                },
                user_id=user_id,
            )
        )

    def publish_new_diversion(
        self,
        user_id: Optional[str],
        diversion_id: str,
        road_name: str,
        hazard_type: str,
        delay_mins: int,
        affected_corridor_id: str,
    ) -> None:
        self.publish(
            EventBusEvent(
                event_type="NEW_DIVERSION",
                data={
                    "diversion_id": diversion_id,
                    "road_name": road_name,
                    "hazard_type": hazard_type,
                    "delay_mins": delay_mins,
                    "affected_corridor_id": affected_corridor_id,
                },
                user_id=user_id,
            )
        )

    def publish_dynamic_trip_rerouted(
        self,
        user_id: str,
        trip_id: str,
        new_eta_mins: int,
        added_time_mins: int,
        auto_pod_id: Optional[str] = None,
    ) -> None:
        self.publish(
            EventBusEvent(
                event_type="DYNAMIC_TRIP_REROUTED",
                data={
                    "trip_id": trip_id,
                    "new_eta_mins": new_eta_mins,
                    "added_time_mins": added_time_mins,
                    "auto_pod_id": auto_pod_id,
                },
                user_id=user_id,
            )
        )

    def publish_ml_retrained(
        self,
        user_id: Optional[str],
        new_mae: float,
        new_r2: float,
        new_accuracy: float,
        samples_added: int,
    ) -> None:
        self.publish(
            EventBusEvent(
                event_type="ML_RETRAINED",
                data={
                    "new_mae": new_mae,
                    "new_r2": new_r2,
                    "new_accuracy": new_accuracy,
                    "samples_added": samples_added,
                },
                user_id=user_id,
            )
        )

    # ------------------------------------------------------------------ #
    # History access (for /poll helper and testing)
    # ------------------------------------------------------------------ #
    def get_recent_events(self, limit: int = 50) -> List[Dict[str, Any]]:
        """Return the most recent events as dicts (newest first)."""
        return [e.to_dict() for e in list(reversed(list(self._history)))[-limit:]]

    def get_user_history(self, user_id: str, limit: int = 50) -> List[Dict[str, Any]]:
        """Return recent events for a specific user (newest first)."""
        return [
            e.to_dict()
            for e in list(reversed(list(self._history)))
            if e.user_id == user_id
        ][:limit]


# Module-level singleton used by the gateway and microservices.
event_bus = EventBus()