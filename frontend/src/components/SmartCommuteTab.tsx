import { useEffect, useRef, useState } from 'react';
import { useMapsLibrary } from '@vis.gl/react-google-maps';
import TimepickerUI from '../../../timepicker-ui-main/timepicker-ui-main/dist/index.js';
import '../../../timepicker-ui-main/timepicker-ui-main/dist/css/index.css';
import { ALL_LOCATIONS } from '../data/puneLocations';
import { buildRoutePlan } from '../data/puneTransitData';
import {
  CrowdLevel,
  RoutePlan,
  SelectedRouteMode,
} from '../types/commute';
import {
  mapCrowdLevelToBackend,
  punesyncApi,
  apiCallWithFallback,
} from '../api/punesyncApi';

interface SmartCommuteTabProps {
  apiKeyPresent: boolean;
  fromInput: string;
  toInput: string;
  leaveAtInput: string;
  onChangeFrom: (val: string) => void;
  onChangeTo: (val: string) => void;
  onChangeLeaveAt: (val: string) => void;
  onSelectFromLocation: (loc?: google.maps.LatLngLiteral) => void;
  onSelectToLocation: (loc?: google.maps.LatLngLiteral) => void;
  onReverseRoute: () => void;
  onFindRoute: () => void;
  routePlan: RoutePlan;
  routePlanLoading?: boolean;
  onCompleteTrip?: () => void;
  selectedRouteMode: SelectedRouteMode;
  onSelectRouteMode: (mode: SelectedRouteMode) => void;
  crowdLevel: CrowdLevel;
  onSelectCrowdLevel: (level: CrowdLevel) => void;
  onOpenAutoPodTab: () => void;
  allLocations: { name: string; lat: number; lng: number; type: string }[];
}

interface PlaceAutocompleteFieldProps {
  id: string;
  label: string;
  value: string;
  locations: { name: string; lat: number; lng: number; type: string }[];
  apiKeyPresent: boolean;
  onChange: (val: string) => void;
  onSelectPlaceLocation: (loc?: google.maps.LatLngLiteral) => void;
}

function PlacesAutocompleteSuggestions({
  input,
  onSelectSuggestion,
}: {
  input: string;
  onSelectSuggestion: (
    text: string,
    loc?: google.maps.LatLngLiteral,
  ) => void;
}) {
  const placesLib = useMapsLibrary('places');
  const sessionTokenRef = useRef<google.maps.places.AutocompleteSessionToken | null>(null);
  const [suggestions, setSuggestions] = useState<
    google.maps.places.AutocompleteSuggestion[]
  >([]);

  useEffect(() => {
    if (!placesLib || input.trim().length < 2) {
      setSuggestions([]);
      return;
    }

    if (!sessionTokenRef.current) {
      sessionTokenRef.current = new placesLib.AutocompleteSessionToken();
    }

    let cancelled = false;
    const timer = setTimeout(async () => {
      try {
        const request: google.maps.places.AutocompleteRequest = {
          input: input.trim(),
          sessionToken: sessionTokenRef.current ?? undefined,
          includedRegionCodes: ['in'],
          locationBias: {
            center: { lat: 18.5204, lng: 73.8567 },
            radius: 30000,
          },
        };
        const { suggestions: results } =
          await placesLib.AutocompleteSuggestion.fetchAutocompleteSuggestions(
            request,
          );
        if (!cancelled) {
          setSuggestions(results.slice(0, 4));
        }
      } catch (err) {
        if (!cancelled) {
          console.error('AutocompleteSuggestion failed:', err);
          setSuggestions([]);
        }
      }
    }, 220);

    return () => {
      cancelled = true;
      clearTimeout(timer);
    };
  }, [placesLib, input]);

  if (suggestions.length === 0) return null;

  const handlePick = async (
    suggestion: google.maps.places.AutocompleteSuggestion,
  ) => {
    const prediction = suggestion.placePrediction;
    if (!prediction) return;
    const textLabel = prediction.text?.text || input;
    try {
      const place = prediction.toPlace();
      await place.fetchFields({ fields: ['location', 'displayName'] });
      sessionTokenRef.current = null;
      const loc = place.location
        ? { lat: place.location.lat(), lng: place.location.lng() }
        : undefined;
      onSelectSuggestion(place.displayName || textLabel, loc);
    } catch (err) {
      console.error('Place.fetchFields failed:', err);
      onSelectSuggestion(textLabel, undefined);
    }
  };

  return (
    <div className="absolute left-0 right-0 top-full mt-1 z-30 bg-surface-container border border-outline rounded-md shadow-lg overflow-hidden">
      {suggestions.map((s, idx) => {
        const text = s.placePrediction?.text?.text;
        if (!text) return null;
        return (
          <button
            key={`${text}-${idx}`}
            type="button"
            onMouseDown={(e) => {
              e.preventDefault();
              void handlePick(s);
            }}
            className="w-full text-left px-gutter-sm py-gutter-xs text-body-sm text-primary hover:bg-surface-container-high border-b last:border-b-0 border-outline-variant truncate cursor-pointer"
          >
            {text}
          </button>
        );
      })}
    </div>
  );
}

