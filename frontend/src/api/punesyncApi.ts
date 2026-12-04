/**
 * PuneSync Frontend — API & Adapter Layer
 *
 * Maps backend FastAPI responses directly into the TypeScript interfaces
 * defined in src/types/commute.ts. Every call has an automatic in-memory
 * fallback so the UI keeps working when the backend is offline.
 */

import {
  AutoPodRide,
  CommuterTab,
  CrowdLevel,
  JourneyLeg,
  RoadAlert,
  RoutePlan,
  TravelPreference,
} from '../types/commute';

// ---------------------------------------------------------------------------
// Backend base URL (relative in production, proxied in dev via vite.config.ts)
// ---------------------------------------------------------------------------
const API_BASE = import.meta.env.VITE_API_BASE_URL || '';

async function fetchJson<T>(
  input: RequestInfo | URL,
  init?: RequestInit,
): Promise<T> {
  const res = await fetch(`${API_BASE}${input}`, {
    headers: {
      'Content-Type': 'application/json',
      ...(init?.headers || {}),
    },
    ...init,
  });
  if (!res.ok) {
    const text = await res.text().catch(() => '');
    throw new Error(`API ${res.status} ${res.statusText}${text ? ': ' + text : ''}`);
  }
  return (await res.json()) as T;
}

// ---------------------------------------------------------------------------
// TypeScript shapes matching backend Pydantic models
// ---------------------------------------------------------------------------

interface BackendUserProfile {
  user_id: string;
  name: string;
  gender?: string;
  verified: boolean;
  walking_limit_mins: number;
  women_only_pod: boolean;
  verified_only_pod: boolean;
  avoid_crowded_buses: boolean;
  objective_weights: { speed: number; cost: number; comfort: number };
  learned_corridors: string[];
}

interface BackendCommutePlanRequest {
  origin: string;
  destination: string;
  departure_time: string;
  corridor_id?: string;
  user_id?: string;
  origin_lat?: number;
  origin_lng?: number;
  dest_lat?: number;
  dest_lng?: number;
  travel_date?: string;
}

interface BackendItineraryLeg {
  leg_id: string;
  mode: string;
  from_stop: string;
  to_stop: string;
  departure_time: string;
  arrival_time: string;
  duration_mins: number;
  distance_km: number;
  cost_inr: number;
  confidence_score: number;
}

interface BackendCommutePlanResponse {
  plan_id: string;
  origin: string;
  destination: string;
  departure_time: string;
  corridor_id: string;
  choke_point_analysis: Record<string, unknown>;
  direct_road_comparison: Record<string, unknown>;
  legs: BackendItineraryLeg[];
  total_time_mins: number;
  total_cost_inr: number;
  time_saved_mins: number;
  money_saved_inr: number;
  generated_at: string;
}

interface BackendPmpmlPulseRequest {
  route_number: string;
  stop_name: string;
  crowd_state: 'seats' | 'standing' | 'packed';
  delay_mins?: number;
  reported_by?: string;
}

interface BackendPodMatchRequest {
  metro_station: string;
  exit_gate: string;
  destination_cluster: string;
  time_window_mins?: number;
  max_commuters?: number;
  user_id?: string;
  women_only?: boolean;
  verified_only?: boolean;
  departure_time?: string;
}

interface BackendAutoPod {
  pod_id: string;
  driver_name: string;
  vehicle_number: string;
  metro_station: string;
  exit_gate: string;
  destination_cluster: string;
  departure_time: string;
  seats_available: number;
  fare_per_person_inr: number;
  total_fare_inr: number;
  split_meter_locked: boolean;
  status: string;
  matched_commuters: string[];
}

interface BackendPodMatchResponse {
  match_id: string;
  metro_station: string;
  exit_gate: string;
  destination_cluster: string;
  pods: BackendAutoPod[];
  boarding_pass_url?: string;
  created_at: string;
}

interface BackendDiversionRecord {
  diversion_id: string;
  road_name: string;
  blocked_direction: string;
  hazard_type: string;
  delay_mins: number;
  detour_advice: string;
  affected_corridor_id: string;
  reported_at: string;
  source: string;
  active: boolean;
}

// ---------------------------------------------------------------------------
// Adapters: Backend -> Frontend types
// ---------------------------------------------------------------------------

