import { useCallback, useEffect, useRef, useState } from 'react';
import {
  APILoadingStatus,
  AdvancedMarker,
  InfoWindow,
  Map as GoogleMap,
  Pin,
  useAdvancedMarkerRef,
  useApiLoadingStatus,
  useMap,
  useMapsLibrary,
} from '@vis.gl/react-google-maps';
import {
  CommuterTab,
  RoadAlert,
  RoutePlan,
  SelectedRouteMode,
} from '../types/commute';

interface PuneMapProps {
  apiKeyPresent: boolean;
  activeTab: CommuterTab;
  routePlan: RoutePlan;
  selectedRouteMode: SelectedRouteMode;
  onSelectRouteMode: (mode: SelectedRouteMode) => void;
  roadAlerts: RoadAlert[];
  focusedAlertId: string | null;
  onSelectAlert: (alertId: string) => void;
  onSwitchTab: (tab: CommuterTab) => void;
  autoPodFormingCount: number;
  selectedLocations?: {
    from?: google.maps.LatLngLiteral;
    to?: google.maps.LatLngLiteral;
  };
}

interface ResolvedPlaceInfo {
  location: google.maps.LatLngLiteral;
  title: string;
  subtitle: string;
}

interface MarkerWithWindowProps {
  position: google.maps.LatLngLiteral;
  title: string;
  subtitle: string;
  background: string;
  borderColor: string;
  glyphColor: string;
  glyphText?: string;
  isOpen: boolean;
  onToggle: () => void;
  onClose: () => void;
}

function InteractiveAdvancedMarker({
  position,
  title,
  subtitle,
  background,
  borderColor,
  glyphColor,
  glyphText,
  isOpen,
  onToggle,
  onClose,
}: MarkerWithWindowProps) {
  const [markerRef, marker] = useAdvancedMarkerRef();

  return (
    <>
      <AdvancedMarker
        ref={markerRef}
        position={position}
        title={title}
        onClick={onToggle}
      >
        <Pin
          background={background}
          borderColor={borderColor}
          glyphColor={glyphColor}
          glyphText={glyphText}
        />
      </AdvancedMarker>
      {isOpen && marker && (
        <InfoWindow anchor={marker} maxWidth={240} onCloseClick={onClose}>
          <div className="p-1 text-on-surface">
            <p className="font-headline text-label-md text-primary">{title}</p>
            <p className="font-body text-body-sm text-on-surface-muted mt-0.5">{subtitle}</p>
          </div>
        </InfoWindow>
      )}
    </>
  );
}

interface LiveMapContentProps {
  activeTab: CommuterTab;
  routePlan: RoutePlan;
  selectedRouteMode: SelectedRouteMode;
  roadAlerts: RoadAlert[];
  focusedAlertId: string | null;
  onSelectAlert: (alertId: string) => void;
  selectedLocations?: {
    from?: google.maps.LatLngLiteral;
    to?: google.maps.LatLngLiteral;
  };
  showTraffic: boolean;
  showTransit: boolean;
  onRouteStatus: (statusText: string | null) => void;
  recenterSignal: number;
  zoomInSignal: number;
}