function PlaceInputField({
  id,
  label,
  value,
  locations,
  apiKeyPresent,
  onChange,
  onSelectPlaceLocation,
}: PlaceAutocompleteFieldProps) {
  const [focused, setFocused] = useState(false);
  const [showDropdown, setShowDropdown] = useState(false);

  return (
    <div className="relative">
      <label
        htmlFor={id}
        className="hidden lg:block font-label text-label-sm text-on-surface-muted mb-gutter-xs"
      >
        {label}
      </label>
      <div className="relative w-full">
        <input
          id={id}
          type="text"
          aria-label={label}
          value={value}
          onFocus={() => {
            setFocused(true);
            setShowDropdown(true);
          }}
          onBlur={() => setTimeout(() => setFocused(false), 180)}
          onChange={(e) => {
            onChange(e.target.value);
            onSelectPlaceLocation(undefined);
          }}
          className="w-full rounded-md bg-surface-container lg:bg-surface border border-outline text-primary font-body text-body-sm lg:text-body-md px-gutter-sm lg:px-gutter-md py-gutter-xs lg:py-gutter-sm focus:border-aqua focus:outline-none cursor-pointer"
          readOnly
          onClick={() => setShowDropdown(true)}
        />
        {showDropdown && (
          <div className="absolute left-0 right-0 top-full mt-1 z-30 bg-surface-container border border-outline rounded-md shadow-lg overflow-hidden max-h-60 overflow-y-auto">
            {locations
              .filter(
                (loc) =>
                  !value ||
                  loc.name.toLowerCase().includes(value.toLowerCase()),
              )
              .map((loc) => (
                <button
                  key={loc.name}
                  type="button"
                  onMouseDown={(e) => {
                    e.preventDefault();
                    onChange(loc.name);
                    onSelectPlaceLocation({ lat: loc.lat, lng: loc.lng });
                    setShowDropdown(false);
                  }}
                  className="w-full text-left px-gutter-sm py-gutter-xs text-body-sm text-primary hover:bg-surface-container-high border-b last:border-b-0 border-outline-variant truncate cursor-pointer"
                >
                  {loc.name}
                  <span className="text-on-surface-muted text-body-xs ml-2">
                    ({loc.type})
                  </span>
                </button>
              ))}
          </div>
        )}

        {apiKeyPresent && focused && (
          <PlacesAutocompleteSuggestions
            input={value}
            onSelectSuggestion={(text, loc) => {
              onChange(text);
              onSelectPlaceLocation(loc);
              setFocused(false);
              setShowDropdown(false);
            }}
          />
        )}
      </div>
    </div>
  );
}