const MODE_ICON_MAP: Record<string, string> = {
  walk: 'directions_walk',
  metro: 'directions_subway',
  pmpml_feeder: 'directions_bus',
  auto_pod: 'electric_rickshaw',
  shared_auto_pod: 'electric_rickshaw',
};

const MODE_TITLE_MAP: Record<string, string> = {
  walk: 'Walk',
  metro: 'Metro',
  pmpml_feeder: 'PMPML Feeder',
  auto_pod: 'Shared Auto-Pod',
  shared_auto_pod: 'Shared Auto-Pod',
};

export function mapTravelPreferenceToProfile(
  pref: TravelPreference,
  userId = 'commuter_pune_01',
): BackendUserProfile {
  const base = {
    user_id: userId,
    name: 'Pune Commuter',
    verified: true,
    avoid_crowded_buses: true,
    learned_corridors: [] as string[],
  };
  switch (pref) {
    case 'fastest':
      return {
        ...base,
        walking_limit_mins: 12,
        women_only_pod: false,
        verified_only_pod: false,
        objective_weights: { speed: 0.7, cost: 0.15, comfort: 0.15 },
      };
    case 'budget':
      return {
        ...base,
        walking_limit_mins: 15,
        women_only_pod: false,
        verified_only_pod: false,
        objective_weights: { speed: 0.2, cost: 0.65, comfort: 0.15 },
      };
    case 'comfort':
      return {
        ...base,
        walking_limit_mins: 8,
        women_only_pod: true,
        verified_only_pod: true,
        objective_weights: { speed: 0.2, cost: 0.2, comfort: 0.6 },
      };
  }
}

export function mapCommutePlanResponseToRoutePlan(
  resp: BackendCommutePlanResponse,
  from: string,
  to: string,
  leaveAt: string,
): RoutePlan {
  const legs: JourneyLeg[] = (resp.legs || []).map((leg, idx) => {
    const modeKey = leg.mode.replace('shared_auto_pod', 'auto_pod').replace('pmpml_feeder', 'bus');
    return {
      id: leg.leg_id || `leg-${idx + 1}`,
      mode: (modeKey === 'bus' || modeKey === 'auto_pod' || modeKey === 'walk' || modeKey === 'metro' || modeKey === 'cab'
        ? modeKey
        : 'walk') as JourneyLeg['mode'],
      icon: MODE_ICON_MAP[leg.mode] || 'directions',
      title: MODE_TITLE_MAP[leg.mode] || leg.from_stop + ' → ' + leg.to_stop,
      time: leg.departure_time,
      meta: `${leg.arrival_time} • ₹${leg.cost_inr.toFixed(0)}`,
      fare: Math.round(leg.cost_inr || 0),
      supportsCrowdFeedback: modeKey === 'bus',
    };
  });

  const directComp = resp.direct_road_comparison || {};
  const choke = resp.choke_point_analysis || {};

  return {
    from,
    to,
    leaveAt,
    recommendedLeaveAt: resp.departure_time,
    earlyMinutes: Math.max(0, parseInt(String(leaveAt.split(' ')[0]), 10) - 8) || 20,
    savedMinutesAtChoke: resp.time_saved_mins || 0,
    chokePoint: (choke.choke_point as string) || 'Bhumkar Chowk',
    multimodalDurationMins: resp.total_time_mins || 0,
    multimodalFare: Math.round(resp.total_cost_inr || 0),
    directDurationMins: Number(directComp.total_time_mins) || 0,
    directFare: Number(directComp.cost_inr) || 0,
    directDelayMins: Number(directComp.predicted_delay_mins) || 0,
    smartTip: (choke.predicted_delay_mins != null
      ? `Expected ${choke.predicted_delay_mins}m delay at ${choke.choke_point || 'choke point'}. Leave early to save time.`
      : 'Multimodal plan saves time and money vs direct road.'),
    legs,
  };
}

export function mapCrowdLevelToBackend(level: CrowdLevel): 'seats' | 'standing' | 'packed' {
  switch (level) {
    case 'free':
      return 'seats';
    case 'standing':
      return 'standing';
    case 'full':
      return 'packed';
  }
}

export function mapBackendCrowdToFrontend(state: string): CrowdLevel {
  switch (state) {
    case 'seats':
      return 'free';
    case 'standing':
      return 'standing';
    case 'packed':
      return 'full';
    default:
      return 'free';
  }
}