function LiveMapContent({
  activeTab,
  routePlan,
  selectedRouteMode,
  roadAlerts,
  focusedAlertId,
  onSelectAlert,
  selectedLocations,
  showTraffic,
  showTransit,
  onRouteStatus,
  recenterSignal,
  zoomInSignal,
}: LiveMapContentProps) {
  const map = useMap();
  const placesLib = useMapsLibrary('places');
  const routesLib = useMapsLibrary('routes');

  const [resolvedCache, setResolvedCache] = useState<
    Record<string, ResolvedPlaceInfo>
  >({});
  const [openMarkerKey, setOpenMarkerKey] = useState<string | null>(null);

  const polylinesRef = useRef<google.maps.Polyline[]>([]);
  const transitLayerRef = useRef<google.maps.TransitLayer | null>(null);
  const trafficLayerRef = useRef<google.maps.TrafficLayer | null>(null);

  // Attach/toggle TransitLayer and TrafficLayer
  useEffect(() => {
    if (!map) return;

    if (!transitLayerRef.current) {
      transitLayerRef.current = new google.maps.TransitLayer();
    }
    if (!trafficLayerRef.current) {
      trafficLayerRef.current = new google.maps.TrafficLayer();
    }

    transitLayerRef.current.setMap(showTransit ? map : null);
    trafficLayerRef.current.setMap(showTraffic ? map : null);

    return () => {
      transitLayerRef.current?.setMap(null);
      trafficLayerRef.current?.setMap(null);
    };
  }, [map, showTraffic, showTransit]);

  // Helper to resolve Pune places dynamically via Places API (New) Place.searchByText
  const resolveQuery = useCallback(
    async (cacheKey: string, query: string, fallbackTitle: string) => {
      if (!placesLib || resolvedCache[cacheKey]) return;
      try {
        const { places } = await placesLib.Place.searchByText({
          textQuery: `${query}, Pune, Maharashtra, India`,
          fields: ['location', 'displayName', 'formattedAddress'],
          maxResultCount: 1,
        });
        const first = places?.[0];
        if (first?.location) {
          const latLng: google.maps.LatLngLiteral = {
            lat: first.location.lat(),
            lng: first.location.lng(),
          };
          setResolvedCache((prev) => ({
            ...prev,
            [cacheKey]: {
              location: latLng,
              title: first.displayName || fallbackTitle,
              subtitle: first.formattedAddress || query,
            },
          }));
        }
      } catch (err) {
        console.error(`Unable to resolve place "${query}":`, err);
      }
    },
    [placesLib, resolvedCache],
  );

  useEffect(() => {
    if (!placesLib) return;

    if (!selectedLocations?.from) {
      void resolveQuery(
        `from:${routePlan.from}`,
        routePlan.from,
        routePlan.from,
      );
    }
    if (!selectedLocations?.to) {
      void resolveQuery(`to:${routePlan.to}`, routePlan.to, routePlan.to);
    }
    void resolveQuery(
      'hub:vanaz',
      'Vanaz Metro Station',
      'Vanaz Gate 2 Interchange',
    );
    roadAlerts.forEach((alert) => {
      void resolveQuery(`alert:${alert.id}`, alert.title, alert.title);
    });
  }, [
    placesLib,
    routePlan.from,
    routePlan.to,
    roadAlerts,
    selectedLocations,
    resolveQuery,
  ]);

  const originPos =
    selectedLocations?.from ?? resolvedCache[`from:${routePlan.from}`]?.location;
  const destPos =
    selectedLocations?.to ?? resolvedCache[`to:${routePlan.to}`]?.location;
  const vanazPos = resolvedCache['hub:vanaz']?.location;

  // Compute routes using modern Routes API JS SDK wrapper (Route.computeRoutes)
  useEffect(() => {
    if (!map || !routesLib) return;

    // Cleanup any previous route polylines
    polylinesRef.current.forEach((p) => p.setMap(null));
    polylinesRef.current = [];

    if (activeTab === 'autopod') {
      if (vanazPos && destPos) {
        const bounds = new google.maps.LatLngBounds();
        bounds.extend(vanazPos);
        bounds.extend(destPos);
        map.fitBounds(bounds, 72);
      }
      onRouteStatus(null);
      return;
    }

    if (activeTab === 'roadblock') {
      const focused = roadAlerts.find((a) => a.id === focusedAlertId);
      const alertInfo = focused
        ? resolvedCache[`alert:${focused.id}`]
        : undefined;
      if (alertInfo) {
        map.panTo(alertInfo.location);
        map.setZoom(14);
      }
      onRouteStatus(null);
      return;
    }

    if (!originPos || !destPos) return;

    let cancelled = false;

    const compute = async () => {
      onRouteStatus(null);
      try {
        const travelMode =
          selectedRouteMode === 'multimodal' ? 'TRANSIT' : 'DRIVING';
        const request = {
          origin: originPos,
          destination: destPos,
          travelMode,
          fields: ['path', 'distanceMeters', 'durationMillis', 'viewport', 'legs'],
        };

        const { routes } = await (
          routesLib.Route as unknown as {
            computeRoutes: (req: unknown) => Promise<{ routes?: unknown[] }>;
          }
        ).computeRoutes(request);

        if (cancelled) return;

        const primaryRoute = routes?.[0] as
          | {
              createPolylines?: () => google.maps.Polyline[];
              viewport?: google.maps.LatLngBounds;
            }
          | undefined;

        if (!primaryRoute || !primaryRoute.createPolylines) {
          onRouteStatus('Unable to load route data. Please check your network or API quota.');
          return;
        }

        const newPolylines = primaryRoute.createPolylines();
        const strokeColor =
          selectedRouteMode === 'multimodal' ? '#023047' : '#FB8500';
        newPolylines.forEach((polyline) => {
          polyline.setOptions({
            strokeColor,
            strokeWeight: 6,
            strokeOpacity: 0.92,
          });
          polyline.setMap(map);
        });
        polylinesRef.current = newPolylines;

        if (primaryRoute.viewport) {
          map.fitBounds(primaryRoute.viewport, 64);
        }
      } catch (err) {
        if (cancelled) return;
        console.error('Error computing routes:', err);
        onRouteStatus(
          'Unable to load live route geometry. Check network or Routes API enablement.',
        );
      }
    };

    void compute();

    return () => {
      cancelled = true;
      polylinesRef.current.forEach((p) => p.setMap(null));
      polylinesRef.current = [];
    };
  }, [
    map,
    routesLib,
    activeTab,
    originPos,
    destPos,
    vanazPos,
    selectedRouteMode,
    roadAlerts,
    focusedAlertId,
    resolvedCache,
    onRouteStatus,
  ]);

  // Handle recenter & zoom-in buttons from parent overlay
  useEffect(() => {
    if (!map || recenterSignal === 0) return;
    if (originPos && destPos && activeTab === 'commute') {
      const bounds = new google.maps.LatLngBounds();
      bounds.extend(originPos);
      bounds.extend(destPos);
      map.fitBounds(bounds, 64);
    } else if (vanazPos && activeTab === 'autopod') {
      map.panTo(vanazPos);
      map.setZoom(14);
    } else {
      map.panTo({ lat: 18.5204, lng: 73.8567 });
      map.setZoom(12);
    }
    setOpenMarkerKey(null);
  }, [recenterSignal, map, originPos, destPos, vanazPos, activeTab]);

  useEffect(() => {
    if (!map || zoomInSignal === 0) return;
    const current = map.getZoom() ?? 12;
    map.setZoom(Math.min(18, current + 1));
  }, [zoomInSignal, map]);

  return (
    <>
      {/* Commute Markers */}
      {activeTab === 'commute' && originPos && (
        <InteractiveAdvancedMarker
          position={originPos}
          title={routePlan.from}
          subtitle={`Departure ${routePlan.recommendedLeaveAt} • Origin`}
          background="#023047"
          borderColor="#FFFFFF"
          glyphColor="#FFFFFF"
          glyphText="A"
          isOpen={openMarkerKey === 'origin'}
          onToggle={() =>
            setOpenMarkerKey((prev) => (prev === 'origin' ? null : 'origin'))
          }
          onClose={() => setOpenMarkerKey(null)}
        />
      )}

      {(activeTab === 'commute' || activeTab === 'autopod') && vanazPos && (
        <InteractiveAdvancedMarker
          position={vanazPos}
          title="Vanaz Gate 2 Interchange"
          subtitle="Pune Metro Aqua Line & Shared Auto-Pod Stand"
          background="#FFB703"
          borderColor="#023047"
          glyphColor="#023047"
          glyphText="V"
          isOpen={openMarkerKey === 'vanaz'}
          onToggle={() =>
            setOpenMarkerKey((prev) => (prev === 'vanaz' ? null : 'vanaz'))
          }
          onClose={() => setOpenMarkerKey(null)}
        />
      )}

      {(activeTab === 'commute' || activeTab === 'autopod') && destPos && (
        <InteractiveAdvancedMarker
          position={destPos}
          title={routePlan.to}
          subtitle={`${routePlan.multimodalDurationMins}m multimodal • ₹${routePlan.multimodalFare}`}
          background="#219EBC"
          borderColor="#023047"
          glyphColor="#FFFFFF"
          glyphText="B"
          isOpen={openMarkerKey === 'dest'}
          onToggle={() =>
            setOpenMarkerKey((prev) => (prev === 'dest' ? null : 'dest'))
          }
          onClose={() => setOpenMarkerKey(null)}
        />
      )}

      {/* Roadblock Markers */}
      {activeTab === 'roadblock' &&
        roadAlerts.map((alert) => {
          const resolved = resolvedCache[`alert:${alert.id}`];
          if (!resolved) return null;
          return (
            <InteractiveAdvancedMarker
              key={alert.id}
              position={resolved.location}
              title={alert.title}
              subtitle={`${alert.badgeText} • Detour: ${alert.detour}`}
              background="#FB8500"
              borderColor="#FFFFFF"
              glyphColor="#023047"
              glyphText="!"
              isOpen={
                openMarkerKey === alert.id || focusedAlertId === alert.id
              }
              onToggle={() => {
                onSelectAlert(alert.id);
                setOpenMarkerKey((prev) =>
                  prev === alert.id ? null : alert.id,
                );
              }}
              onClose={() => setOpenMarkerKey(null)}
            />
          );
        })}
    </>
  );
}

