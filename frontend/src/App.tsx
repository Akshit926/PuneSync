
import { useMemo, useState, useEffect, useCallback } from 'react';
import { APIProvider } from '@vis.gl/react-google-maps';
import { AutoPodTab } from './components/AutoPodTab';
import { Header } from './components/Header';
import { PuneMap } from './components/PuneMap';
import { RoadblockTab } from './components/RoadblockTab';
import { SmartCommuteTab } from './components/SmartCommuteTab';
import {
  INITIAL_AUTO_PODS,
  INITIAL_ROAD_ALERTS,
  buildRoutePlan,
} from './data/puneTransitData';
import { ALL_LOCATIONS } from './data/puneLocations';
import {
  CommuterTab,
  CrowdLevel,
  RoadAlert,
  AutoPodRide,
  RoutePlan,
  SelectedRouteMode,
  TravelPreference,
} from './types/commute';
import {
  mapTravelPreferenceToProfile,
  mapCommutePlanResponseToRoutePlan,
  apiCallWithFallback,
  punesyncApi,
  mapAutoPodToRide,
  mapDiversionToRoadAlert,
} from './api/punesyncApi';

const BUILD_MAPS_API_KEY = import.meta.env.VITE_GOOGLE_MAPS_API_KEY || '';
const API_BASE = import.meta.env.VITE_API_BASE_URL || '';

const DEMO_USER_ID = 'commuter_pune_01';

function formatTimeToHtml(timeStr: string): string {
  // Convert "09:15 AM" -> "09:15", "02:30 PM" -> "14:30"
  const match = timeStr.trim().match(/^(\d{1,2}):(\d{2})\s*(AM|PM)?$/i);
  if (!match) return timeStr;
  let hours = parseInt(match[1], 10);
  const mins = match[2];
  const period = match[3]?.toUpperCase();
  if (period === 'PM' && hours < 12) hours += 12;
  if (period === 'AM' && hours === 12) hours = 0;
  return `${String(hours).padStart(2, '0')}:${mins}`;
}

function formatHtmlTimeToApp(timeStr: string): string {
  // Convert "09:15" -> "09:15 AM", "14:30" -> "02:30 PM"
  const match = timeStr.trim().match(/^(\d{1,2}):(\d{2})$/);
  if (!match) return timeStr;
  let hours = parseInt(match[1], 10);
  const mins = match[2];
  const period = hours >= 12 ? 'PM' : 'AM';
  const h12 = hours % 12 === 0 ? 12 : hours % 12;
  return `${String(h12).padStart(2, '0')}:${mins} ${period}`;
}

