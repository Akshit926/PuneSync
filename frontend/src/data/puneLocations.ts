export interface PuneLocation {
  name: string;
  lat: number;
  lng: number;
  type:
    | 'Metro Station'
    | 'IT Park'
    | 'Residential'
    | 'Transport Hub'
    | 'Commercial'
    | 'Commercial / Residential'
    | 'Industrial / Residential'
    | 'Residential / Educational'
    | 'Residential / Commercial'
    | 'IT Park / Residential'
    | 'Residential / Industrial';
}

// Metro stations from backend/shared/data/pune_metro_gtfs.json
export const METRO_STATIONS: PuneLocation[] = [
  { name: 'PCMC', lat: 18.63, lng: 73.79, type: 'Metro Station' },
  { name: 'Sant Tukaram Nagar', lat: 18.62, lng: 73.795, type: 'Metro Station' },
  { name: 'Bhosari', lat: 18.6, lng: 73.76, type: 'Metro Station' },
  { name: 'Kasarwadi', lat: 18.605, lng: 73.775, type: 'Metro Station' },
  { name: 'Phugewadi', lat: 18.6, lng: 73.78, type: 'Metro Station' },
  { name: 'Dapodi', lat: 18.595, lng: 73.785, type: 'Metro Station' },
  { name: 'Bopodi', lat: 18.59, lng: 73.79, type: 'Metro Station' },
  { name: 'Khadki', lat: 18.585, lng: 73.8, type: 'Metro Station' },
  { name: 'Range Hills', lat: 18.58, lng: 73.805, type: 'Metro Station' },
  { name: 'Shivajinagar', lat: 18.55, lng: 73.856, type: 'Metro Station' },
  { name: 'Civil Court', lat: 18.548, lng: 73.8095, type: 'Metro Station' },
  { name: 'Budhwar Peth', lat: 18.54, lng: 73.815, type: 'Metro Station' },
  { name: 'Mandai', lat: 18.556, lng: 73.8135, type: 'Metro Station' },
  { name: 'Swargate', lat: 18.5, lng: 73.856, type: 'Metro Station' },
  { name: 'Vanaz', lat: 18.5136, lng: 73.7937, type: 'Metro Station' },
  { name: 'Anand Nagar', lat: 18.52, lng: 73.7955, type: 'Metro Station' },
  { name: 'Ideal Colony', lat: 18.524, lng: 73.7975, type: 'Metro Station' },
  { name: 'Nal Stop', lat: 18.528, lng: 73.7995, type: 'Metro Station' },
  { name: 'Garware College', lat: 18.532, lng: 73.8015, type: 'Metro Station' },
  { name: 'Deccan Gymkhana', lat: 18.536, lng: 73.8035, type: 'Metro Station' },
  { name: 'Chhatrapati Sambhaji Udyan', lat: 18.54, lng: 73.8055, type: 'Metro Station' },
  { name: 'PMC Bhavan', lat: 18.544, lng: 73.8075, type: 'Metro Station' },
  { name: 'Mangalwar Peth', lat: 18.552, lng: 73.8115, type: 'Metro Station' },
  { name: 'Pune Railway Station', lat: 18.53, lng: 73.87, type: 'Metro Station' },
  { name: 'Ruby Hall Clinic', lat: 18.535, lng: 73.875, type: 'Metro Station' },
  { name: 'Bund Garden', lat: 18.54, lng: 73.88, type: 'Metro Station' },
  { name: 'Yerawada', lat: 18.555, lng: 73.88, type: 'Metro Station' },
  { name: 'Kalyani Nagar', lat: 18.56, lng: 73.89, type: 'Metro Station' },
  { name: 'Ramwadi', lat: 18.565, lng: 73.91, type: 'Metro Station' },
];

// PMPML destination clusters from backend/shared/data/pmpml_feeders.json
export const PMPML_DESTINATIONS: PuneLocation[] = [
  { name: 'Hinjawadi Phase 1', lat: 18.593, lng: 73.736, type: 'IT Park' },
  { name: 'Hinjawadi Phase 2', lat: 18.598, lng: 73.724, type: 'IT Park' },
  { name: 'Balewadi High Street', lat: 18.572, lng: 73.781, type: 'Commercial / Residential' },
  { name: 'EON IT Park Kharadi', lat: 18.558, lng: 73.932, type: 'IT Park' },
  { name: 'Magarpatta City', lat: 18.52, lng: 73.92, type: 'IT Park / Residential' },
];

// Localities from backend/shared/data/pune_localities.json
export const LOCALITIES: PuneLocation[] = [
  { name: 'Kothrud Depot', lat: 18.508, lng: 73.832, type: 'Residential' },
  { name: 'Hinjawadi Phase 3', lat: 18.605, lng: 73.715, type: 'IT Park' },
  { name: 'Wakad', lat: 18.6, lng: 73.75, type: 'Residential' },
  { name: 'Baner', lat: 18.565, lng: 73.79, type: 'Residential / Commercial' },
  { name: 'Aundh', lat: 18.56, lng: 73.805, type: 'Residential' },
  { name: 'University Chowk', lat: 18.52, lng: 73.8, type: 'Commercial' },
  { name: 'Deccan', lat: 18.52, lng: 73.835, type: 'Residential / Educational' },
  { name: 'Karve Nagar', lat: 18.48, lng: 73.82, type: 'Residential' },
  { name: 'Viman Nagar', lat: 18.58, lng: 73.91, type: 'Residential / Commercial' },
  { name: 'Kharadi EON IT Park', lat: 18.558, lng: 73.932, type: 'IT Park' },
  { name: 'Magarpatta', lat: 18.52, lng: 73.92, type: 'IT Park / Residential' },
  { name: 'Hadapsar', lat: 18.5, lng: 73.93, type: 'Residential / Industrial' },
  { name: 'Koregaon Park', lat: 18.53, lng: 73.89, type: 'Residential / Commercial' },
  { name: 'Pimpri', lat: 18.6, lng: 73.76, type: 'Industrial / Residential' },
  { name: 'Nigdi', lat: 18.61, lng: 73.77, type: 'Residential / Industrial' },
];

/**
 * Combined, deduplicated list of all Pune stations and locations.
 * Sorted alphabetically for consistent dropdown ordering.
 */
export const ALL_LOCATIONS: PuneLocation[] = (() => {
  const byName = new Map<string, PuneLocation>();
  for (const loc of [...METRO_STATIONS, ...PMPML_DESTINATIONS, ...LOCALITIES]) {
    if (!byName.has(loc.name)) {
      byName.set(loc.name, loc);
    }
  }
  return Array.from(byName.values()).sort((a, b) => a.name.localeCompare(b.name));
})();

export const LOCATION_TYPES = [
  'Metro Station',
  'IT Park',
  'Residential',
  'Transport Hub',
  'Commercial',
  'Commercial / Residential',
  'Industrial / Residential',
  'Residential / Educational',
  'Residential / Commercial',
  'IT Park / Residential',
  'Residential / Industrial',
] as const;