function LiveGoogleMapView({
  activeTab,
  routePlan,
  selectedRouteMode,
  roadAlerts,
  focusedAlertId,
  onSelectAlert,
  selectedLocations,
  showTraffic,
  showTransit,
  onRouteStatus,
  recenterSignal,
  zoomInSignal,
}: LiveMapContentProps) {
  const apiLoadingStatus = useApiLoadingStatus();

  if (
    apiLoadingStatus === APILoadingStatus.FAILED ||
    apiLoadingStatus === APILoadingStatus.AUTH_FAILURE
  ) {
    return (
      <div className="w-full h-full flex flex-col items-center justify-center bg-surface-container-high p-gutter-xl text-center">
        <span
          className="material-symbols-outlined text-headline-lg text-aqua mb-2"
          aria-hidden="true"
        >
          map
        </span>
        <p className="font-headline text-headline-sm text-primary">
          Unable to load Google Maps view
        </p>
        <p className="font-body text-body-sm text-on-surface-muted max-w-sm mt-1">
          Please verify your Google Maps Platform key, billing status, and enabled Maps JavaScript API.
        </p>
      </div>
    );
  }

  return (
    <GoogleMap
      mapId="DEMO_MAP_ID"
      defaultCenter={{ lat: 18.5204, lng: 73.8567 }}
      defaultZoom={12}
      gestureHandling="greedy"
      disableDefaultUI={true}
      internalUsageAttributionIds={['gmp_mcp_codeassist_v1_aistudio']}
      style={{ width: '100%', height: '100%' }}
    >
      <LiveMapContent
        activeTab={activeTab}
        routePlan={routePlan}
        selectedRouteMode={selectedRouteMode}
        roadAlerts={roadAlerts}
        focusedAlertId={focusedAlertId}
        onSelectAlert={onSelectAlert}
        selectedLocations={selectedLocations}
        showTraffic={showTraffic}
        showTransit={showTransit}
        onRouteStatus={onRouteStatus}
        recenterSignal={recenterSignal}
        zoomInSignal={zoomInSignal}
      />
    </GoogleMap>
  );
}

