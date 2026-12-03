import {
  AutoPodRide,
  CrowdLevel,
  JourneyLeg,
  RoadAlert,
  RoutePlan,
  TravelPreference,
} from '../types/commute';

export const ORIGIN_PRESETS = [
  'Kothrud Depot',
  'Swargate',
  'Shivajinagar',
  'Deccan Gymkhana',
];

export const DESTINATION_PRESETS = [
  'Hinjawadi Phase 2',
  'Baner IT Park',
  'Magarpatta Cybercity',
  'Kharadi EON IT Park',
];

export const INITIAL_ROAD_ALERTS: RoadAlert[] = [
  {
    id: 'alert-baner',
    title: 'Baner Road near Balewadi Phata',
    badgeText: 'Metro Line 3 Barricade • +18 mins',
    delayMins: 18,
    detour: 'Take Sus-Pashan Link Road → Baner Gaon',
    mapX: 260,
    mapY: 250,
    timestamp: 'Live now',
  },
  {
    id: 'alert-university',
    title: 'University Chowk Flyover',
    badgeText: 'Heavy Traffic • +24 mins',
    delayMins: 24,
    detour: 'Use Senapati Bapat Rd → Range Hills Connector',
    mapX: 345,
    mapY: 240,
    timestamp: '4m ago',
  },
];

export const INITIAL_AUTO_PODS: AutoPodRide[] = [
  {
    id: 'pod-8821',
    code: '#POD-8821',
    station: 'Vanaz Gate 2',
    destination: 'Hinjawadi',
    pickupTime: '09:20 AM',
    farePerPerson: 30,
    autoPlate: 'MH-12-TR-4482',
    driverName: 'Rajesh S.',
    maxSeats: 3,
    womenOnly: true,
    riders: [
      {
        id: 'r-1',
        initial: 'S',
        name: 'Sneha M.',
        verified: true,
        womenOnlyEligible: true,
      },
      {
        id: 'r-2',
        initial: 'P',
        name: 'Priya D.',
        verified: true,
        womenOnlyEligible: true,
      },
    ],
  },
  {
    id: 'pod-8834',
    code: '#POD-8834',
    station: 'Vanaz Gate 2',
    destination: 'Hinjawadi',
    pickupTime: '09:28 AM',
    farePerPerson: 30,
    autoPlate: 'MH-12-PQ-7104',
    driverName: 'Mahesh K.',
    maxSeats: 3,
    womenOnly: false,
    riders: [
      {
        id: 'r-3',
        initial: 'A',
        name: 'Aarav T.',
        verified: true,
        womenOnlyEligible: false,
      },
      {
        id: 'r-4',
        initial: 'N',
        name: 'Nikhil R.',
        verified: false,
        womenOnlyEligible: false,
      },
    ],
  },
];

function parseTimeToMinutes(timeStr: string): number {
  const match = timeStr.trim().match(/^(\d{1,2}):(\d{2})\s*(AM|PM)?$/i);
  if (!match) return 9 * 60 + 15;
  let hours = parseInt(match[1], 10);
  const mins = parseInt(match[2], 10);
  const period = match[3]?.toUpperCase();
  if (period === 'PM' && hours < 12) hours += 12;
  if (period === 'AM' && hours === 12) hours = 0;
  return hours * 60 + mins;
}

function formatMinutesToTime(totalMins: number): string {
  const normalized = ((totalMins % (24 * 60)) + 24 * 60) % (24 * 60);
  const h24 = Math.floor(normalized / 60);
  const m = normalized % 60;
  const period = h24 >= 12 ? 'PM' : 'AM';
  const h12 = h24 % 12 === 0 ? 12 : h24 % 12;
  return `${String(h12).padStart(2, '0')}:${String(m).padStart(2, '0')} ${period}`;
}

