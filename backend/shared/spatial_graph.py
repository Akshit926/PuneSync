"""
PuneSpatialGraph — dynamic 30-station Pune Metro spatial graph.

Resolves locality names / coordinates to exact positions, finds the nearest
Metro station with Haversine walking-time estimates, and computes optimal
Metro routes (including Civil Court Interchange) via Dijkstra pathfinding.
"""

import heapq
import json
import math
import os
import sys
from dataclasses import dataclass, field
from typing import Any, Dict, List, Optional, Tuple

BACKEND_DIR = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if BACKEND_DIR not in sys.path:
    sys.path.insert(0, BACKEND_DIR)

from shared.repository import PuneSyncRepository  # noqa: E402

# Walking speed: 4.8 km/h = 80 meters/minute
WALKING_SPEED_M_PER_MIN = 80.0
EARTH_RADIUS_KM = 6371.0


def haversine_km(lat1: float, lng1: float, lat2: float, lng2: float) -> float:
    """Great-circle distance between two points in kilometers."""
    lat1_r, lng1_r = math.radians(lat1), math.radians(lng1)
    lat2_r, lng2_r = math.radians(lat2), math.radians(lng2)
    dlat = lat2_r - lat1_r
    dlng = lng2_r - lng1_r
    a = (
        math.sin(dlat / 2) ** 2
        + math.cos(lat1_r) * math.cos(lat2_r) * math.sin(dlng / 2) ** 2
    )
    c = 2 * math.asin(math.sqrt(a))
    return EARTH_RADIUS_KM * c


@dataclass
class MetroStation:
    station_id: str
    name: str
    line_ids: List[str]  # A station can serve multiple lines (interchange)
    line_name: str
    lat: float
    lng: float
    exit_gates: List[str]
    fare_zone: int
    interchange: bool
    interchange_with: Optional[str] = None
    transfer_mins: int = 0

    @property
    def line_id(self) -> str:
        """Primary line ID (first in list)."""
        return self.line_ids[0] if self.line_ids else ""


@dataclass
class RouteResult:
    origin_station: str
    dest_station: str
    line_sequence: List[str]  # line IDs in order of travel
    station_sequence: List[str]  # station IDs in order
    station_names: List[str]
    total_stations: int
    interchanges: int
    travel_mins: int
    transfer_mins: int
    total_mins: int
    fare_inr: float


