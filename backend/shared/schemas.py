"""PuneSync Pydantic v2 data contracts.

These models define the exact schemas shared across all PuneSync microservices
(Stages 1-6) so producers and consumers always agree on field names and types.
"""

from datetime import datetime
from typing import List, Literal, Optional

from pydantic import BaseModel, Field, field_validator


class CommutePlanRequest(BaseModel):
    origin: str = Field(..., description="Starting point name or lat,lng")
    destination: str = Field(..., description="Destination point name or lat,lng")
    departure_time: str = Field(..., description="Departure time in HH:MM format")
    corridor_id: str = Field(..., description="Pune corridor identifier")

    @field_validator("departure_time")
    def _validate_time(cls, v: str) -> str:
        datetime.strptime(v, "%H:%M")
        return v


class ItineraryLeg(BaseModel):
    leg_id: str
    mode: Literal["walk", "metro", "pmpml_feeder", "auto_pod", "shared_auto_pod"]
    from_stop: str
    to_stop: str
    departure_time: str
    arrival_time: str
    duration_mins: int
    distance_km: float
    cost_inr: float
    confidence_score: float = Field(ge=0.0, le=1.0)


class CommutePlanResponse(BaseModel):
    plan_id: str
    origin: str
    destination: str
    departure_time: str
    corridor_id: str
    choke_point_analysis: dict
    direct_road_comparison: dict
    legs: List[ItineraryLeg]
    total_time_mins: int
    total_cost_inr: float
    time_saved_mins: int
    money_saved_inr: float
    generated_at: str


class DynamicRerouteRequest(BaseModel):
    trip_id: str
    current_lat: float
    current_lng: float
    next_waypoint: str
    report_source: Literal["gemini_vision", "rider_ping", "traffic_api", "road_barricade"]


class DynamicRerouteResponse(BaseModel):
    reroute_id: str
    trip_id: str
    hazard_detected: bool
    diversion: Optional[dict]
    new_eta_mins: int
    added_time_mins: int
    status: Literal["rerouted", "maintained"]


class PodMatchRequest(BaseModel):
    metro_station: str
    exit_gate: str
    destination_cluster: str
    time_window_mins: int = Field(default=10, ge=5, le=15)
    max_commuters: int = Field(default=3, ge=2, le=4)


class AutoPod(BaseModel):
    pod_id: str
    driver_name: str
    vehicle_number: str
    metro_station: str
    exit_gate: str
    destination_cluster: str
    departure_time: str
    seats_available: int
    fare_per_person_inr: float
    total_fare_inr: float
    split_meter_locked: bool
    status: Literal["forming", "ready_to_board", "boarding", "en_route", "completed"]
    matched_commuters: List[str] = []


class PodMatchResponse(BaseModel):
    match_id: str
    metro_station: str
    exit_gate: str
    destination_cluster: str
    pods: List[AutoPod]
    boarding_pass_url: Optional[str]
    created_at: str


class PmpmlPulseRequest(BaseModel):
    route_number: str
    stop_name: str
    crowd_state: Literal["seats_available", "standing", "packed"]
    delay_mins: int = 0
    reported_by: str = "rider"


class PmpmlRouteStatus(BaseModel):
    route_number: str
    stop_name: str
    crowd_state: Literal["seats_available", "standing", "packed"]
    delay_mins: int
    last_updated: str
    suggested_alternate: Optional[str]


class DiversionGeminiSchema(BaseModel):
    road_name: str
    blocked_direction: Literal["inbound", "outbound", "both"]
    hazard_type: Literal["barricade", "waterlogging", "accident", "protest", "construction", "other"]
    delay_mins: int
    detour_advice: str
    affected_corridor_id: str


class DiversionRecord(BaseModel):
    diversion_id: str
    road_name: str
    blocked_direction: str
    hazard_type: str
    delay_mins: int
    detour_advice: str
    affected_corridor_id: str
    reported_at: str
    source: Literal["gemini_vision", "rider_ping", "traffic_api"]
    active: bool = True


__all__ = [
    "CommutePlanRequest",
    "ItineraryLeg",
    "CommutePlanResponse",
    "DynamicRerouteRequest",
    "DynamicRerouteResponse",
    "PodMatchRequest",
    "AutoPod",
    "PodMatchResponse",
    "PmpmlPulseRequest",
    "PmpmlRouteStatus",
    "DiversionGeminiSchema",
    "DiversionRecord",
]