export function mapAutoPodToRide(pod: BackendAutoPod): AutoPodRide {
  return {
    id: pod.pod_id,
    code: `#POD-${pod.pod_id.slice(-4)}`,
    station: pod.metro_station,
    destination: pod.destination_cluster,
    pickupTime: pod.departure_time,
    farePerPerson: Math.round(pod.fare_per_person_inr || 0),
    autoPlate: pod.vehicle_number,
    driverName: pod.driver_name,
    riders: (pod.matched_commuters || []).map((name, idx) => ({
      id: `r-${idx + 1}`,
      initial: name.charAt(0).toUpperCase(),
      name,
      verified: true,
      womenOnlyEligible: true,
    })),
    maxSeats: 3 - pod.seats_available + (pod.matched_commuters || []).length,
    womenOnly: pod.status.includes('women') || false,
  };
}

export function mapDiversionToRoadAlert(div: BackendDiversionRecord): RoadAlert {
  return {
    id: div.diversion_id,
    title: div.road_name,
    badgeText: `${div.hazard_type.charAt(0).toUpperCase() + div.hazard_type.slice(1)} • +${div.delay_mins} mins`,
    delayMins: div.delay_mins,
    detour: div.detour_advice,
    mapX: 260,
    mapY: 250,
    timestamp: div.reported_at,
    reportedByUser: div.source === 'rider_ping',
  };
}

// ---------------------------------------------------------------------------
// API calls
// ---------------------------------------------------------------------------

export const punesyncApi = {
  // --- Health ---
  async health() {
    return fetchJson<{ status: string; counts: Record<string, number> }>('/api/health');
  },

  // --- User Profile ---
  async upsertUserProfile(profile: BackendUserProfile) {
    return fetchJson<BackendUserProfile>('/api/users/profile', {
      method: 'POST',
      body: JSON.stringify(profile),
    });
  },

  // --- Commute Plan ---
  async fetchPlan(request: BackendCommutePlanRequest) {
    return fetchJson<BackendCommutePlanResponse>('/api/traffic/plan', {
      method: 'POST',
      body: JSON.stringify(request),
    });
  },

  // --- Transit Pulse ---
  async postPulse(pulse: BackendPmpmlPulseRequest) {
    return fetchJson<{ status: string }>('/api/transit/pulse', {
      method: 'POST',
      body: JSON.stringify(pulse),
    });
  },

  // --- Trip Complete ---
  async completeTrip(tripId: string, actualDurationMins: number) {
    return fetchJson<{ trip_id: string; status: string }>(
      `/api/trips/${encodeURIComponent(tripId)}/complete`,
      {
        method: 'POST',
        body: JSON.stringify({ actual_duration_mins: actualDurationMins }),
      },
    );
  },

  // --- Auto-Pods ---
  async fetchPods() {
    return fetchJson<BackendAutoPod[]>('/api/pods');
  },

  async matchPod(request: BackendPodMatchRequest) {
    return fetchJson<BackendPodMatchResponse>('/api/pods/match', {
      method: 'POST',
      body: JSON.stringify(request),
    });
  },

  async simulateJoin(podId: string) {
    return fetchJson<{ pod_id: string; status: string }>('/api/pods/simulate-join', {
      method: 'POST',
      body: JSON.stringify({ pod_id: podId }),
    });
  },

  // --- Diversions ---
  async fetchDiversions() {
    return fetchJson<BackendDiversionRecord[]>('/api/diversions');
  },

  async reportDiversion(formData: FormData) {
    const res = await fetch(`${API_BASE}/api/diversions/report`, {
      method: 'POST',
      body: formData,
      // Do NOT set Content-Type — browser sets boundary for multipart
    });
    if (!res.ok) {
      const text = await res.text().catch(() => '');
      throw new Error(`API ${res.status} ${res.statusText}${text ? ': ' + text : ''}`);
    }
    return res.json();
  },

  // --- Reroute ---
  async rerouteTrip(request: {
    trip_id: string;
    current_lat: number;
    current_lng: number;
    next_waypoint: string;
    report_source: string;
  }) {
    return fetchJson<{
      reroute_id: string;
      trip_id: string;
      hazard_detected: boolean;
      new_eta_mins: number;
      added_time_mins: number;
      status: string;
    }>('/api/traffic/reroute', {
      method: 'POST',
      body: JSON.stringify(request),
    });
  },

  // --- Demo Reset ---
  async demoReset() {
    return fetchJson<{ status: string }>('/api/demo/reset', { method: 'POST' });
  },

  // --- Google Maps API Key ---
  async fetchMapsKey() {
    return fetchJson<{ apiKey: string }>('/api/config/maps-key');
  },
};

