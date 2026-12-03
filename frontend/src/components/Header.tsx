import { useEffect, useRef, useState } from 'react';
import { CommuterTab, TravelPreference } from '../types/commute';

interface HeaderProps {
  preference: TravelPreference;
  onSelectPreference: (pref: TravelPreference) => void;
  activeTab: CommuterTab;
  onTriggerFullBus: () => void;
  onToggleSurge: () => void;
  surgeActive: boolean;
  onResetDemo: () => void;
}

export function Header({
  preference,
  onSelectPreference,
  activeTab,
  onTriggerFullBus,
  onToggleSurge,
  surgeActive,
  onResetDemo,
}: HeaderProps) {
  const [menuOpen, setMenuOpen] = useState(false);
  const menuRef = useRef<HTMLDivElement>(null);

  useEffect(() => {
    function handleOutside(e: MouseEvent) {
      if (menuRef.current && !menuRef.current.contains(e.target as Node)) {
        setMenuOpen(false);
      }
    }
    if (menuOpen) {
      document.addEventListener('mousedown', handleOutside);
    }
    return () => document.removeEventListener('mousedown', handleOutside);
  }, [menuOpen]);

  const prefOptions: {
    id: TravelPreference;
    icon: string;
    desktopLabel: string;
    mobileLabel: string;
  }[] = [
    { id: 'fastest', icon: 'bolt', desktopLabel: 'Fastest', mobileLabel: 'Fastest' },
    { id: 'budget', icon: 'savings', desktopLabel: 'Budget', mobileLabel: 'Budget' },
    {
      id: 'comfort',
      icon: 'shield',
      desktopLabel: 'Women-Only / Comfort',
      mobileLabel: 'Women-Only',
    },
  ];

  return (
    <header className="sticky top-0 z-30 bg-surface-container/95 backdrop-blur-md border-b border-outline-variant px-gutter-lg md:px-gutter-xl py-gutter-sm md:py-gutter-md flex flex-col md:flex-row md:flex-wrap md:items-center md:justify-between gap-gutter-sm md:gap-gutter-md shadow-sm">
      {/* Row 1 on Mobile / Left + Right on Desktop */}
      <div className="flex items-center justify-between gap-gutter-sm md:contents">
        {/* Left: PuneSync Logo */}
        <div className="flex items-center gap-gutter-xs md:gap-gutter-sm shrink-0">
          <div className="w-8 h-8 md:w-9 md:h-9 rounded-md bg-primary flex items-center justify-center text-on-primary shadow-sm">
            <span className="material-symbols-outlined text-body-md md:text-headline-md" aria-hidden="true">
              directions_transit
            </span>
          </div>
          <span className="font-headline text-headline-sm md:text-headline-md text-primary whitespace-nowrap">
            PuneSync
          </span>
        </div>

        {/* Center (Desktop): Simple Travel Preference Pill */}
        <div
          className="hidden md:flex items-center gap-gutter-xs bg-surface p-gutter-xs rounded-full border border-outline"
          role="group"
          aria-label="Travel Preference"
        >
          {prefOptions.map((opt) => {
            const active = preference === opt.id;
            return (
              <button
                key={opt.id}
                type="button"
                onClick={() => onSelectPreference(opt.id)}
                aria-pressed={active}
                className={`inline-flex items-center gap-gutter-xs px-gutter-md py-gutter-xs rounded-full font-label text-label-md transition-colors duration-150 whitespace-nowrap shrink-0 cursor-pointer ${
                  active
                    ? 'bg-primary text-on-primary'
                    : 'text-on-surface-muted hover:text-primary'
                }`}
              >
                <span className="material-symbols-outlined text-body-sm" aria-hidden="true">
                  {opt.icon}
                </span>
                <span>{opt.desktopLabel}</span>
              </button>
            );
          })}
        </div>

        {/* Right: Subtle Demo Controls Menu */}
        <div className="relative shrink-0 md:order-3" ref={menuRef}>
          <button
            type="button"
            onClick={() => setMenuOpen((prev) => !prev)}
            aria-expanded={menuOpen}
            aria-haspopup="menu"
            className="inline-flex items-center gap-gutter-xs px-gutter-md py-gutter-xs md:py-gutter-sm rounded-full bg-surface md:bg-surface-container border border-outline text-primary font-label text-label-sm md:text-label-md hover:bg-surface-container-high transition-colors duration-150 whitespace-nowrap cursor-pointer"
          >
            <span className="material-symbols-outlined text-body-sm md:text-body-md text-aqua" aria-hidden="true">
              tune
            </span>
            <span>Demo Controls</span>
            <span className="material-symbols-outlined text-body-sm hidden md:inline-block" aria-hidden="true">
              expand_more
            </span>
          </button>

          {menuOpen && (
            <div
              role="menu"
              className="absolute right-0 mt-gutter-sm w-64 bg-surface-container border border-outline rounded-lg p-gutter-sm shadow-lg z-40 flex flex-col gap-1"
            >
              <button
                type="button"
                role="menuitem"
                onClick={() => {
                  onTriggerFullBus();
                  setMenuOpen(false);
                }}
                className="w-full text-left px-gutter-md py-gutter-sm rounded-md hover:bg-surface-container-high text-body-sm text-primary flex items-center gap-gutter-sm cursor-pointer"
              >
                <span className="material-symbols-outlined text-body-md text-rose" aria-hidden="true">
                  bus_alert
                </span>
                <span>Mark Bus 115P Full</span>
              </button>
              <button
                type="button"
                role="menuitem"
                onClick={() => {
                  onToggleSurge();
                  setMenuOpen(false);
                }}
                className="w-full text-left px-gutter-md py-gutter-sm rounded-md hover:bg-surface-container-high text-body-sm text-primary flex items-center gap-gutter-sm cursor-pointer"
              >
                <span className="material-symbols-outlined text-body-md text-amber" aria-hidden="true">
                  traffic
                </span>
                <span>{surgeActive ? 'Clear Bhumkar Surge' : 'Simulate Bhumkar Surge (+15m)'}</span>
              </button>
              <button
                type="button"
                role="menuitem"
                onClick={() => {
                  onResetDemo();
                  setMenuOpen(false);
                }}
                className="w-full text-left px-gutter-md py-gutter-sm rounded-md hover:bg-surface-container-high text-body-sm text-on-surface-muted flex items-center gap-gutter-sm cursor-pointer"
              >
                <span className="material-symbols-outlined text-body-md" aria-hidden="true">
                  restart_alt
                </span>
                <span>Reset Commute</span>
              </button>
            </div>
          )}
        </div>
      </div>

      {/* Mobile Row 2: Travel Preference Pills (shown on Commute tab to match Stitch mobile) */}
      {activeTab === 'commute' && (
        <div
          className="flex md:hidden items-center gap-gutter-xs overflow-x-auto"
          role="group"
          aria-label="Travel Preference"
        >
          {prefOptions.map((opt) => {
            const active = preference === opt.id;
            return (
              <button
                key={opt.id}
                type="button"
                onClick={() => onSelectPreference(opt.id)}
                aria-pressed={active}
                className={`shrink-0 inline-flex items-center gap-gutter-xs px-gutter-md py-gutter-xs rounded-full font-label text-label-sm transition-colors duration-150 whitespace-nowrap cursor-pointer ${
                  active
                    ? 'bg-primary text-on-primary'
                    : 'bg-surface border border-outline text-on-surface-muted'
                }`}
              >
                <span className="material-symbols-outlined text-body-sm" aria-hidden="true">
                  {opt.icon}
                </span>
                <span>{opt.mobileLabel}</span>
              </button>
            );
          })}
        </div>
      )}
    </header>
  );
}