export default function App() {
  const [mapsApiKey, setMapsApiKey] = useState<string>(BUILD_MAPS_API_KEY);

  // Fetch Google Maps API key from backend at runtime as fallback if not
  // embedded at build time (served from Cloud Run environment variables).
  useEffect(() => {
    if (BUILD_MAPS_API_KEY) return;
    let cancelled = false;
    punesyncApi.fetchMapsKey().then((resp) => {
      if (!cancelled && resp.apiKey) {
        setMapsApiKey(resp.apiKey);
      }
    }).catch(() => {
      // Key unavailable — map will show "API key not configured" placeholder
    });
    return () => { cancelled = true; };
  }, []);
  const [activeTab, setActiveTab] = useState<CommuterTab>('commute');
  const [preference, setPreference] = useState<TravelPreference>('fastest');

  // Plan Commute form & applied search state
  const [fromInput, setFromInput] = useState('Kothrud Depot');
  const [toInput, setToInput] = useState('Hinjawadi Phase 2');
  const [leaveAtInput, setLeaveAtInput] = useState('09:15 AM');
  const [leaveAtHtmlInput, setLeaveAtHtmlInput] = useState('09:15');

  const onChangeLeaveAt = useCallback((val: string) => {
    setLeaveAtHtmlInput(val);
    setLeaveAtInput(formatHtmlTimeToApp(val));
  }, []);
  const [draftLocations, setDraftLocations] = useState<{
    from?: google.maps.LatLngLiteral;
    to?: google.maps.LatLngLiteral;
  }>({});
  const [appliedSearch, setAppliedSearch] = useState<{
    from: string;
    to: string;
    leaveAt: string;
    fromLoc?: google.maps.LatLngLiteral;
    toLoc?: google.maps.LatLngLiteral;
  }>({
    from: 'Kothrud Depot',
    to: 'Hinjawadi Phase 2',
    leaveAt: '09:15 AM',
  });

  const [selectedRouteMode, setSelectedRouteMode] =
    useState<SelectedRouteMode>('multimodal');
  const [crowdLevel, setCrowdLevel] = useState<CrowdLevel>('free');
  const [bhumkarSurgeExtra, setBhumkarSurgeExtra] = useState(0);

  // Shared Auto-Pod state
  const [womenOnly, setWomenOnly] = useState(true);
  const [verifiedOnly, setVerifiedOnly] = useState(true);
  const [selectedRideId, setSelectedRideId] = useState(INITIAL_AUTO_PODS[0].id);
  const [reservedRideIds, setReservedRideIds] = useState<string[]>([]);

  // Live Road Alerts state
  const [roadAlerts, setRoadAlerts] = useState<RoadAlert[]>(INITIAL_ROAD_ALERTS);
  const [focusedAlertId, setFocusedAlertId] = useState<string | null>(
    INITIAL_ROAD_ALERTS[0].id,
  );

  // Backend-integrated route plan state
  const [routePlan, setRoutePlan] = useState<RoutePlan>(() =>
    buildRoutePlan({
      from: appliedSearch.from,
      to: appliedSearch.to,
      leaveAt: appliedSearch.leaveAt,
      preference,
      crowdLevel,
      bhumkarSurgeExtra,
    }),
  );
  const [routePlanLoading, setRoutePlanLoading] = useState(false);
  const [activeTripId, setActiveTripId] = useState<string | null>(null);

  // Auto-Pod state from backend
  const [pods, setPods] = useState<AutoPodRide[]>(INITIAL_AUTO_PODS);
  const [podsLoading, setPodsLoading] = useState(false);

  // SSE toast notifications
  const [toasts, setToasts] = useState<{ id: string; type: string; message: string }[]>([]);

  const addToast = (type: string, message: string) => {
    const id = `toast_${Date.now()}`;
    setToasts((prev) => [...prev, { id, type, message }]);
    setTimeout(() => setToasts((prev) => prev.filter((t) => t.id !== id)), 5000);
  };

  useEffect(() => {
    let cancelled = false;
    async function loadPods() {
      setPodsLoading(true);
      try {
        const backendPods = await apiCallWithFallback(
          () => punesyncApi.fetchPods(),
          () => Promise.resolve([]),
        );
        if (!cancelled) {
          setPods(backendPods.map(mapAutoPodToRide));
        }
      } catch {
        // keep fallback pods
      } finally {
        if (!cancelled) setPodsLoading(false);
      }
    }
    void loadPods();
    return () => {
      cancelled = true;
    };
  }, []);

  // SSE event stream connection with fallback polling
  useEffect(() => {
    const userId = DEMO_USER_ID;
    let cancelled = false;
    const eventSource = new EventSource(`${API_BASE}/api/stream/${userId}`);

    eventSource.onmessage = (e) => {
      if (cancelled) return;
      try {
        const evt = JSON.parse(e.data);
        if (evt.event_type === 'NEW_DIVERSION') {
          addToast(
            'diversion',
            `New roadblock: ${evt.road_name} (+${evt.delay_mins}m)`,
          );
          // Refresh diversions if on roadblock tab
          if (activeTab === 'roadblock') {
            void punesyncApi.fetchDiversions().then((divs) => {
              const alerts = divs.map(mapDiversionToRoadAlert);
              if (alerts.length > 0) {
                handleAddRoadAlert(alerts[0]);
              }
            });
          }
        } else if (evt.event_type === 'POD_READY') {
          addToast('pod', `Auto-Pod ${evt.auto_pod_id} is ready to board`);
          void punesyncApi.fetchPods().then((p) => setPods(p.map(mapAutoPodToRide)));
        } else if (evt.event_type === 'DYNAMIC_TRIP_REROUTED') {
          addToast(
            'reroute',
            `Trip rerouted: +${evt.added_time_mins}m, new ETA ${evt.new_eta_mins}m`,
          );
          void fetchRoutePlan();
        }
      } catch {
        // ignore parse errors
      }
    };

    eventSource.onerror = () => {
      if (cancelled) return;
      // Fallback to polling
      const pollInterval = setInterval(async () => {
        if (cancelled) {
          clearInterval(pollInterval);
          return;
        }
        try {
          const events = await fetch(`${API_BASE}/api/stream/${userId}/poll`).then((r) =>
            r.json(),
          );
          const recent = (events.events || []).slice(-5);
          for (const evt of recent) {
            if (evt.event_type === 'NEW_DIVERSION') {
              addToast('diversion', `New roadblock: ${evt.road_name}`);
            } else if (evt.event_type === 'POD_READY') {
              addToast('pod', 'Auto-Pod ready to board');
            } else if (evt.event_type === 'DYNAMIC_TRIP_REROUTED') {
              addToast('reroute', 'Trip dynamically rerouted');
              void fetchRoutePlan();
            }
          }
        } catch {
          // polling failed, backend likely offline
        }
      }, 10000);
      return () => clearInterval(pollInterval);
    };

    return () => {
      cancelled = true;
      eventSource.close();
    };
  }, [activeTab]);

  const fetchRoutePlan = useCallback(async () => {
    setRoutePlanLoading(true);
    try {
      const profile = mapTravelPreferenceToProfile(preference, DEMO_USER_ID);
      const request = {
        origin: appliedSearch.from,
        destination: appliedSearch.to,
        departure_time: appliedSearch.leaveAt,
        user_id: DEMO_USER_ID,
        origin_lat: appliedSearch.fromLoc?.lat,
        origin_lng: appliedSearch.fromLoc?.lng,
        dest_lat: appliedSearch.toLoc?.lat,
        dest_lng: appliedSearch.toLoc?.lng,
      } as const;

      const resp = await apiCallWithFallback(
        () => punesyncApi.fetchPlan(request),
        () => {
          throw new Error('Backend unavailable');
        },
      );

      const mapped = mapCommutePlanResponseToRoutePlan(
        resp,
        appliedSearch.from,
        appliedSearch.to,
        appliedSearch.leaveAt,
      );
      setRoutePlan(mapped);
      // Persist trip_id for later completion feedback
      if ((resp as { plan_id?: string }).plan_id) {
        setActiveTripId((resp as { plan_id: string }).plan_id);
      }
    } catch {
      // Fallback to local planner
      const local = buildRoutePlan({
        from: appliedSearch.from,
        to: appliedSearch.to,
        leaveAt: appliedSearch.leaveAt,
        preference,
        crowdLevel,
        bhumkarSurgeExtra,
      });
      setRoutePlan(local);
    } finally {
      setRoutePlanLoading(false);
    }
  }, [appliedSearch, preference, crowdLevel, bhumkarSurgeExtra]);

  const handleSelectPreference = (pref: TravelPreference) => {
    setPreference(pref);
    if (pref === 'comfort') {
      setWomenOnly(true);
    }
  };

  const handleFindRoute = () => {
    setAppliedSearch({
      from: fromInput,
      to: toInput,
      leaveAt: leaveAtInput,
      fromLoc: draftLocations.from,
      toLoc: draftLocations.to,
    });
    void fetchRoutePlan();
  };

  const handleReverseRoute = () => {
    setFromInput(toInput);
    setToInput(fromInput);
    setDraftLocations({ from: draftLocations.to, to: draftLocations.from });
  };

  const handleTriggerFullBus = async () => {
    setCrowdLevel('full');
    setSelectedRouteMode('multimodal');
    setActiveTab('commute');
    // Post pulse to backend
    try {
      await punesyncApi.postPulse({
        route_number: '115P',
        stop_name: 'Vanaz Gate 2',
        crowd_state: 'packed',
        reported_by: 'rider_ping',
      });
    } catch {
      // offline fallback handled by api layer
    }
    void fetchRoutePlan();
  };

  const handleToggleSurge = async () => {
    setBhumkarSurgeExtra((prev) => (prev > 0 ? 0 : 15));
    // Post a reroute to backend to simulate Bhumkar surge
    try {
      await punesyncApi.rerouteTrip({
        trip_id: activeTripId || `trip_${Date.now()}`,
        current_lat: 18.6,
        current_lng: 73.75,
        next_waypoint: 'Bhumkar Chowk',
        report_source: 'road_barricade',
      });
    } catch {
      // offline fallback handled by api layer
    }
    void fetchRoutePlan();
  };

  const handleResetDemo = async () => {
    try {
      await punesyncApi.demoReset();
    } catch {
      // offline fallback
    }
    setPreference('fastest');
    setFromInput('Kothrud Depot');
    setToInput('Hinjawadi Phase 2');
    setLeaveAtInput('09:15 AM');
    setLeaveAtHtmlInput('09:15');
    setDraftLocations({});
    setAppliedSearch({
      from: 'Kothrud Depot',
      to: 'Hinjawadi Phase 2',
      leaveAt: '09:15 AM',
    });
    setSelectedRouteMode('multimodal');
    setCrowdLevel('free');
    setBhumkarSurgeExtra(0);
    setWomenOnly(true);
    setVerifiedOnly(true);
    setReservedRideIds([]);
    setRoadAlerts(INITIAL_ROAD_ALERTS);
    setFocusedAlertId(INITIAL_ROAD_ALERTS[0].id);
    setActiveTripId(null);
    const local = buildRoutePlan({
      from: 'Kothrud Depot',
      to: 'Hinjawadi Phase 2',
      leaveAt: '09:15 AM',
      preference: 'fastest',
      crowdLevel: 'free',
      bhumkarSurgeExtra: 0,
    });
    setRoutePlan(local);
  };

  const handleMatchPod = async (
    metroStation: string,
    destinationCluster: string,
    womenOnlyPref: boolean,
    verifiedOnlyPref: boolean,
  ) => {
    const profile = mapTravelPreferenceToProfile(
      womenOnlyPref ? 'comfort' : preference,
      DEMO_USER_ID,
    );
    await punesyncApi.matchPod({
      metro_station: metroStation,
      exit_gate: 'Gate 1',
      destination_cluster: destinationCluster,
      time_window_mins: 10,
      max_commuters: 3,
      user_id: DEMO_USER_ID,
      women_only: womenOnlyPref,
      verified_only: verifiedOnlyPref,
      departure_time: leaveAtInput,
    });
    // Refresh pods list after match
    const backendPods = await apiCallWithFallback(
      () => punesyncApi.fetchPods(),
      () => Promise.resolve([]),
    );
    setPods(backendPods.map(mapAutoPodToRide));
  };

  const handleSimulateJoin = async (podId: string) => {
    await punesyncApi.simulateJoin(podId);
    const backendPods = await apiCallWithFallback(
      () => punesyncApi.fetchPods(),
      () => Promise.resolve([]),
    );
    setPods(backendPods.map(mapAutoPodToRide));
  };

  const handleToggleReserve = (rideId: string) => {
    setReservedRideIds((prev) =>
      prev.includes(rideId)
        ? prev.filter((id) => id !== rideId)
        : [...prev, rideId],
    );
  };

  const handleAddRoadAlert = async (alert: RoadAlert) => {
    setRoadAlerts((prev) => [alert, ...prev]);
    setFocusedAlertId(alert.id);
    // If a trip is active, re-fetch plan to reflect diversion
    if (activeTripId) {
      void fetchRoutePlan();
    }
  };

  const handleCompleteTrip = async () => {
    if (!activeTripId) return;
    try {
      const routeDuration = routePlan.multimodalDurationMins;
      await punesyncApi.completeTrip(activeTripId, routeDuration);
    } catch {
      // offline fallback
    }
  };

  const tabs: {
    id: CommuterTab;
    desktopLabel: string;
    mobileLabel: string;
  }[] = [
    { id: 'commute', desktopLabel: 'Plan Commute', mobileLabel: 'Commute' },
    { id: 'autopod', desktopLabel: 'Shared Auto-Pod', mobileLabel: 'Auto-Pod' },
    { id: 'roadblock', desktopLabel: 'Report Roadblock', mobileLabel: 'Roadblock' },
  ];

  const appShell = (
    <div className="bg-surface text-on-surface font-body min-h-screen flex flex-col">
      <Header
        preference={preference}
        onSelectPreference={handleSelectPreference}
        activeTab={activeTab}
        onTriggerFullBus={handleTriggerFullBus}
        onToggleSurge={handleToggleSurge}
        surgeActive={bhumkarSurgeExtra > 0}
        onResetDemo={handleResetDemo}
      />

      {/* SSE Toast Notifications */}
      <div className="fixed top-6 right-6 z-50 flex flex-col gap-gutter-xs pointer-events-none">
        {toasts.map((t) => (
          <div
            key={t.id}
            className={`pointer-events-auto px-gutter-md py-gutter-sm rounded-lg shadow-lg border text-sm font-body min-w-[300px] ${
              t.type === 'diversion'
                ? 'bg-rose text-on-rose border-rose/50'
                : t.type === 'pod'
                  ? 'bg-aqua text-on-aqua border-aqua/50'
                  : 'bg-primary text-on-primary border-primary/50'
            }`}
          >
            <div className="flex items-start gap-gutter-xs">
              <span className="material-symbols-outlined text-body-sm shrink-0 mt-0.5">
                {t.type === 'diversion' ? 'report' : t.type === 'pod' ? 'device_hub' : 'reroute'}
              </span>
              <span>{t.message}</span>
            </div>
          </div>
        ))}
      </div>

      {/* Main 55/45 Split Workspace (Desktop) & Map + Bottom Sheet (Mobile) */}
      <main className="flex-1 flex flex-col lg:grid lg:grid-cols-12 min-h-0">
        <PuneMap
          apiKeyPresent={Boolean(mapsApiKey)}
          activeTab={activeTab}
          routePlan={routePlan}
          selectedRouteMode={selectedRouteMode}
          onSelectRouteMode={setSelectedRouteMode}
          roadAlerts={roadAlerts}
          focusedAlertId={focusedAlertId}
          onSelectAlert={(id) => setFocusedAlertId(id)}
          onSwitchTab={setActiveTab}
          autoPodFormingCount={womenOnly ? 1 : INITIAL_AUTO_PODS.length}
          selectedLocations={{
            from: appliedSearch.fromLoc,
            to: appliedSearch.toLoc,
          }}
        />

        {/* Right ~45% Drawer on Desktop / Pure White Bottom Sheet on Mobile */}
        <aside className="flex-1 lg:col-span-5 -mt-gutter-lg lg:mt-0 relative z-20 bg-surface-container lg:bg-surface border-t lg:border-t-0 border-outline-variant rounded-t-xl lg:rounded-none p-gutter-lg lg:p-gutter-xl shadow-lg lg:shadow-none flex flex-col gap-gutter-md lg:gap-gutter-lg lg:overflow-y-auto">
          {/* Mobile Bottom-Sheet Drag Handle */}
          <div
            className="w-10 h-1 rounded-full bg-outline mx-auto lg:hidden"
            aria-hidden="true"
          />

          {/* 3-Tab Switcher */}
          <div
            role="tablist"
            aria-label="Commuter Views"
            className="grid grid-cols-3 gap-gutter-xs p-gutter-xs bg-surface lg:bg-surface-container rounded-lg border border-outline-variant lg:shadow-sm"
          >
            {tabs.map((tab) => {
              const selected = activeTab === tab.id;
              return (
                <button
                  key={tab.id}
                  type="button"
                  role="tab"
                  aria-selected={selected}
                  onClick={() => setActiveTab(tab.id)}
                  className={`px-gutter-xs lg:px-gutter-sm py-gutter-xs lg:py-gutter-sm rounded-md font-label text-label-sm lg:text-label-md transition-colors duration-150 cursor-pointer whitespace-nowrap truncate ${
                    selected
                      ? 'bg-aqua text-on-aqua shadow-sm'
                      : 'text-on-surface-muted hover:text-primary'
                  }`}
                >
                  <span className="lg:hidden">{tab.mobileLabel}</span>
                  <span className="hidden lg:inline">{tab.desktopLabel}</span>
                </button>
              );
            })}
          </div>

          {activeTab === 'commute' && (
            <SmartCommuteTab
              apiKeyPresent={Boolean(mapsApiKey)}
              fromInput={fromInput}
              toInput={toInput}
              leaveAtInput={leaveAtHtmlInput}
              onChangeFrom={setFromInput}
              onChangeTo={setToInput}
              onChangeLeaveAt={onChangeLeaveAt}
              onSelectFromLocation={(loc) =>
                setDraftLocations((prev) => ({ ...prev, from: loc }))
              }
              onSelectToLocation={(loc) =>
                setDraftLocations((prev) => ({ ...prev, to: loc }))
              }
              onReverseRoute={handleReverseRoute}
              onFindRoute={handleFindRoute}
              routePlan={routePlan}
              routePlanLoading={routePlanLoading}
              onCompleteTrip={handleCompleteTrip}
              selectedRouteMode={selectedRouteMode}
              onSelectRouteMode={setSelectedRouteMode}
              crowdLevel={crowdLevel}
              onSelectCrowdLevel={setCrowdLevel}
              onOpenAutoPodTab={() => setActiveTab('autopod')}
              allLocations={ALL_LOCATIONS}
            />
          )}

          {activeTab === 'autopod' && (
            <AutoPodTab
              pods={pods}
              selectedRideId={selectedRideId}
              onSelectRide={setSelectedRideId}
              womenOnly={womenOnly}
              onToggleWomenOnly={() => setWomenOnly((prev) => !prev)}
              verifiedOnly={verifiedOnly}
              onToggleVerifiedOnly={() => setVerifiedOnly((prev) => !prev)}
              reservedRideIds={reservedRideIds}
              onToggleReserve={handleToggleReserve}
              onMatchPod={handleMatchPod}
              onSimulateJoin={handleSimulateJoin}
              isLoading={podsLoading}
            />
          )}

          {activeTab === 'roadblock' && (
            <RoadblockTab
              roadAlerts={roadAlerts}
              focusedAlertId={focusedAlertId}
              onSelectAlert={(id) => setFocusedAlertId(id)}
              onAddRoadAlert={handleAddRoadAlert}
            />
          )}
        </aside>
      </main>
    </div>
  );

  if (!mapsApiKey) {
    return appShell;
  }

  return (
    <APIProvider
      apiKey={mapsApiKey}
      language="en"
      region="IN"
      libraries={['marker', 'places', 'routes']}
    >
      {appShell}
    </APIProvider>
  );
}