// ---------------------------------------------------------------------------
// Fallback (offline) implementations — keep UI functional without backend
// ---------------------------------------------------------------------------

const DEMO_USER_ID = 'commuter_pune_01';

let offlinePods: BackendAutoPod[] = [];
let offlineDiversions: BackendDiversionRecord[] = [];

export const punesyncApiFallback = {
  async health() {
    return { status: 'degraded', counts: {} };
  },
  async upsertUserProfile(profile: BackendUserProfile) {
    return profile;
  },
  async fetchPlan(_request: BackendCommutePlanRequest) {
    throw new Error('Backend unavailable — using local route planner');
  },
  async postPulse(_pulse: BackendPmpmlPulseRequest) {
    return { status: 'offline_fallback' };
  },
  async completeTrip(_tripId: string, _actualDurationMins: number) {
    return { trip_id: _tripId, status: 'completed_offline' };
  },
  async fetchPods() {
    return offlinePods;
  },
  async matchPod(request: BackendPodMatchRequest) {
    const pod: BackendAutoPod = {
      pod_id: `pod_offline_${Date.now()}`,
      driver_name: 'Demo Driver',
      vehicle_number: 'MH-12-DEMO',
      metro_station: request.metro_station,
      exit_gate: 'Gate 1',
      destination_cluster: request.destination_cluster,
      departure_time: request.departure_time || '09:15 AM',
      seats_available: 2,
      fare_per_person_inr: 97,
      total_fare_inr: 291,
      split_meter_locked: true,
      status: 'forming',
      matched_commuters: [request.user_id || DEMO_USER_ID],
    };
    offlinePods.push(pod);
    return { match_id: `match_${Date.now()}`, ...pod, pods: [pod] };
  },
  async simulateJoin(podId: string) {
    const pod = offlinePods.find((p) => p.pod_id === podId);
    if (pod) {
      pod.seats_available = Math.max(0, pod.seats_available - 1);
      pod.matched_commuters.push(`rider_${Date.now()}`);
      if (pod.seats_available === 0) pod.status = 'ready_to_board';
    }
    return { pod_id: podId, status: pod?.status || 'forming' };
  },
  async fetchDiversions() {
    return offlineDiversions;
  },
  async reportDiversion(formData: FormData) {
    const note = formData.get('note') as string;
    const div: BackendDiversionRecord = {
      diversion_id: `div_offline_${Date.now()}`,
      road_name: 'Reported Roadblock',
      blocked_direction: 'unknown',
      hazard_type: 'other',
      delay_mins: 15,
      detour_advice: 'Follow traffic police directions.',
      affected_corridor_id: 'corridor_unknown',
      reported_at: new Date().toISOString(),
      source: 'rider_ping',
      active: true,
    };
    offlineDiversions.push(div);
    return { diversion: div, affected_trips: [] };
  },
  async rerouteTrip(_request: { trip_id: string; current_lat: number; current_lng: number; next_waypoint: string; report_source: string }) {
    return {
      reroute_id: `rr_offline_${Date.now()}`,
      trip_id: _request.trip_id,
      hazard_detected: false,
      new_eta_mins: 0,
      added_time_mins: 0,
      status: 'maintained',
    };
  },
  async demoReset() {
    offlinePods = [];
    offlineDiversions = [];
    return { status: 'reset_offline' };
  },
};

// ---------------------------------------------------------------------------
// Connection health check
// ---------------------------------------------------------------------------

let _backendAvailable: boolean | null = null;
let _backendCheckTime = 0;

export async function isBackendAvailable(): Promise<boolean> {
  const now = Date.now();
  if (_backendAvailable !== null && now - _backendCheckTime < 10000) {
    return _backendAvailable;
  }
  try {
    await punesyncApi.health();
    _backendAvailable = true;
    _backendCheckTime = now;
    return true;
  } catch {
    _backendAvailable = false;
    _backendCheckTime = now;
    return false;
  }
}

export async function apiCallWithFallback<T>(
  backendCall: () => Promise<T>,
  fallbackCall: () => Promise<T>,
): Promise<T> {
  if (await isBackendAvailable()) {
    try {
      return await backendCall();
    } catch {
      // Fall through to fallback
    }
  }
  return fallbackCall();
}