export function PuneMap({
  apiKeyPresent,
  activeTab,
  routePlan,
  selectedRouteMode,
  onSelectRouteMode,
  roadAlerts,
  focusedAlertId,
  onSelectAlert,
  onSwitchTab,
  autoPodFormingCount,
  selectedLocations,
}: PuneMapProps) {
  const [showTraffic, setShowTraffic] = useState(true);
  const [showTransit, setShowTransit] = useState(true);
  const [routeNotice, setRouteNotice] = useState<string | null>(null);
  const [recenterSignal, setRecenterSignal] = useState(0);
  const [zoomInSignal, setZoomInSignal] = useState(0);

  const primaryAlert = roadAlerts[0];
  const secondaryAlert = roadAlerts[1];
  const mobileHeightClass = activeTab === 'commute' ? 'h-52' : 'h-44';

  return (
    <section
      className={`col-span-12 lg:col-span-7 relative bg-surface-container-high lg:border-r border-outline-variant overflow-hidden ${mobileHeightClass} lg:h-auto lg:min-h-[calc(100vh-69px)] flex flex-col justify-between p-gutter-md lg:p-gutter-xl`}
    >
      {/* Live Interactive Google Map (CF2: explicit sized parent container) */}
      <div className="absolute inset-0 w-full h-full">
        {!apiKeyPresent ? (
          <div className="w-full h-full flex flex-col items-center justify-center bg-surface-container-high p-gutter-xl text-center">
            <span
              className="material-symbols-outlined text-headline-lg text-aqua mb-2"
              aria-hidden="true"
            >
              map
            </span>
            <p className="font-headline text-headline-sm text-primary">
              Google Maps API key not configured
            </p>
            <p className="font-body text-body-sm text-on-surface-muted max-w-sm mt-1">
              Add VITE_GOOGLE_MAPS_API_KEY to enable the interactive Pune map.
            </p>
          </div>
        ) : (
          <LiveGoogleMapView
            activeTab={activeTab}
            routePlan={routePlan}
            selectedRouteMode={selectedRouteMode}
            roadAlerts={roadAlerts}
            focusedAlertId={focusedAlertId}
            onSelectAlert={onSelectAlert}
            selectedLocations={selectedLocations}
            showTraffic={showTraffic}
            showTransit={showTransit}
            onRouteStatus={setRouteNotice}
            recenterSignal={recenterSignal}
            zoomInSignal={zoomInSignal}
          />
        )}
      </div>

      {/* Top Tappable Map Pills */}
      <div className="relative z-10 flex flex-wrap items-start justify-between gap-gutter-sm pointer-events-none">
        {activeTab === 'commute' && (
          <>
            <button
              type="button"
              onClick={() => onSwitchTab('roadblock')}
              className="pointer-events-auto inline-flex items-center gap-gutter-xs px-gutter-md py-gutter-xs lg:py-gutter-sm rounded-full bg-rose text-on-rose shadow-md font-label text-label-sm lg:text-label-md hover:brightness-95 transition-all cursor-pointer"
            >
              <span
                className="material-symbols-outlined text-body-sm lg:text-body-md"
                aria-hidden="true"
              >
                traffic
              </span>
              <span>
                {routePlan.chokePoint} • +{routePlan.directDelayMins}m
                <span className="hidden lg:inline"> delay</span>
              </span>
            </button>
            <button
              type="button"
              onClick={() => onSwitchTab('roadblock')}
              className="pointer-events-auto hidden sm:inline-flex items-center gap-gutter-xs px-gutter-md py-gutter-sm rounded-full bg-surface-container border border-outline text-primary shadow-md font-label text-label-md hover:bg-surface-container-high transition-colors cursor-pointer"
            >
              <span
                className="material-symbols-outlined text-body-md text-rose"
                aria-hidden="true"
              >
                construction
              </span>
              <span>Baner Metro Work</span>
            </button>
          </>
        )}

        {activeTab === 'autopod' && (
          <>
            <button
              type="button"
              onClick={() => setRecenterSignal((n) => n + 1)}
              className="pointer-events-auto inline-flex items-center gap-gutter-xs px-gutter-md py-gutter-xs lg:py-gutter-sm rounded-full bg-surface-container border border-outline text-primary shadow-md font-label text-label-sm lg:text-label-md cursor-pointer"
            >
              <span
                className="material-symbols-outlined text-body-sm lg:text-body-md text-aqua"
                aria-hidden="true"
              >
                electric_rickshaw
              </span>
              <span>
                Vanaz Gate 2 Auto Stand
                <span className="hidden lg:inline">
                  {' '}
                  • {autoPodFormingCount} Rides Forming
                </span>
              </span>
            </button>
            <button
              type="button"
              onClick={() => onSwitchTab('roadblock')}
              className="pointer-events-auto hidden sm:inline-flex items-center gap-gutter-xs px-gutter-md py-gutter-sm rounded-full bg-rose text-on-rose shadow-md font-label text-label-md cursor-pointer"
            >
              <span>
                {routePlan.chokePoint} • +{routePlan.directDelayMins}m delay
              </span>
            </button>
          </>
        )}

        {activeTab === 'roadblock' && (
          <>
            <button
              type="button"
              onClick={() => {
                if (primaryAlert) {
                  onSelectAlert(primaryAlert.id);
                }
              }}
              className="pointer-events-auto inline-flex items-center gap-gutter-xs px-gutter-md py-gutter-xs lg:py-gutter-sm rounded-full bg-rose text-on-rose shadow-md font-label text-label-sm lg:text-label-md cursor-pointer"
            >
              <span
                className="material-symbols-outlined text-body-sm lg:text-body-md"
                aria-hidden="true"
              >
                construction
              </span>
              <span>
                {primaryAlert
                  ? `${primaryAlert.title.split(' near ')[0]} • +${primaryAlert.delayMins}m`
                  : 'Baner Metro Work • +18m'}
              </span>
            </button>
            {secondaryAlert && (
              <button
                type="button"
                onClick={() => onSelectAlert(secondaryAlert.id)}
                className="pointer-events-auto hidden sm:inline-flex items-center gap-gutter-xs px-gutter-md py-gutter-sm rounded-full bg-rose text-on-rose shadow-md font-label text-label-md cursor-pointer"
              >
                <span>
                  {secondaryAlert.title.replace(' Flyover', '')} • +
                  {secondaryAlert.delayMins}m
                </span>
              </button>
            )}
          </>
        )}
      </div>

      {/* Standard Error Callout if Routes API is unavailable */}
      {routeNotice && (
        <div className="relative z-10 self-start max-w-md bg-surface-container/95 backdrop-blur-md border border-outline rounded-lg px-gutter-md py-gutter-xs shadow-md flex items-center justify-between gap-gutter-sm">
          <p className="font-body text-body-sm text-primary">{routeNotice}</p>
          <button
            type="button"
            onClick={() => setRouteNotice(null)}
            aria-label="Dismiss route message"
            className="text-on-surface-muted hover:text-primary p-1 cursor-pointer"
          >
            <span className="material-symbols-outlined text-body-sm" aria-hidden="true">
              close
            </span>
          </button>
        </div>
      )}

      {/* Bottom Legend + Layer Toggles + Recenter/Zoom Controls */}
      <div className="relative z-10 hidden lg:flex flex-wrap items-end justify-between gap-gutter-md pointer-events-none">
        <div className="pointer-events-auto bg-surface-container/95 backdrop-blur-md border border-outline-variant rounded-lg px-gutter-lg py-gutter-md shadow-md flex flex-wrap items-center gap-gutter-lg">
          {activeTab === 'commute' && (
            <>
              <button
                type="button"
                onClick={() => onSelectRouteMode('multimodal')}
                className={`flex items-center gap-gutter-xs cursor-pointer ${
                  selectedRouteMode === 'multimodal'
                    ? 'opacity-100'
                    : 'opacity-65 hover:opacity-100'
                }`}
              >
                <span className="w-5 h-1.5 rounded-full bg-primary inline-block" />
                <span className="font-label text-label-sm text-primary tabular-nums">
                  Best Route ({routePlan.multimodalDurationMins}m)
                </span>
              </button>
              <button
                type="button"
                onClick={() => setShowTransit((prev) => !prev)}
                className={`flex items-center gap-gutter-xs cursor-pointer ${
                  showTransit ? 'opacity-100' : 'opacity-50'
                }`}
              >
                <span className="w-5 h-1.5 rounded-full bg-aqua inline-block" />
                <span className="font-label text-label-sm text-primary">
                  Pune Metro Aqua Line
                </span>
              </button>
              <button
                type="button"
                onClick={() => onSelectRouteMode('direct')}
                className={`flex items-center gap-gutter-xs cursor-pointer ${
                  selectedRouteMode === 'direct'
                    ? 'opacity-100'
                    : 'opacity-75 hover:opacity-100'
                }`}
              >
                <span className="w-5 h-1 border-t-2 border-dashed border-rose inline-block" />
                <span className="font-label text-label-sm text-on-surface-muted tabular-nums">
                  Direct Road ({routePlan.directDurationMins}m)
                </span>
              </button>
            </>
          )}

          {activeTab === 'autopod' && (
            <>
              <div className="flex items-center gap-gutter-xs">
                <span className="w-4 h-1.5 rounded-full bg-primary inline-block" />
                <span className="font-label text-label-sm text-primary">
                  Shared Auto Route
                </span>
              </div>
              <button
                type="button"
                onClick={() => setShowTransit((prev) => !prev)}
                className={`flex items-center gap-gutter-xs cursor-pointer ${
                  showTransit ? 'opacity-100' : 'opacity-50'
                }`}
              >
                <span className="w-4 h-1.5 rounded-full bg-aqua inline-block" />
                <span className="font-label text-label-sm text-primary">
                  Aqua Line
                </span>
              </button>
            </>
          )}

          {activeTab === 'roadblock' && (
            <>
              <div className="flex items-center gap-gutter-xs">
                <span className="w-3 h-3 rounded-full bg-rose inline-block" />
                <span className="font-label text-label-sm text-primary">
                  Metro Line 3 Barricade
                </span>
              </div>
              <div className="flex items-center gap-gutter-xs">
                <span className="w-5 h-1 border-t-2 border-dashed border-primary inline-block" />
                <span className="font-label text-label-sm text-primary">
                  Recommended Detour
                </span>
              </div>
            </>
          )}
        </div>

        <div className="pointer-events-auto flex items-center gap-gutter-xs">
          <button
            type="button"
            onClick={() => setShowTraffic((prev) => !prev)}
            aria-pressed={showTraffic}
            aria-label="Toggle live traffic layer"
            title={showTraffic ? 'Hide live traffic' : 'Show live traffic'}
            className={`w-10 h-10 rounded-full border shadow-md flex items-center justify-center transition-colors cursor-pointer ${
              showTraffic
                ? 'bg-primary text-on-primary border-primary'
                : 'bg-surface-container text-primary border-outline-variant hover:bg-surface-container-high'
            }`}
          >
            <span className="material-symbols-outlined text-body-md" aria-hidden="true">
              traffic
            </span>
          </button>
          <button
            type="button"
            onClick={() => setZoomInSignal((n) => n + 1)}
            aria-label="Zoom in map"
            className="w-10 h-10 rounded-full bg-surface-container border border-outline-variant shadow-md flex items-center justify-center text-primary hover:bg-surface-container-high transition-colors cursor-pointer"
          >
            <span className="material-symbols-outlined text-body-md" aria-hidden="true">
              add
            </span>
          </button>
          <button
            type="button"
            onClick={() => setRecenterSignal((n) => n + 1)}
            aria-label="Recenter map"
            className="w-10 h-10 rounded-full bg-surface-container border border-outline-variant shadow-md flex items-center justify-center text-primary hover:bg-surface-container-high transition-colors cursor-pointer"
          >
            <span className="material-symbols-outlined text-body-md" aria-hidden="true">
              my_location
            </span>
          </button>
        </div>
      </div>
    </section>
  );
}