export function buildRoutePlan(params: {
  from: string;
  to: string;
  leaveAt: string;
  preference: TravelPreference;
  crowdLevel: CrowdLevel;
  bhumkarSurgeExtra: number;
}): RoutePlan {
  const { from, to, leaveAt, preference, crowdLevel, bhumkarSurgeExtra } = params;
  const cleanFrom = from.trim() || 'Kothrud Depot';
  const cleanTo = to.trim() || 'Hinjawadi Phase 2';

  const isDefaultCorridor =
    cleanFrom.toLowerCase().includes('kothrud') &&
    cleanTo.toLowerCase().includes('hinjawadi');

  const leaveMins = parseTimeToMinutes(leaveAt);
  const earlyMins = preference === 'budget' ? 15 : 20;
  const startMins = leaveMins - earlyMins;
  const recommendedLeaveAt = formatMinutesToTime(startMins);

  const isAutoPodSwitched = crowdLevel === 'full' || preference === 'comfort';

  // Keep default corridor exact to Stitch design numbers when using default values
  if (isDefaultCorridor && leaveAt.trim() === '09:15 AM' && bhumkarSurgeExtra === 0) {
    if (preference === 'fastest') {
      const leg3: JourneyLeg =
        crowdLevel === 'full'
          ? {
              id: 'leg-3',
              mode: 'autopod',
              icon: 'electric_rickshaw',
              title: 'Shared Auto-Pod → Hinjawadi Ph 2',
              time: '09:24 AM',
              meta: '15 mins from Vanaz Gate 2 • Arrives 09:39 AM • ₹30 split',
              fare: 30,
              supportsCrowdFeedback: true,
            }
          : {
              id: 'leg-3',
              mode: 'bus',
              icon: 'directions_bus',
              title: 'PMPML 115P → Hinjawadi Ph 2',
              time: '09:24 AM',
              meta:
                crowdLevel === 'standing'
                  ? '17 mins from Vanaz Gate 2 • Standing room only • ₹25'
                  : '17 mins from Vanaz Gate 2 • Arrives 09:41 AM • ₹25',
              fare: 25,
              supportsCrowdFeedback: true,
            };

      return {
        from: cleanFrom,
        to: cleanTo,
        leaveAt,
        recommendedLeaveAt: '08:55 AM',
        earlyMinutes: 20,
        savedMinutesAtChoke: 36,
        chokePoint: 'Bhumkar Chowk',
        multimodalDurationMins: crowdLevel === 'full' ? 44 : 46,
        multimodalFare: crowdLevel === 'full' ? 50 : 50,
        directDurationMins: 83,
        directFare: 260,
        directDelayMins: 38,
        smartTip:
          'Leave at 08:55 AM (20 mins early) to skip Wakad traffic and save 36 mins at Bhumkar Chowk.',
        legs: [
          {
            id: 'leg-1',
            mode: 'walk',
            icon: 'directions_walk',
            title: 'Walk 6m to Anand Nagar',
            time: '08:55 AM',
            meta: 'Arrive at Anand Nagar Metro by 09:01 AM • Free',
            fare: 0,
          },
          {
            id: 'leg-2',
            mode: 'metro',
            icon: 'directions_subway',
            title: 'Pune Metro 18m → Vanaz',
            time: '09:01 AM',
            meta: 'Aqua Line • Skips Paud Road traffic • ₹20',
            fare: 20,
          },
          leg3,
        ],
      };
    }

    if (preference === 'budget') {
      return {
        from: cleanFrom,
        to: cleanTo,
        leaveAt,
        recommendedLeaveAt: '09:00 AM',
        earlyMinutes: 15,
        savedMinutesAtChoke: 30,
        chokePoint: 'Bhumkar Chowk',
        multimodalDurationMins: 52,
        multimodalFare: 35,
        directDurationMins: 83,
        directFare: 260,
        directDelayMins: 38,
        smartTip:
          'Leave at 09:00 AM (15 mins early) via Metro + PMPML Pass to save ₹225 and skip Paud Road jams.',
        legs: [
          {
            id: 'leg-1',
            mode: 'walk',
            icon: 'directions_walk',
            title: 'Walk 8m to Anand Nagar',
            time: '09:00 AM',
            meta: 'Arrive at Anand Nagar Metro by 09:08 AM • Free',
            fare: 0,
          },
          {
            id: 'leg-2',
            mode: 'metro',
            icon: 'directions_subway',
            title: 'Pune Metro 18m → Vanaz',
            time: '09:08 AM',
            meta: 'Aqua Line MahaCard Discount • ₹15',
            fare: 15,
          },
          {
            id: 'leg-3',
            mode: 'bus',
            icon: crowdLevel === 'full' ? 'electric_rickshaw' : 'directions_bus',
            title:
              crowdLevel === 'full'
                ? 'Shared Auto-Pod → Hinjawadi Ph 2'
                : 'PMPML 115P → Hinjawadi Ph 2',
            time: '09:28 AM',
            meta:
              crowdLevel === 'full'
                ? '15 mins from Vanaz Gate 2 • Arrives 09:43 AM • ₹25 split'
                : crowdLevel === 'standing'
                  ? '22 mins from Vanaz Gate 2 • Standing room only • ₹20'
                  : '22 mins from Vanaz Gate 2 • Arrives 09:50 AM • ₹20',
            fare: crowdLevel === 'full' ? 25 : 20,
            supportsCrowdFeedback: true,
          },
        ],
      };
    }

    // Comfort / Women-Only preference
    return {
      from: cleanFrom,
      to: cleanTo,
      leaveAt,
      recommendedLeaveAt: '08:55 AM',
      earlyMinutes: 20,
      savedMinutesAtChoke: 36,
      chokePoint: 'Bhumkar Chowk',
      multimodalDurationMins: 44,
      multimodalFare: 50,
      directDurationMins: 83,
      directFare: 260,
      directDelayMins: 38,
      smartTip:
        'Leave at 08:55 AM for Ladies Coach Aqua Line + verified Women-Only Shared Auto-Pod at Vanaz Gate 2.',
      legs: [
        {
          id: 'leg-1',
          mode: 'walk',
          icon: 'directions_walk',
          title: 'Walk 6m to Anand Nagar',
          time: '08:55 AM',
          meta: 'Lit main road route • Arrives 09:01 AM • Free',
          fare: 0,
        },
        {
          id: 'leg-2',
          mode: 'metro',
          icon: 'directions_subway',
          title: 'Pune Metro 18m → Vanaz',
          time: '09:01 AM',
          meta: 'Aqua Line Ladies Coach • Guaranteed seat • ₹20',
          fare: 20,
        },
        {
          id: 'leg-3',
          mode: 'autopod',
          icon: 'electric_rickshaw',
          title: 'Women-Only Auto-Pod → Hinjawadi Ph 2',
          time: '09:24 AM',
          meta: '15 mins from Vanaz Gate 2 • Verified co-riders • ₹30',
          fare: 30,
          supportsCrowdFeedback: true,
        },
      ],
    };
  }

  // Dynamic route calculation for custom corridors / times / surge simulation
  const baseMetroOrigin = cleanFrom.split(' ')[0] + ' Metro';
  const transitHub = cleanTo.toLowerCase().includes('magarpatta')
    ? 'Ruby Hall Clinic'
    : cleanTo.toLowerCase().includes('kharadi')
      ? 'Ramwadi'
      : 'Vanaz';

  const walkMins = 6;
  const metroMins = preference === 'budget' ? 20 : 18;
  const lastMileMins = isAutoPodSwitched ? 15 : 17;
  const metroFare = preference === 'budget' ? 15 : 20;
  const lastMileFare = isAutoPodSwitched ? 30 : preference === 'budget' ? 20 : 25;

  const leg1Time = formatMinutesToTime(startMins);
  const leg2Time = formatMinutesToTime(startMins + walkMins);
  const leg3Time = formatMinutesToTime(startMins + walkMins + metroMins + 5);
  const arrivalTime = formatMinutesToTime(
    startMins + walkMins + metroMins + 5 + lastMileMins,
  );

  const totalMultimodalMins = walkMins + metroMins + lastMileMins + 5;
  const baseDirectDelay = 38 + bhumkarSurgeExtra;
  const directDurationMins = 45 + baseDirectDelay;
  const directFare = cleanTo.toLowerCase().includes('kharadi') ? 310 : 260;

  return {
    from: cleanFrom,
    to: cleanTo,
    leaveAt,
    recommendedLeaveAt: leg1Time,
    earlyMinutes: earlyMins,
    savedMinutesAtChoke: 36 + Math.round(bhumkarSurgeExtra * 0.7),
    chokePoint: cleanTo.toLowerCase().includes('hinjawadi')
      ? 'Bhumkar Chowk'
      : 'University Chowk',
    multimodalDurationMins: totalMultimodalMins,
    multimodalFare: metroFare + lastMileFare,
    directDurationMins,
    directFare,
    directDelayMins: baseDirectDelay,
    smartTip: `Leave at ${leg1Time} (${earlyMins} mins early) to skip peak bottleneck and save ${36 + Math.round(bhumkarSurgeExtra * 0.7)} mins.`,
    legs: [
      {
        id: 'leg-1',
        mode: 'walk',
        icon: 'directions_walk',
        title: `Walk ${walkMins}m to ${baseMetroOrigin}`,
        time: leg1Time,
        meta: `Arrive at ${baseMetroOrigin} by ${leg2Time} • Free`,
        fare: 0,
      },
      {
        id: 'leg-2',
        mode: 'metro',
        icon: 'directions_subway',
        title: `Pune Metro ${metroMins}m → ${transitHub}`,
        time: leg2Time,
        meta:
          preference === 'comfort'
            ? `Aqua Line Ladies Coach • Skips road traffic • ₹${metroFare}`
            : `Aqua Line • Skips road traffic • ₹${metroFare}`,
        fare: metroFare,
      },
      {
        id: 'leg-3',
        mode: isAutoPodSwitched ? 'autopod' : 'bus',
        icon: isAutoPodSwitched ? 'electric_rickshaw' : 'directions_bus',
        title: isAutoPodSwitched
          ? `${preference === 'comfort' ? 'Women-Only ' : 'Shared '}Auto-Pod → ${cleanTo}`
          : `PMPML Feeder → ${cleanTo}`,
        time: leg3Time,
        meta: isAutoPodSwitched
          ? `${lastMileMins} mins from ${transitHub} Gate 2 • Arrives ${arrivalTime} • ₹${lastMileFare} split`
          : crowdLevel === 'standing'
            ? `${lastMileMins} mins from ${transitHub} Gate 2 • Standing room only • ₹${lastMileFare}`
            : `${lastMileMins} mins from ${transitHub} Gate 2 • Arrives ${arrivalTime} • ₹${lastMileFare}`,
        fare: lastMileFare,
        supportsCrowdFeedback: true,
      },
    ],
  };
}

