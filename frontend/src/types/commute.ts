export type TravelPreference = 'fastest' | 'budget' | 'comfort';

export type CommuterTab = 'commute' | 'autopod' | 'roadblock';

export type CrowdLevel = 'free' | 'standing' | 'full';

export type SelectedRouteMode = 'multimodal' | 'direct';

export interface JourneyLeg {
  id: string;
  mode: 'walk' | 'metro' | 'bus' | 'autopod' | 'cab';
  icon: string;
  title: string;
  time: string;
  meta: string;
  fare: number;
  supportsCrowdFeedback?: boolean;
}

export interface RoutePlan {
  from: string;
  to: string;
  leaveAt: string;
  recommendedLeaveAt: string;
  earlyMinutes: number;
  savedMinutesAtChoke: number;
  chokePoint: string;
  multimodalDurationMins: number;
  multimodalFare: number;
  directDurationMins: number;
  directFare: number;
  directDelayMins: number;
  smartTip: string;
  legs: JourneyLeg[];
}

export interface CoRider {
  id: string;
  initial: string;
  name: string;
  verified: boolean;
  womenOnlyEligible: boolean;
}

export interface AutoPodRide {
  id: string;
  code: string;
  station: string;
  destination: string;
  pickupTime: string;
  farePerPerson: number;
  autoPlate: string;
  driverName: string;
  riders: CoRider[];
  maxSeats: number;
  womenOnly: boolean;
}

export interface RoadAlert {
  id: string;
  title: string;
  badgeText: string;
  delayMins: number;
  detour: string;
  mapX: number;
  mapY: number;
  photoUrl?: string;
  reportedByUser?: boolean;
  timestamp: string;
}
