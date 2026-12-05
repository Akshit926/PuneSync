import { ChangeEvent, useEffect, useRef, useState } from 'react';
import { RoadAlert } from '../types/commute';
import {
  mapDiversionToRoadAlert,
  punesyncApi,
  apiCallWithFallback,
} from '../api/punesyncApi';

interface RoadblockTabProps {
  roadAlerts: RoadAlert[];
  focusedAlertId: string | null;
  onSelectAlert: (alertId: string) => void;
  onAddRoadAlert: (alert: RoadAlert) => void;
}

const QUICK_CHIPS = [
  {
    label: 'Baner Road Metro work',
    text: 'Baner phata javal metro chya kamamule rasta band aahe',
  },
  {
    label: 'University Chowk jam',
    text: 'University Chowk flyover var khup traffic jam aahe',
  },
];

export function RoadblockTab({
  roadAlerts,
  focusedAlertId,
  onSelectAlert,
  onAddRoadAlert,
}: RoadblockTabProps) {
  const [description, setDescription] = useState(
    'Baner phata javal metro chya kamamule rasta band aahe',
  );
  const [photoPreview, setPhotoPreview] = useState<string | undefined>(undefined);
  const [photoName, setPhotoName] = useState<string>('');
  const [submittedNotice, setSubmittedNotice] = useState(false);
  const [submitting, setSubmitting] = useState(false);
  const [diversionsLoaded, setDiversionsLoaded] = useState(false);
  const fileInputRef = useRef<HTMLInputElement>(null);

  const onAddRoadAlertRef = useRef(onAddRoadAlert);
  onAddRoadAlertRef.current = onAddRoadAlert;

  // Hydrate initial diversions from backend on mount
  useEffect(() => {
    let cancelled = false;
    async function loadDiversions() {
      try {
        const backendDivs = await apiCallWithFallback(
          () => punesyncApi.fetchDiversions(),
          () => Promise.resolve([]),
        );
        if (!cancelled && backendDivs.length > 0) {
          const alerts = backendDivs.map(mapDiversionToRoadAlert);
          // Prepend backend diversions to the initial set
          onAddRoadAlertRef.current(alerts[0]);
          // Note: we only add the first to avoid duplicating; the rest are
          // available via the /api/diversions endpoint for map hydration.
        }
      } catch {
        // keep initial alerts
      } finally {
        if (!cancelled) setDiversionsLoaded(true);
      }
    }
    void loadDiversions();
    return () => {
      cancelled = true;
    };
  }, []);

  const handlePhotoChange = (e: ChangeEvent<HTMLInputElement>) => {
    const file = e.target.files?.[0];
    if (!file) return;
    setPhotoName(file.name);
    const reader = new FileReader();
    reader.onload = () => {
      if (typeof reader.result === 'string') {
        setPhotoPreview(reader.result);
      }
    };
    reader.readAsDataURL(file);
  };

  const handleSubmit = async (e: React.FormEvent) => {
    e.preventDefault();
    setSubmitting(true);
    try {
      const text = description.trim() || 'Baner Road Metro work barricade';
      const formData = new FormData();
      formData.append('note', text);
      formData.append('corridor_id', 'corridor_unknown');
      formData.append('lat', '18.52');
      formData.append('lng', '73.85');
      if (fileInputRef.current?.files?.[0]) {
        formData.append('image', fileInputRef.current.files[0]);
      }

      const result = await punesyncApi.reportDiversion(formData);
      const diversion = result.diversion || result;
      const alert = mapDiversionToRoadAlert(diversion);
      onAddRoadAlert(alert);
      setSubmittedNotice(true);
      setPhotoPreview(undefined);
      setPhotoName('');
      if (fileInputRef.current) fileInputRef.current.value = '';
    } catch {
      // Fallback to local parsing
      // eslint-disable-next-line @typescript-eslint/no-var-requires
      const { parseRoadAlertInput } = require('../data/puneTransitData');
      const newAlert = parseRoadAlertInput(description, photoPreview);
      onAddRoadAlert(newAlert);
      setSubmittedNotice(true);
      setPhotoPreview(undefined);
      setPhotoName('');
      if (fileInputRef.current) fileInputRef.current.value = '';
    } finally {
      setSubmitting(false);
      setTimeout(() => setSubmittedNotice(false), 2600);
    }
  };

  return (
    <div className="flex flex-col gap-gutter-md lg:gap-gutter-lg">
      {/* Approachable Report Card */}
      <form
        onSubmit={handleSubmit}
        className="bg-surface lg:bg-surface-container rounded-lg p-gutter-md lg:p-gutter-xl border border-outline-variant shadow-sm flex flex-col gap-gutter-sm lg:gap-gutter-md"
      >
        <h2 className="hidden lg:block font-headline text-headline-sm text-primary">
          Spotted a roadblock or waterlogging?
        </h2>

        {/* Large Camera Upload Box */}
        <input
          ref={fileInputRef}
          type="file"
          accept="image/*"
          onChange={handlePhotoChange}
          className="hidden"
          aria-label="Upload roadblock photo"
        />

        {photoPreview ? (
          <div className="border-2 border-aqua rounded-lg bg-surface-container p-gutter-sm flex items-center justify-between gap-gutter-sm">
            <div className="flex items-center gap-gutter-sm min-w-0">
              <img
                src={photoPreview}
                alt="Uploaded roadblock preview"
                className="w-14 h-14 rounded-md object-cover border border-outline-variant shrink-0"
              />
              <div className="min-w-0">
                <p className="font-label text-label-md text-primary truncate">{photoName}</p>
                <p className="font-body text-body-sm text-on-surface-muted">
                  Ready to attach to live road alert
                </p>
              </div>
            </div>
            <button
              type="button"
              onClick={() => {
                setPhotoPreview(undefined);
                setPhotoName('');
                if (fileInputRef.current) fileInputRef.current.value = '';
              }}
              className="px-gutter-sm py-1 rounded-md text-label-sm text-on-rose-container bg-rose-container hover:brightness-95 cursor-pointer shrink-0"
            >
              Remove
            </button>
          </div>
        ) : (
          <button
            type="button"
            onClick={() => fileInputRef.current?.click()}
            className="border-2 border-dashed border-outline rounded-md lg:rounded-lg bg-surface-container lg:bg-surface p-gutter-md lg:p-gutter-xl flex lg:flex-col items-center justify-center gap-gutter-sm text-center cursor-pointer hover:bg-surface-container-high transition-colors duration-150"
          >
            <div className="lg:w-12 lg:h-12 rounded-full lg:bg-aqua-container flex items-center justify-center text-aqua">
              <span className="material-symbols-outlined text-headline-md lg:text-headline-lg" aria-hidden="true">
                photo_camera
              </span>
            </div>
            <p className="font-label text-label-md lg:text-label-lg text-primary">
              <span className="lg:hidden">Tap to upload roadblock photo</span>
              <span className="hidden lg:inline">Tap to take a photo or upload</span>
            </p>
            <p className="hidden lg:block font-body text-body-sm text-on-surface-muted">
              Helps warn other Pune commuters immediately
            </p>
          </button>
        )}

        <div className="hidden lg:block">
          <label
            htmlFor="roadblock-description"
            className="block font-label text-label-sm text-on-surface-muted mb-gutter-xs"
          >
            Or describe in Marathi, Hindi, or English
          </label>
          <textarea
            id="roadblock-description"
            rows={2}
            value={description}
            onChange={(e) => setDescription(e.target.value)}
            className="w-full rounded-md bg-surface border border-outline text-primary font-body text-body-md p-gutter-md focus:border-aqua focus:outline-none"
          />
        </div>

        {/* Friendly Quick-Tap Chips */}
        <div className="flex flex-wrap gap-gutter-xs">
          {QUICK_CHIPS.map((chip) => {
            const selected = description === chip.text;
            return (
              <button
                key={chip.label}
                type="button"
                onClick={() => setDescription(chip.text)}
                className={`px-gutter-sm lg:px-gutter-md py-gutter-xs rounded-full border font-label text-label-sm transition-colors cursor-pointer ${
                  selected
                    ? 'bg-aqua-container border-aqua text-primary'
                    : 'bg-surface-container lg:bg-surface-container-high border-outline text-primary hover:bg-aqua-container'
                }`}
              >
                {chip.label}
              </button>
            );
          })}
        </div>

        <button
          type="submit"
          disabled={submitting}
          className="w-full py-gutter-xs lg:py-gutter-sm rounded-md bg-primary text-on-primary font-label text-label-md lg:text-label-lg hover:bg-aqua hover:text-on-aqua transition-colors duration-150 cursor-pointer"
        >
          {submitting ? 'Sharing…' : 'Share Live Road Alert'}
        </button>

        {submittedNotice && (
          <p className="font-body text-body-sm text-primary bg-aqua-container border border-outline rounded-md px-gutter-md py-gutter-xs">
            Live road alert shared and pinned on the Pune map with an active detour.
          </p>
        )}
      </form>

      {/* Live Road Alerts */}
      <div className="flex flex-col gap-gutter-sm lg:gap-gutter-md">
        <h3 className="hidden lg:block font-headline text-headline-sm text-primary">
          Live Road Alerts
        </h3>

        {roadAlerts.map((alert) => {
          const isFocused = focusedAlertId === alert.id;
          return (
            <article
              key={alert.id}
              onClick={() => onSelectAlert(alert.id)}
              className={`bg-surface lg:bg-surface-container rounded-lg p-gutter-md lg:p-gutter-lg border shadow-sm flex flex-col gap-gutter-xs lg:gap-gutter-sm transition-colors cursor-pointer ${
                isFocused
                  ? 'border-rose ring-1 ring-rose/30'
                  : 'border-outline-variant hover:border-outline'
              }`}
            >
              <header className="flex items-start justify-between gap-gutter-sm">
                <div>
                  <h4 className="font-headline text-headline-sm text-primary">{alert.title}</h4>
                  <span className="inline-block mt-gutter-xs px-gutter-sm py-gutter-xs rounded-full bg-rose-container text-on-rose-container font-label text-label-sm tabular-nums">
                    {alert.badgeText}
                  </span>
                </div>
                <span className="font-mono text-mono-sm text-on-surface-muted shrink-0">
                  {alert.timestamp}
                </span>
              </header>

              {alert.photoUrl && (
                <img
                  src={alert.photoUrl}
                  alt={alert.title}
                  className="w-full h-28 object-cover rounded-md border border-outline-variant"
                />
              )}

              <div className="lg:bg-aqua-container lg:rounded-md lg:p-gutter-md flex items-center gap-gutter-sm mt-gutter-xs lg:mt-0">
                <span
                  className="hidden lg:inline-block material-symbols-outlined text-aqua text-headline-md shrink-0"
                  aria-hidden="true"
                >
                  alt_route
                </span>
                <p className="font-body text-body-sm text-primary">
                  <strong>Detour:</strong> {alert.detour}
                </p>
              </div>
            </article>
          );
        })}
      </div>
    </div>
  );
}