export function parseRoadAlertInput(
  rawText: string,
  photoUrl?: string,
): RoadAlert {
  const lower = rawText.toLowerCase();

  let title = 'Paud Road near Vanaz Corner';
  let detour = 'Take Karve Road → Chandni Chowk Service Lane';
  let delayMins = 16;
  let mapX = 215;
  let mapY = 395;

  if (lower.includes('baner') || lower.includes('balewadi')) {
    title = 'Baner Phata Junction';
    detour = 'Take Sus-Pashan Link Road → Baner Gaon';
    delayMins = 18;
    mapX = 260;
    mapY = 250;
  } else if (lower.includes('university') || lower.includes('sb road') || lower.includes('shivajinagar')) {
    title = 'University Chowk Flyover';
    detour = 'Use Senapati Bapat Rd → Range Hills Connector';
    delayMins = 24;
    mapX = 345;
    mapY = 240;
  } else if (lower.includes('wakad') || lower.includes('bhumkar')) {
    title = 'Bhumkar Chowk Underpass';
    detour = 'Use Hinjawadi Phase 1 Back Road via Laxmi Chowk';
    delayMins = 32;
    mapX = 205;
    mapY = 175;
  } else if (lower.includes('kothrud') || lower.includes('paud')) {
    title = 'Paud Phata Corridor';
    detour = 'Use Law College Rd → Prabhat Road Bypass';
    delayMins = 14;
    mapX = 235;
    mapY = 445;
  }

  let issueType = 'Traffic Barricade';
  if (lower.includes('metro')) {
    issueType = 'Metro Line 3 Barricade';
  } else if (
    lower.includes('water') ||
    lower.includes('pani') ||
    lower.includes('paani') ||
    lower.includes('rain') ||
    lower.includes('flood')
  ) {
    issueType = 'Waterlogging Alert';
    delayMins += 6;
  } else if (lower.includes('jam') || lower.includes('band') || lower.includes('block')) {
    issueType = 'Road Blockage';
  }

  return {
    id: `alert-${Date.now()}`,
    title,
    badgeText: `${issueType} • +${delayMins} mins`,
    delayMins,
    detour,
    mapX,
    mapY,
    photoUrl,
    reportedByUser: true,
    timestamp: 'Just now',
  };
}