export function SmartCommuteTab({
  apiKeyPresent,
  fromInput,
  toInput,
  leaveAtInput,
  onChangeFrom,
  onChangeTo,
  onChangeLeaveAt,
  onSelectFromLocation,
  onSelectToLocation,
  onReverseRoute,
  onFindRoute,
  routePlan,
  routePlanLoading,
  onCompleteTrip,
  selectedRouteMode,
  onSelectRouteMode,
  crowdLevel,
  onSelectCrowdLevel,
  onOpenAutoPodTab,
  allLocations,
}: SmartCommuteTabProps) {
  const [routeSearchedFlash, setRouteSearchedFlash] = useState(false);
  const [crowdSubmitting, setCrowdSubmitting] = useState(false);
  const [tripCompleted, setTripCompleted] = useState(false);
  const timePickerRef = useRef<HTMLInputElement | null>(null);

  const handleSubmit = async (e: React.FormEvent) => {
    e.preventDefault();
    onFindRoute();
    setRouteSearchedFlash(true);
    setTimeout(() => setRouteSearchedFlash(false), 1200);
  };

  const handleCrowdFeedback = async (level: CrowdLevel) => {
    setCrowdSubmitting(true);
    try {
      await punesyncApi.postPulse({
        route_number: '115P',
        stop_name: 'Vanaz Gate 2',
        crowd_state: mapCrowdLevelToBackend(level),
        reported_by: 'rider_ping',
      });
    } catch {
      // offline fallback handled by api layer
    } finally {
      setCrowdSubmitting(false);
    }
    onSelectCrowdLevel(level);
    // Re-fetch plan so backend auto-switches to Auto-Pod when packed
    void onFindRoute();
  };

  const handleCompleteTrip = async () => {
    if (onCompleteTrip) {
      await onCompleteTrip();
      setTripCompleted(true);
      setTimeout(() => setTripCompleted(false), 3000);
    }
  };

  // TimepickerUI integration
  useEffect(() => {
    const el = timePickerRef.current;
    if (!el) return;

    const timepicker = new TimepickerUI(el, {
      clock: { type: '12h', incrementMinutes: 5, showSeconds: false },
      behavior: { id: 'commute-leave-at-tp' },
      callbacks: {
        onConfirm: (data) => {
          const hour = data.hour || '00';
          const minutes = data.minutes || '00';
          const type = data.type || 'AM';
          const formatted = `${hour.padStart(2, '0')}:${minutes} ${type}`;
          onChangeLeaveAt(formatted);
        },
      },
    });

    timepicker.create();

    el.value = leaveAtInput;

    return () => {
      timepicker.destroy();
    };
  }, [leaveAtInput, onChangeLeaveAt]);

  const savedFare = Math.max(0, routePlan.directFare - routePlan.multimodalFare);
  const savedMins = Math.max(
    0,
    routePlan.directDurationMins - routePlan.multimodalDurationMins,
  );

  return (
    <div className="flex flex-col gap-gutter-md lg:gap-gutter-lg">
      {/* From -> To Search Card */}
      <form
        onSubmit={handleSubmit}
        className="bg-surface lg:bg-surface-container rounded-lg p-gutter-md lg:p-gutter-xl shadow-sm border border-outline-variant flex flex-col gap-gutter-sm lg:gap-gutter-md"
      >
        <div className="grid grid-cols-2 lg:grid-cols-2 gap-gutter-xs lg:gap-gutter-md">
          <PlaceInputField
            id="commute-from"
            label="From"
            value={fromInput}
            locations={allLocations}
            apiKeyPresent={apiKeyPresent}
            onChange={onChangeFrom}
            onSelectPlaceLocation={onSelectFromLocation}
          />
          <button
            type="button"
            onClick={onReverseRoute}
            aria-label="Reverse From and To"
            className="w-full rounded-md bg-surface-container border border-outline text-primary font-label text-label-sm lg:text-label-md px-gutter-sm lg:px-gutter-md py-gutter-xs lg:py-gutter-sm focus:border-aqua focus:outline-none transition-colors hover:bg-surface-container-high cursor-pointer"
          >
            <span className="material-symbols-outlined text-body-md lg:text-headline-md" aria-hidden="true">
              swap_horiz
            </span>
          </button>
          <PlaceInputField
            id="commute-to"
            label="To"
            value={toInput}
            locations={allLocations}
            apiKeyPresent={apiKeyPresent}
            onChange={onChangeTo}
            onSelectPlaceLocation={onSelectToLocation}
          />
        </div>

        <div className="flex lg:grid lg:grid-cols-3 items-end gap-gutter-xs lg:gap-gutter-md">
          <div className="w-24 lg:w-auto shrink-0">
            <label
              htmlFor="commute-leave-at"
              className="hidden lg:block font-label text-label-sm text-on-surface-muted mb-gutter-xs"
            >
              Leave at
            </label>
            <input
              id="commute-leave-at"
              ref={timePickerRef}
              type="text"
              aria-label="Leave at"
              readOnly
              value={leaveAtInput}
              className="w-full rounded-md bg-surface-container lg:bg-surface border border-outline text-primary font-mono text-mono-sm lg:text-mono-md tabular-nums px-gutter-sm lg:px-gutter-md py-gutter-xs lg:py-gutter-sm focus:border-aqua focus:outline-none cursor-pointer"
            />
          </div>
          <button
            type="submit"
            className="flex-1 lg:col-span-2 inline-flex items-center justify-center gap-gutter-sm px-gutter-md lg:px-gutter-lg py-gutter-xs lg:py-gutter-sm rounded-md bg-primary text-on-primary font-label text-label-md lg:text-label-lg hover:bg-aqua hover:text-on-aqua transition-colors duration-150 shadow-sm cursor-pointer whitespace-nowrap"
          >
            <span
              className="material-symbols-outlined text-body-md hidden lg:inline-block"
              aria-hidden="true"
            >
              search
            </span>
            <span>{routeSearchedFlash ? 'Route Updated' : 'Find Best Route'}</span>
          </button>
        </div>
      </form>

      {/* Loading skeleton while fetching from backend */}
      {routePlanLoading && (
        <div className="bg-surface lg:bg-surface-container rounded-lg p-gutter-md lg:p-gutter-xl shadow-sm border border-outline-variant flex flex-col gap-gutter-sm lg:gap-gutter-md animate-pulse">
          <div className="h-4 bg-surface-container-high rounded w-3/4" />
          <div className="h-4 bg-surface-container-high rounded w-1/2 mt-gutter-xs" />
          <div className="h-32 bg-surface-container-high rounded flex-1 mt-gutter-md" />
          <div className="h-4 bg-surface-container-high rounded w-2/3 mt-gutter-xs" />
        </div>
      )}

      {!routePlanLoading && (
        <>
          {/* Smart Tip Banner (Soft Sky Blue + Selective Yellow Icon) */}
          <div className="bg-aqua-container border border-outline rounded-lg p-gutter-md lg:p-gutter-lg flex items-center gap-gutter-sm lg:gap-gutter-md">
        <div className="w-8 h-8 lg:w-10 lg:h-10 rounded-full bg-amber flex items-center justify-center text-on-amber shrink-0">
          <span
            className="material-symbols-outlined text-body-md lg:text-headline-md"
            aria-hidden="true"
          >
            lightbulb
          </span>
        </div>
        <p className="font-body text-body-sm lg:text-body-md text-primary text-pretty">
          {routePlan.smartTip}
        </p>
      </div>

      {/* Route Choice Cards */}
      <div className="grid grid-cols-2 gap-gutter-sm lg:gap-gutter-md items-stretch">
        <button
          type="button"
          onClick={() => onSelectRouteMode('multimodal')}
          className={`text-left bg-surface-container rounded-lg p-gutter-md lg:p-gutter-lg shadow-sm flex flex-col justify-between gap-gutter-xs lg:gap-gutter-sm transition-colors cursor-pointer ${
            selectedRouteMode === 'multimodal'
              ? 'border-2 border-primary'
              : 'border border-outline-variant hover:border-outline'
          }`}
        >
          <div className="flex flex-col gap-gutter-xs">
            <span className="font-label text-label-sm lg:text-label-md text-primary">
              <span className="lg:hidden">Best Plan</span>
              <span className="hidden lg:inline">Best Multimodal Plan</span>
            </span>
            <p className="font-mono text-mono-md lg:text-mono-lg text-primary tabular-nums">
              {routePlan.multimodalDurationMins} mins • ₹{routePlan.multimodalFare}
            </p>
          </div>
          <span className="self-start px-gutter-sm py-gutter-xs rounded-full bg-amber text-on-amber font-label text-label-sm tabular-nums">
            Saves ₹{savedFare}
            <span className="hidden lg:inline"> • {savedMins}m faster</span>
          </span>
        </button>

        <button
          type="button"
          onClick={() => onSelectRouteMode('direct')}
          className={`text-left bg-surface-container rounded-lg p-gutter-md lg:p-gutter-lg shadow-sm flex flex-col justify-between gap-gutter-xs lg:gap-gutter-sm transition-colors cursor-pointer ${
            selectedRouteMode === 'direct'
              ? 'border-2 border-rose'
              : 'border border-outline-variant hover:border-outline'
          }`}
        >
          <div className="flex flex-col gap-gutter-xs">
            <span className="font-label text-label-sm lg:text-label-md text-on-surface-muted">
              <span className="lg:hidden">Direct Cab</span>
              <span className="hidden lg:inline">Direct Cab / Bike</span>
            </span>
            <p className="font-mono text-mono-md lg:text-mono-lg text-on-surface-muted tabular-nums">
              {routePlan.directDurationMins} mins • ₹{routePlan.directFare}
            </p>
          </div>
          <span className="inline-flex items-center gap-gutter-xs px-gutter-sm py-gutter-xs rounded-full bg-rose-container text-on-rose-container font-label text-label-sm self-start tabular-nums">
            +{routePlan.directDelayMins}m
            <span className="hidden lg:inline">
              {' '}
              {routePlan.chokePoint.split(' ')[0]}
            </span>{' '}
            delay
          </span>
        </button>
      </div>

      {/* Step-by-Step Journey Timeline */}
      {selectedRouteMode === 'multimodal' ? (
        <div className="bg-surface lg:bg-surface-container rounded-lg p-gutter-md lg:p-gutter-xl border border-outline-variant shadow-sm flex flex-col gap-gutter-sm lg:gap-gutter-lg">
          <h2 className="hidden lg:block font-headline text-headline-sm text-primary">
            Your Step-by-Step Journey
          </h2>

          {routePlan.legs.map((leg, idx) => {
            const isLast = idx === routePlan.legs.length - 1;
            const iconWrapClass =
              leg.mode === 'metro'
                ? 'bg-aqua text-on-aqua'
                : leg.mode === 'bus' || leg.mode === 'autopod'
                  ? 'bg-primary text-on-primary'
                  : 'bg-surface-container-high border border-outline text-primary';

            return (
              <div key={leg.id} className="flex gap-gutter-sm lg:gap-gutter-md">
                {/* Timeline node column (Desktop) */}
                <div className="hidden lg:flex flex-col items-center">
                  <span
                    className={`w-9 h-9 rounded-full flex items-center justify-center ${iconWrapClass}`}
                  >
                    <span className="material-symbols-outlined text-body-md" aria-hidden="true">
                      {leg.icon}
                    </span>
                  </span>
                  {!isLast && <span className="w-0.5 flex-1 bg-outline-variant my-gutter-xs" />}
                </div>

                <div
                  className={`flex-1 flex flex-col gap-gutter-xs lg:gap-gutter-sm ${
                    !isLast
                      ? 'pb-gutter-xs lg:pb-gutter-sm border-b border-outline-variant lg:border-b-0'
                      : ''
                  }`}
                >
                  <div className="flex items-center justify-between gap-gutter-sm">
                    <span className="font-body lg:font-headline text-body-sm lg:text-headline-sm text-primary font-semibold lg:font-bold">
                      {leg.title}
                    </span>
                    <span className="font-mono text-mono-sm lg:text-mono-md text-primary tabular-nums shrink-0">
                      {leg.time}
                    </span>
                  </div>

                  <p className="font-body text-body-sm text-on-surface-muted">{leg.meta}</p>

                  {/* Friendly 1-Tap Crowd Feedback Buttons on Last Leg */}
                  {leg.supportsCrowdFeedback && (
                    <div className="flex flex-wrap items-center gap-gutter-xs pt-1">
                      <span className="hidden lg:inline font-label text-label-sm text-on-surface-muted mr-gutter-xs">
                        How crowded is the bus?
                      </span>
                      <button
                        type="button"
                        onClick={() => handleCrowdFeedback('free')}
                        aria-pressed={crowdLevel === 'free'}
                        disabled={crowdSubmitting}
                        className={`flex-1 lg:flex-initial px-gutter-md py-gutter-xs rounded-full font-label text-label-sm transition-all cursor-pointer whitespace-nowrap ${
                          crowdLevel === 'free'
                            ? 'bg-amber text-on-amber ring-2 ring-primary/20'
                            : 'bg-amber/80 text-on-amber hover:bg-amber'
                        }`}
                      >
                        Seats Free
                      </button>
                      <button
                        type="button"
                        onClick={() => handleCrowdFeedback('standing')}
                        aria-pressed={crowdLevel === 'standing'}
                        disabled={crowdSubmitting}
                        className={`flex-1 lg:flex-initial px-gutter-md py-gutter-xs rounded-full border border-amber font-label text-label-sm transition-all cursor-pointer whitespace-nowrap ${
                          crowdLevel === 'standing'
                            ? 'bg-amber text-on-amber ring-2 ring-primary/20'
                            : 'bg-amber-container text-on-amber-container hover:bg-amber/30'
                        }`}
                      >
                        Standing
                      </button>
                      <button
                        type="button"
                        onClick={() => handleCrowdFeedback('full')}
                        aria-pressed={crowdLevel === 'full'}
                        disabled={crowdSubmitting}
                        className={`flex-1 lg:flex-initial px-gutter-md py-gutter-xs rounded-full border border-rose font-label text-label-sm transition-all cursor-pointer whitespace-nowrap ${
                          crowdLevel === 'full'
                            ? 'bg-rose text-on-rose ring-2 ring-primary/20'
                            : 'bg-rose-container text-on-rose-container hover:bg-rose/20'
                        }`}
                      >
                        Full
                      </button>
                    </div>
                  )}

                  {/* Friendly Selective Yellow Notice (when Full is tapped) */}
                  {leg.supportsCrowdFeedback && crowdLevel === 'full' && (
                    <div className="p-gutter-md rounded-md bg-amber-container border border-amber flex flex-wrap items-center justify-between gap-gutter-sm mt-1">
                      <div className="flex items-center gap-gutter-sm flex-1 min-w-0">
                        <span
                          className="material-symbols-outlined text-on-amber text-headline-md shrink-0"
                          aria-hidden="true"
                        >
                          electric_rickshaw
                        </span>
                        <p className="font-body text-body-sm text-primary">
                          Bus is full — switched you to a{' '}
                          <strong>Shared Auto-Pod (₹30)</strong> at Vanaz Gate 2.
                        </p>
                      </div>
                      <button
                        type="button"
                        onClick={onOpenAutoPodTab}
                        className="px-gutter-md py-gutter-xs rounded-md bg-primary text-on-primary font-label text-label-sm hover:bg-aqua hover:text-on-aqua transition-colors cursor-pointer whitespace-nowrap"
                      >
                        Open Auto-Pod
                      </button>
                    </div>
                  )}
                </div>
              </div>
            );
          })}
        </div>
      ) : (
        <div className="bg-surface-container rounded-lg p-gutter-lg lg:p-gutter-xl border border-outline-variant shadow-sm flex flex-col gap-gutter-md">
          <div className="flex items-center justify-between gap-gutter-sm">
            <h2 className="font-headline text-headline-sm text-primary">
              Direct Road Breakdown ({routePlan.directDurationMins} mins)
            </h2>
            <span className="font-mono text-mono-md text-on-rose-container tabular-nums">
              ₹{routePlan.directFare}
            </span>
          </div>
          <p className="font-body text-body-sm text-on-surface-muted">
            Direct cab/auto via Paud Rd → University Chowk → {routePlan.chokePoint} encounters{' '}
            <strong className="text-primary">+{routePlan.directDelayMins}m congestion</strong>.
          </p>
          <button
            type="button"
            onClick={() => onSelectRouteMode('multimodal')}
            className="self-start px-gutter-md py-gutter-xs rounded-md bg-aqua-container border border-outline text-primary font-label text-label-sm hover:bg-aqua hover:text-on-aqua transition-colors cursor-pointer"
          >
            Switch back to Best Multimodal Plan (Save ₹{savedFare})
          </button>
        </div>
      )}

      {/* Complete Trip & Log Feedback action */}
      {onCompleteTrip && (
        <div className="bg-primary text-on-primary rounded-lg p-gutter-md lg:p-gutter-xl shadow-sm flex flex-col gap-gutter-sm lg:gap-gutter-md">
          <div className="flex items-center justify-between gap-gutter-sm">
            <div>
              <h3 className="font-headline text-headline-sm text-on-primary">Trip Active</h3>
              <p className="font-body text-body-sm text-primary-container">
                Log your completed trip to feed the auto-learning ML loop.
              </p>
            </div>
            <button
              type="button"
              onClick={handleCompleteTrip}
              disabled={tripCompleted}
              className={`px-gutter-md py-gutter-xs rounded-md font-label text-label-sm transition-colors cursor-pointer ${
                tripCompleted
                  ? 'bg-primary-container text-on-primary-container'
                  : 'bg-aqua text-on-aqua hover:bg-primary hover:text-on-aqua'
              }`}
            >
              {tripCompleted ? 'Feedback Logged ✓' : 'Complete Trip & Log Feedback'}
            </button>
          </div>
        </div>
      )}
    </>
  )}
    </div>
  );
}
