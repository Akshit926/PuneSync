import { useEffect, useState } from 'react';
import { AutoPodRide } from '../types/commute';
import {
  mapAutoPodToRide,
  punesyncApi,
  apiCallWithFallback,
} from '../api/punesyncApi';

interface AutoPodTabProps {
  pods: AutoPodRide[];
  selectedRideId: string;
  onSelectRide: (rideId: string) => void;
  womenOnly: boolean;
  onToggleWomenOnly: () => void;
  verifiedOnly: boolean;
  onToggleVerifiedOnly: () => void;
  reservedRideIds: string[];
  onToggleReserve: (rideId: string) => void;
  onMatchPod: (
    metroStation: string,
    destinationCluster: string,
    womenOnly: boolean,
    verifiedOnly: boolean,
  ) => Promise<void>;
  onSimulateJoin: (podId: string) => Promise<void>;
  isLoading: boolean;
}

export function AutoPodTab({
  pods,
  selectedRideId,
  onSelectRide,
  womenOnly,
  onToggleWomenOnly,
  verifiedOnly,
  onToggleVerifiedOnly,
  reservedRideIds,
  onToggleReserve,
  onMatchPod,
  onSimulateJoin,
  isLoading,
}: AutoPodTabProps) {
  const [qrExpanded, setQrExpanded] = useState(false);
  const [matching, setMatching] = useState(false);

  const visibleRides = pods.filter((ride) => (womenOnly ? ride.womenOnly : true));
  const activeRide =
    visibleRides.find((r) => r.id === selectedRideId) || visibleRides[0] || pods[0] || null;

  if (!activeRide) {
    return (
      <div className="flex flex-col items-center justify-center py-gutter-xl text-center">
        <p className="font-body text-body-sm text-on-surface-muted">
          No auto-pods available
        </p>
      </div>
    );
  }

  const isReserved = reservedRideIds.includes(activeRide.id);
  const displayedRiders = verifiedOnly
    ? activeRide.riders.filter((r) => r.verified)
    : activeRide.riders;
  const filledCount = displayedRiders.length + (isReserved ? 1 : 0);
  const seatsLeft = Math.max(0, activeRide.maxSeats - filledCount);

  const handleReserve = async () => {
    if (isReserved) {
      onToggleReserve(activeRide.id);
      return;
    }
    setMatching(true);
    try {
      await onMatchPod(
        activeRide.station,
        activeRide.destination,
        womenOnly,
        verifiedOnly,
      );
      onToggleReserve(activeRide.id);
    } catch {
      // offline fallback handled by api layer
      onToggleReserve(activeRide.id);
    } finally {
      setMatching(false);
    }
  };

  const handleSimulateJoin = async () => {
    if (!activeRide) return;
    await onSimulateJoin(activeRide.id);
  };

  if (isLoading) {
    return (
      <div className="flex flex-col gap-gutter-md lg:gap-gutter-lg">
        <div className="bg-surface lg:bg-surface-container rounded-lg p-gutter-md lg:p-gutter-xl border border-outline-variant shadow-sm flex flex-col gap-gutter-sm lg:gap-gutter-md animate-pulse">
          <div className="h-4 bg-surface-container-high rounded w-3/4" />
          <div className="h-4 bg-surface-container-high rounded w-1/2 mt-gutter-xs" />
          <div className="h-32 bg-surface-container-high rounded flex-1 mt-gutter-md" />
        </div>
      </div>
    );
  }

  return (
    <div className="flex flex-col gap-gutter-md lg:gap-gutter-lg">
      {/* Preferences & Station Card */}
      <div className="bg-surface lg:bg-surface-container rounded-lg p-gutter-md lg:p-gutter-xl border border-outline-variant shadow-sm flex flex-col gap-gutter-sm lg:gap-gutter-md">
        <div className="hidden lg:flex items-center justify-between">
          <div>
            <h2 className="font-headline text-headline-sm text-primary">
              {activeRide.station} → {activeRide.destination}
            </h2>
            <p className="font-body text-body-sm text-on-surface-muted">
              Pickup around {activeRide.pickupTime} • Zero solo refusal
            </p>
          </div>
          {!womenOnly && pods.length > 1 && (
            <div className="flex items-center gap-1">
              {pods.map((r) => (
                <button
                  key={r.id}
                  type="button"
                  onClick={() => onSelectRide(r.id)}
                  className={`px-gutter-sm py-1 rounded-md font-mono text-mono-sm cursor-pointer transition-colors ${
                    activeRide.id === r.id
                      ? 'bg-primary text-on-primary'
                      : 'bg-surface border border-outline-variant text-on-surface-muted hover:text-primary'
                  }`}
                >
                  {r.code}
                </button>
              ))}
            </div>
          )}
        </div>

        {/* Blue Green Toggle Switches */}
        <div className="grid grid-cols-2 gap-gutter-xs lg:gap-gutter-md">
          <button
            type="button"
            role="switch"
            aria-checked={womenOnly}
            onClick={onToggleWomenOnly}
            className={`flex items-center justify-between p-gutter-sm lg:p-gutter-md rounded-md border transition-colors cursor-pointer ${
              womenOnly
                ? 'bg-aqua-container border-outline'
                : 'bg-surface border-outline-variant'
            }`}
          >
            <span className="font-label text-label-sm lg:text-label-md text-primary text-left">
              <span className="lg:hidden">Women-Only</span>
              <span className="hidden lg:inline">Women-Only Ride</span>
            </span>
            <span
              className={`w-8 h-5 lg:w-10 lg:h-6 rounded-full p-gutter-xs flex items-center transition-colors ${
                womenOnly ? 'bg-aqua justify-end' : 'bg-outline/50 justify-start'
              }`}
            >
              <span className="w-3 h-3 lg:w-4 lg:h-4 rounded-full bg-surface-container shadow-sm" />
            </span>
          </button>

          <button
            type="button"
            role="switch"
            aria-checked={verifiedOnly}
            onClick={onToggleVerifiedOnly}
            className={`flex items-center justify-between p-gutter-sm lg:p-gutter-md rounded-md border transition-colors cursor-pointer ${
              verifiedOnly
                ? 'bg-aqua-container border-outline'
                : 'bg-surface border-outline-variant'
            }`}
          >
            <span className="font-label text-label-sm lg:text-label-md text-primary text-left">
              <span className="lg:hidden">Verified Riders</span>
              <span className="hidden lg:inline">Verified Co-Riders</span>
            </span>
            <span
              className={`w-8 h-5 lg:w-10 lg:h-6 rounded-full p-gutter-xs flex items-center transition-colors ${
                verifiedOnly ? 'bg-aqua justify-end' : 'bg-outline/50 justify-start'
              }`}
            >
              <span className="w-3 h-3 lg:w-4 lg:h-4 rounded-full bg-surface-container shadow-sm" />
            </span>
          </button>
        </div>
      </div>

      {/* Visual Seat-Slot Pod Card */}
      <article className="bg-surface lg:bg-surface-container rounded-lg p-gutter-md lg:p-gutter-xl border border-outline-variant shadow-sm flex flex-col gap-gutter-sm lg:gap-gutter-md">
        <header className="flex flex-wrap items-center justify-between gap-gutter-sm">
          <div>
            <span className="font-headline text-headline-sm text-primary tabular-nums">
              {filledCount} of {activeRide.maxSeats} seats filled
              <span className="hidden lg:inline">
                {seatsLeft > 0 ? ` • ${seatsLeft} seat left` : ' • Pod Full'}
              </span>
            </span>
            <p className="hidden lg:block font-mono text-mono-sm text-on-surface-muted">
              Ride {activeRide.code} • {activeRide.station}
            </p>
          </div>
          <span className="px-gutter-sm lg:px-gutter-md py-gutter-xs rounded-full bg-amber text-on-amber font-mono text-mono-sm tabular-nums">
            ₹{activeRide.farePerPerson}
            <span className="lg:hidden"> / person</span>
            <span className="hidden lg:inline"> per person • Meter Split</span>
          </span>
        </header>

        {/* Seat-Slot Avatars */}
        <div className="grid grid-cols-3 gap-gutter-xs lg:gap-gutter-sm">
          {displayedRiders.map((rider) => (
            <div
              key={rider.id}
              className="p-gutter-sm lg:p-gutter-md rounded-md bg-surface-container lg:bg-surface border border-outline-variant flex flex-col items-center gap-gutter-xs text-center"
            >
              <span className="hidden lg:flex w-10 h-10 rounded-full bg-aqua text-on-aqua items-center justify-center font-headline text-headline-sm">
                {rider.initial}
              </span>
              <span className="font-label text-label-sm text-primary">{rider.name}</span>
              <span className="hidden lg:inline-flex items-center gap-gutter-xs text-primary font-label text-label-sm">
                <span className="material-symbols-outlined text-body-sm text-aqua" aria-hidden="true">
                  {rider.verified ? 'verified' : 'person'}
                </span>
                <span>{rider.verified ? 'Verified' : 'Standard'}</span>
              </span>
            </div>
          ))}

          {isReserved ? (
            <div className="p-gutter-sm lg:p-gutter-md rounded-md bg-aqua-container border-2 border-aqua flex flex-col items-center justify-center gap-gutter-xs text-center">
              <span className="hidden lg:flex w-10 h-10 rounded-full bg-primary text-on-primary items-center justify-center font-headline text-headline-sm">
                Y
              </span>
              <span className="font-label text-label-sm text-primary">You (Reserved)</span>
              <span className="hidden lg:inline-flex items-center gap-gutter-xs text-primary font-label text-label-sm">
                <span className="material-symbols-outlined text-body-sm text-aqua" aria-hidden="true">
                  check_circle
                </span>
                <span>Confirmed</span>
              </span>
            </div>
          ) : (
            <div className="p-gutter-sm lg:p-gutter-md rounded-md bg-amber-container border border-dashed lg:border-2 border-amber flex flex-col items-center justify-center gap-gutter-xs text-center">
              <span className="hidden lg:flex w-10 h-10 rounded-full bg-amber text-on-amber items-center justify-center">
                <span className="material-symbols-outlined text-body-md" aria-hidden="true">
                  person_add
                </span>
              </span>
              <span className="font-label text-label-sm text-primary">
                {seatsLeft} Seat{seatsLeft === 1 ? '' : 's'} Left
              </span>
            </div>
          )}
        </div>

        <button
          type="button"
          onClick={handleReserve}
          disabled={matching}
          className={`w-full py-gutter-xs lg:py-gutter-sm rounded-md font-label text-label-md lg:text-label-lg transition-colors duration-150 cursor-pointer ${
            isReserved
              ? 'bg-aqua text-on-aqua hover:bg-primary hover:text-on-primary'
              : 'bg-primary text-on-primary hover:bg-aqua hover:text-on-aqua'
          }`}
        >
          {isReserved
            ? 'Seat Reserved ✓ (Tap to Release)'
            : matching
              ? 'Matching…'
              : `Reserve Your Seat (₹${activeRide.farePerPerson})`}
        </button>

        {seatsLeft > 0 && !isReserved && (
          <button
            type="button"
            onClick={handleSimulateJoin}
            className="w-full py-gutter-xs lg:py-gutter-sm rounded-md border border-outline text-primary font-label text-label-sm lg:text-label-md hover:bg-surface-container-high transition-colors duration-150 cursor-pointer whitespace-nowrap"
          >
            + Simulate Co-Rider Joining
          </button>
        )}
      </article>

      {/* Modern Transit Ticket QR Boarding Pass */}
      <article className="bg-primary text-on-primary rounded-lg p-gutter-md lg:p-gutter-xl shadow-md flex flex-col gap-gutter-sm">
        <div className="flex items-center justify-between gap-gutter-sm lg:gap-gutter-lg">
          <div className="flex flex-col gap-gutter-xs">
            <span className="self-start px-gutter-sm py-gutter-xs rounded-full bg-amber text-on-amber font-label text-label-sm">
              {isReserved ? 'SEAT CONFIRMED' : 'READY TO BOARD'}
            </span>
            <h3 className="font-headline text-headline-sm lg:text-headline-md text-on-primary">
              Vanaz Gate 2 Auto Bay
            </h3>
            <p className="hidden lg:block font-body text-body-sm text-primary-container">
              Auto {activeRide.autoPlate} • Driver: {activeRide.driverName}
            </p>
            <p className="font-mono text-mono-sm lg:text-mono-md text-amber tabular-nums">
              <span className="lg:hidden">{activeRide.code} • ₹{activeRide.farePerPerson} split</span>
              <span className="hidden lg:inline">
                Locked Fare: ₹{activeRide.farePerPerson} / person
              </span>
            </p>
          </div>

          <button
            type="button"
            onClick={() => setQrExpanded((prev) => !prev)}
            className="p-gutter-xs lg:p-gutter-sm bg-surface-container rounded md:rounded-md shrink-0 cursor-pointer hover:scale-105 transition-transform"
            aria-label="Boarding Pass QR Code"
            title="Tap to inspect boarding pass"
          >
            <svg className="w-12 h-12 lg:w-[72px] lg:h-[72px]" viewBox="0 0 32 32" fill="#023047">
              <rect x="2" y="2" width="10" height="10" fill="none" stroke="#023047" strokeWidth="2" />
              <rect x="5" y="5" width="4" height="4" />
              <rect x="20" y="2" width="10" height="10" fill="none" stroke="#023047" strokeWidth="2" />
              <rect x="23" y="5" width="4" height="4" />
              <rect x="2" y="20" width="10" height="10" fill="none" stroke="#023047" strokeWidth="2" />
              <rect x="5" y="23" width="4" height="4" />
              <rect x="14" y="4" width="3" height="3" />
              <rect x="14" y="10" width="3" height="6" />
              <rect x="18" y="14" width="6" height="3" />
              <rect x="14" y="20" width="4" height="4" />
              <rect x="21" y="20" width="4" height="8" />
              <rect x="27" y="22" width="3" height="6" />
            </svg>
          </button>
        </div>

        {qrExpanded && (
          <div className="border-t border-primary-container/25 pt-gutter-sm flex items-center justify-between gap-gutter-sm text-body-sm text-primary-container">
            <span>
              Show pass <strong className="font-mono text-amber">{activeRide.code}</strong> to{' '}
              {activeRide.driverName} at Vanaz Gate 2 Auto Bay.
            </span>
            <button
              type="button"
              onClick={() => setQrExpanded(false)}
              className="text-amber font-label text-label-sm underline cursor-pointer shrink-0"
            >
              Hide
            </button>
          </div>
        )}
      </article>
    </div>
  );
}