class PuneSpatialGraph:
    """Builds and queries the 30-station Pune Metro spatial graph."""

    def __init__(self, repo: Optional[PuneSyncRepository] = None) -> None:
        self.repo = repo or PuneSyncRepository()
        metro_data = self.repo.get_metro_data()
        self.lines: Dict[str, Dict[str, Any]] = {}
        self.stations: Dict[str, MetroStation] = {}
        self._adjacency: Dict[str, List[Tuple[str, int, str]]] = {}  # station_id -> [(neighbor_id, travel_mins, line_id)]
        self._line_map: Dict[str, str] = {}  # station_id -> line_id (for non-interchange)
        self._interchange_stations: Dict[str, List[str]] = {}  # station_id -> [line_ids]

        self._build_graph(metro_data)

    # ------------------------------------------------------------------ #
    # Graph construction
    # ------------------------------------------------------------------ #
    def _build_graph(self, metro_data: Dict[str, Any]) -> None:
        for line in metro_data.get("lines", []):
            line_id = line["line_id"]
            line_name = line["line_name"]
            inter_time = line.get("inter_station_travel_time_mins", 2)
            self.lines[line_id] = {
                "line_id": line_id,
                "line_name": line_name,
                "color": line.get("color", ""),
                "base_fare_inr": line.get("base_fare_inr", 10),
                "max_fare_inr": line.get("max_fare_inr", 35),
                "peak_headway_mins": line.get("peak_headway_mins", 6),
                "off_peak_headway_mins": line.get("off_peak_headway_mins", 10),
            }

            stations = line.get("stations", [])
            for i, st in enumerate(stations):
                sid = st["station_id"]
                is_interchange = st.get("interchange", False)
                transfer_mins = st.get("transfer_mins", 0)

                station = MetroStation(
                    station_id=sid,
                    name=st["name"],
                    line_ids=[line_id],
                    line_name=line_name,
                    lat=st["lat"],
                    lng=st["lng"],
                    exit_gates=st.get("exit_gates", ["Gate 1"]),
                    fare_zone=st.get("fare_zone", 1),
                    interchange=is_interchange,
                    interchange_with=st.get("interchange_with"),
                    transfer_mins=transfer_mins,
                )
                # Don't overwrite interchange stations already added from another line;
                # accumulate line_ids instead.
                if sid not in self.stations:
                    self.stations[sid] = station
                else:
                    existing = self.stations[sid]
                    if line_id not in existing.line_ids:
                        existing.line_ids.append(line_id)
                    existing.interchange_with = line_id

                # Track interchange station -> lines
                if is_interchange:
                    self._interchange_stations.setdefault(sid, []).append(line_id)
                else:
                    self._line_map[sid] = line_id

                # Connect to previous station on same line
                if i > 0:
                    prev_sid = stations[i - 1]["station_id"]
                    self._add_edge(prev_sid, sid, inter_time, line_id)
                    self._add_edge(sid, prev_sid, inter_time, line_id)

        # Add interchange edges at Civil Court (and any other interchange)
        for sid, line_ids in self._interchange_stations.items():
            if len(line_ids) > 1:
                station = self.stations[sid]
                transfer = station.transfer_mins or 4
                for i in range(len(line_ids)):
                    for j in range(i + 1, len(line_ids)):
                        # Interchange edge: zero-distance station hop with transfer time
                        self._add_edge(sid, sid, transfer, "INTERCHANGE")

    def _add_edge(self, from_id: str, to_id: str, travel_mins: int, line_id: str) -> None:
        self._adjacency.setdefault(from_id, []).append((to_id, travel_mins, line_id))

    # ------------------------------------------------------------------ #
    # Location resolution
    # ------------------------------------------------------------------ #
    def resolve_location(
        self, name_or_coords: str
    ) -> Dict[str, Any]:
        """
        Resolve a locality name or "lat,lng" coordinate string to exact
        coordinates + nearest choke point corridor.

        Returns:
            {
                "resolved_name": str,
                "lat": float,
                "lng": float,
                "nearest_choke_point": str | None,
                "nearest_choke_point_name": str | None,
                "distance_to_choke_km": float | None,
            }
        """
        name_or_coords = name_or_coords.strip()

        # Try "lat,lng" coordinate parsing
        if "," in name_or_coords:
            parts = name_or_coords.split(",")
            if len(parts) == 2:
                try:
                    lat = float(parts[0].strip())
                    lng = float(parts[1].strip())
                    return self._resolve_by_coords(lat, lng)
                except ValueError:
                    pass

        # Try locality name lookup (case-insensitive)
        localities = self.repo.get_localities_data().get("localities", [])
        for loc in localities:
            if loc["name"].lower() == name_or_coords.lower():
                return self._resolve_by_coords(
                    loc["lat"], loc["lng"], resolved_name=loc["name"]
                )
            # Substring match fallback
            if name_or_coords.lower() in loc["name"].lower():
                return self._resolve_by_coords(
                    loc["lat"], loc["lng"], resolved_name=loc["name"]
                )

        # Fallback: try metro station name lookup (case-insensitive)
        for station in self.stations.values():
            if station.name.lower() == name_or_coords.lower():
                return self._resolve_by_coords(
                    station.lat, station.lng, resolved_name=station.name
                )
            if name_or_coords.lower() in station.name.lower():
                return self._resolve_by_coords(
                    station.lat, station.lng, resolved_name=station.name
                )

        # Unknown location — return as-is with no coords
        return {
            "resolved_name": name_or_coords,
            "lat": None,
            "lng": None,
            "nearest_choke_point": None,
            "nearest_choke_point_name": None,
            "distance_to_choke_km": None,
        }

    def _resolve_by_coords(
        self, lat: float, lng: float, resolved_name: Optional[str] = None
    ) -> Dict[str, Any]:
        # Find nearest choke point
        chokes = self.repo.get_choke_points_data().get("choke_points", [])
        nearest_cp = None
        nearest_cp_name = None
        nearest_dist = float("inf")

        for cp in chokes:
            d = haversine_km(lat, lng, cp["lat"], cp["lng"])
            if d < nearest_dist:
                nearest_dist = d
                nearest_cp = cp["corridor_id"]
                nearest_cp_name = cp["name"]

        return {
            "resolved_name": resolved_name or f"{lat:.4f},{lng:.4f}",
            "lat": lat,
            "lng": lng,
            "nearest_choke_point": nearest_cp,
            "nearest_choke_point_name": nearest_cp_name,
            "distance_to_choke_km": round(nearest_dist, 3),
        }

    # ------------------------------------------------------------------ #
    # Nearest Metro station
    # ------------------------------------------------------------------ #
    def find_nearest_metro_station(
        self, lat: float, lng: float, max_walk_mins: int = 12
    ) -> Dict[str, Any]:
        """
        Find the nearest Metro station to given coordinates using Haversine
        distance. Walking time computed at 4.8 km/h (80 m/min).

        Returns:
            {
                "station_id": str,
                "name": str,
                "line_id": str,
                "line_name": str,
                "distance_km": float,
                "walk_mins": int,
                "within_walking_limit": bool,
                "exit_gates": List[str],
            }
        """
        best: Optional[Dict[str, Any]] = None
        best_dist = float("inf")

        for sid, station in self.stations.items():
            d = haversine_km(lat, lng, station.lat, station.lng)
            if d < best_dist:
                best_dist = d
                walk_mins = int((d * 1000.0) / WALKING_SPEED_M_PER_MIN)
                best = {
                    "station_id": sid,
                    "name": station.name,
                    "line_id": station.line_id,
                    "line_name": station.line_name,
                    "distance_km": round(d, 3),
                    "walk_mins": walk_mins,
                    "within_walking_limit": walk_mins <= max_walk_mins,
                    "exit_gates": station.exit_gates,
                    "interchange": station.interchange,
                }

        return best

    # ------------------------------------------------------------------ #
    # Metro route computation (Dijkstra)
    # ------------------------------------------------------------------ #
    def compute_metro_route(
        self, origin_station: str, dest_station: str
    ) -> Optional[RouteResult]:
        """
        Compute the optimal Metro route between two station IDs using Dijkstra.
        Handles Civil Court Interchange automatically (transfer_mins applied).

        Returns a RouteResult or None if no path exists.
        """
        if origin_station not in self.stations or dest_station not in self.stations:
            return None

        if origin_station == dest_station:
            station = self.stations[origin_station]
            return RouteResult(
                origin_station=origin_station,
                dest_station=dest_station,
                line_sequence=[station.line_id],
                station_sequence=[origin_station],
                station_names=[station.name],
                total_stations=1,
                interchanges=0,
                travel_mins=0,
                transfer_mins=0,
                total_mins=0,
                fare_inr=0.0,
            )

        # Dijkstra
        dist: Dict[str, int] = {origin_station: 0}
        prev: Dict[str, Optional[str]] = {origin_station: None}
        prev_line: Dict[str, Optional[str]] = {origin_station: None}
        visited: set = set()
        heap: List[Tuple[int, str]] = [(0, origin_station)]

        while heap:
            d, u = heapq.heappop(heap)
            if u in visited:
                continue
            visited.add(u)
            if u == dest_station:
                break
            for v, travel_mins, line_id in self._adjacency.get(u, []):
                if v in visited:
                    continue
                # Interchange edge (self-loop with transfer time)
                if line_id == "INTERCHANGE":
                    new_d = d + travel_mins
                else:
                    new_d = d + travel_mins
                if v not in dist or new_d < dist[v]:
                    dist[v] = new_d
                    prev[v] = u
                    prev_line[v] = line_id
                    heapq.heappush(heap, (new_d, v))

        if dest_station not in dist:
            return None

        # Reconstruct path
        path: List[str] = []
        lines_used: List[str] = []
        node: Optional[str] = dest_station
        while node is not None:
            path.append(node)
            if prev_line.get(node) is not None:
                lines_used.insert(0, prev_line[node])
            node = prev[node]
        path.reverse()

        # Build station names and count interchanges based on line transitions
        station_names = [self.stations[s].name for s in path]
        interchanges = 0
        prev_line: Optional[str] = None
        for ln in lines_used:
            if ln == "INTERCHANGE":
                continue
            if prev_line is not None and prev_line != ln:
                interchanges += 1
            prev_line = ln

        # Deduplicate consecutive interchange self-loop entries in line_sequence
        unique_lines: List[str] = []
        for ln in lines_used:
            if ln == "INTERCHANGE":
                continue
            if not unique_lines or unique_lines[-1] != ln:
                unique_lines.append(ln)

        total_travel = dist[dest_station]
        transfer_time = interchanges * 4  # 4 mins per interchange

        # Fare: zone-based, base + zone transitions
        fare = self._compute_fare(path)

        return RouteResult(
            origin_station=origin_station,
            dest_station=dest_station,
            line_sequence=unique_lines,
            station_sequence=path,
            station_names=station_names,
            total_stations=len(path),
            interchanges=interchanges,
            travel_mins=total_travel,
            transfer_mins=transfer_time,
            total_mins=total_travel + transfer_time,
            fare_inr=fare,
        )

    def _compute_fare(self, path: List[str]) -> float:
        """Zone-based fare: base fare + zone transitions."""
        if len(path) < 2:
            return 0.0
        base = 10.0
        zones = [self.stations[s].fare_zone for s in path]
        zone_changes = sum(1 for i in range(1, len(zones)) if zones[i] != zones[i - 1])
        max_zone = max(zones)
        fare = base + (zone_changes * 5.0) + ((max_zone - 1) * 5.0)
        return round(fare, 2)

    # ------------------------------------------------------------------ #
    # Station lookup helpers
    # ------------------------------------------------------------------ #
    def get_station(self, station_id: str) -> Optional[MetroStation]:
        return self.stations.get(station_id)

    def get_station_by_name(self, name: str) -> Optional[MetroStation]:
        for station in self.stations.values():
            if station.name.lower() == name.lower():
                return station
        return None

    def list_stations(self) -> List[MetroStation]:
        return list(self.stations.values())
