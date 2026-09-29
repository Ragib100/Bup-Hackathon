// Realistic mock data for every backend endpoint. Typed against lib/types.ts, so `pnpm lint` fails if a
// shape drifts from docs/CONTRACTS.md. World = the real simulator baseline (ids, capacities, routes).
// Story at tick 42 (10:30): demand spike in Dhaka ×1.8, route gazipur→karnaphuli disrupted,
// a delayed diesel delivery to Patiya, Mirpur diesel close to stockout (the brief's example card).
import type {
  Alert, Decision, Fuel, Health, IncidentSummary, Recommendation, SimAllocation, SimDepot, SimEvent,
  SimRoute, SimSupplyArrival, State, StationView,
} from "../lib/types";

export const TICK = 42;
export const SIM_TIME = "2026-01-01T10:30:00+00:00";
const wall = (min: number) => new Date(Date.UTC(2026, 8, 29, 10, min)).toISOString();

export const depots: SimDepot[] = [
  { id: "depot-gazipur", name: "Gazipur Depot", region_id: "region-dhaka", status: "OPEN", dispatch_capacity_per_tick: 12000,
    capacity: { DIESEL: 90000, PETROL: 70000, OCTANE: 45000 }, inventory: { DIESEL: 43200, PETROL: 38800, OCTANE: 22900 } },
  { id: "depot-patiya", name: "Patiya Depot", region_id: "region-chattogram", status: "OPEN", dispatch_capacity_per_tick: 11000,
    capacity: { DIESEL: 85000, PETROL: 65000, OCTANE: 40000 }, inventory: { DIESEL: 21500, PETROL: 36400, OCTANE: 19800 } },
];

const risk = (hours_to_stockout: number | null, p_stockout: number) => ({
  hours_to_stockout, p_stockout, level: p_stockout >= 0.6 ? "critical" : p_stockout >= 0.2 ? "watch" : "ok",
} as const);

export const stations: StationView[] = [
  { id: "station-mirpur", name: "Mirpur Fuel Station", region_id: "region-dhaka", status: "OPEN", demand_profile: "urban_high",
    demand_multiplier: 1.8, capacity: { DIESEL: 15000, PETROL: 14000, OCTANE: 9000 },
    inventory: { DIESEL: 8400, PETROL: 6100, OCTANE: 3900 },
    risk: { DIESEL: risk(6.2, 0.72), PETROL: risk(null, 0.31), OCTANE: risk(null, 0.06) } },
  { id: "station-tongi", name: "Tongi Fuel Station", region_id: "region-dhaka", status: "OPEN", demand_profile: "industrial",
    demand_multiplier: 1.8, capacity: { DIESEL: 18000, PETROL: 9000, OCTANE: 6000 },
    inventory: { DIESEL: 7300, PETROL: 5200, OCTANE: 3100 },
    risk: { DIESEL: risk(null, 0.41), PETROL: risk(null, 0.04), OCTANE: risk(null, 0.02) } },
  { id: "station-karnaphuli", name: "Karnaphuli Fuel Station", region_id: "region-chattogram", status: "OPEN", demand_profile: "highway",
    demand_multiplier: 1.0, capacity: { DIESEL: 14000, PETROL: 15000, OCTANE: 9000 },
    inventory: { DIESEL: 7900, PETROL: 4300, OCTANE: 4800 },
    risk: { DIESEL: risk(null, 0.09), PETROL: risk(5.1, 0.64), OCTANE: risk(null, 0.05) } },
  { id: "station-coxsbazar", name: "Cox's Bazar Fuel Station", region_id: "region-chattogram", status: "OPEN", demand_profile: "regional",
    demand_multiplier: 1.0, capacity: { DIESEL: 12000, PETROL: 12000, OCTANE: 7000 },
    inventory: { DIESEL: 6900, PETROL: 7000, OCTANE: 3900 },
    risk: { DIESEL: risk(null, 0.03), PETROL: risk(null, 0.02), OCTANE: risk(null, 0.11) } },
];

export const routes: SimRoute[] = [
  { id: "route-gazipur-mirpur", source_depot_id: "depot-gazipur", destination_station_id: "station-mirpur", transit_ticks: 2, max_shipment: 7000, status: "AVAILABLE" },
  { id: "route-gazipur-tongi", source_depot_id: "depot-gazipur", destination_station_id: "station-tongi", transit_ticks: 2, max_shipment: 6500, status: "AVAILABLE" },
  { id: "route-patiya-karnaphuli", source_depot_id: "depot-patiya", destination_station_id: "station-karnaphuli", transit_ticks: 2, max_shipment: 7000, status: "AVAILABLE" },
  { id: "route-patiya-coxsbazar", source_depot_id: "depot-patiya", destination_station_id: "station-coxsbazar", transit_ticks: 3, max_shipment: 6000, status: "AVAILABLE" },
  { id: "route-gazipur-karnaphuli", source_depot_id: "depot-gazipur", destination_station_id: "station-karnaphuli", transit_ticks: 4, max_shipment: 5000, status: "DISRUPTED" },
  { id: "route-patiya-mirpur", source_depot_id: "depot-patiya", destination_station_id: "station-mirpur", transit_ticks: 4, max_shipment: 5000, status: "AVAILABLE" },
];

export const supplyArrivals: SimSupplyArrival[] = [
  { id: "supply-005", depot_id: "depot-gazipur", fuel_type: "DIESEL", quantity: 17500, planned_tick: 84, actual_tick: null, status: "SCHEDULED" },
  { id: "supply-006", depot_id: "depot-gazipur", fuel_type: "PETROL", quantity: 14000, planned_tick: 84, actual_tick: null, status: "SCHEDULED" },
  { id: "supply-008", depot_id: "depot-patiya", fuel_type: "PETROL", quantity: 15000, planned_tick: 84, actual_tick: null, status: "SCHEDULED" },
  { id: "supply-007", depot_id: "depot-patiya", fuel_type: "DIESEL", quantity: 16500, planned_tick: 92, actual_tick: null, status: "DELAYED" },
];

export const events: SimEvent[] = [
  { id: 2, type: "route_disruption", start_tick: 40, end_tick: 52, status: "ACTIVE", parameters: { route_ids: ["route-gazipur-karnaphuli"] } },
  { id: 1, type: "demand_spike", start_tick: 36, end_tick: 60, status: "ACTIVE", parameters: { region_ids: ["region-dhaka"], multiplier: 1.8 } },
];

export const inTransit: SimAllocation[] = [
  { id: 4, idempotency_key: "fuelops-r9-t42", source_depot_id: "depot-patiya", destination_station_id: "station-coxsbazar",
    route_id: "route-patiya-coxsbazar", fuel_type: "OCTANE", quantity: 2500, created_tick: 42, departure_tick: null,
    expected_arrival_tick: null, actual_arrival_tick: null, status: "PENDING", failure_reason: null },
  { id: 3, idempotency_key: "fuelops-r7-t40", source_depot_id: "depot-gazipur", destination_station_id: "station-tongi",
    route_id: "route-gazipur-tongi", fuel_type: "DIESEL", quantity: 6000, created_tick: 40, departure_tick: 41,
    expected_arrival_tick: 43, actual_arrival_tick: null, status: "IN_TRANSIT", failure_reason: null },
];

export const state: State = {
  tick: TICK, sim_time: SIM_TIME, sim_status: "RUNNING", stale: false, degraded: false, updated_at: wall(12),
  depots, stations, routes, supply_arrivals: supplyArrivals, events,
  metrics: { served_demand_liters: 118420.5, unmet_demand_liters: 1236.8, service_level: 0.98967, allocation_liters: 16500, allocation_failures: 1 },
  in_transit: inTransit,
};

export const health: Health = {
  status: "ok",
  components: {
    backend: { status: "ok" },
    database: { status: "ok" },
    simulator: { status: "ok" },
    forecast: { status: "ok", detail: "last run 38 ms" },
    decision_engine: { status: "ok", detail: "mode manual, fallbacks 0" },
  },
  p95_ms: 164, error_rate: 0.004, sim_tick: TICK, stale: false, breaker: "closed",
};

export const alerts: Alert[] = [
  { id: 8, tick: 42, created_at: wall(12), resolved_at: null, type: "stockout_risk", severity: "critical",
    station_id: "station-karnaphuli", fuel: "PETROL", message: "station-karnaphuli PETROL stockout in 5.1h (p=64%)" },
  { id: 7, tick: 41, created_at: wall(11), resolved_at: null, type: "supply_delay", severity: "warning",
    depot_id: "depot-patiya", fuel: "DIESEL", message: "Supply supply-007 (DIESEL → depot-patiya) delayed to tick 92" },
  { id: 6, tick: 40, created_at: wall(10), resolved_at: null, type: "route_disrupted", severity: "warning",
    route_id: "route-gazipur-karnaphuli", message: "Route route-gazipur-karnaphuli is DISRUPTED" },
  { id: 5, tick: 40, created_at: wall(10), resolved_at: null, type: "stockout_risk", severity: "critical",
    station_id: "station-mirpur", fuel: "DIESEL", message: "station-mirpur DIESEL stockout in 6.2h (p=72%)" },
  { id: 4, tick: 37, created_at: wall(7), resolved_at: null, type: "demand_spike", severity: "warning",
    station_id: "station-tongi", message: "Tongi Fuel Station demand ×1.80, observed above forecast for DIESEL" },
  { id: 3, tick: 37, created_at: wall(7), resolved_at: null, type: "demand_spike", severity: "warning",
    station_id: "station-mirpur", message: "Mirpur Fuel Station demand ×1.80, observed above forecast for DIESEL, PETROL" },
  { id: 2, tick: 30, created_at: wall(4), resolved_at: wall(5), type: "data_stale", severity: "warning",
    message: "Simulator reports stale data" },
  { id: 1, tick: 22, created_at: wall(1), resolved_at: wall(2), type: "sim_degraded", severity: "critical",
    message: "Simulator unreachable, showing last known state (FAULT_INJECTED)" },
];

export const incidentSummary: IncidentSummary = {
  tick: TICK, alert_ids: [8, 7, 6, 5, 4, 3], source: "template", generated_at: wall(12),
  text: "Dhaka demand is running at 1.8× normal, pushing Mirpur diesel toward a stockout in about 6 hours. "
    + "In Chattogram, Karnaphuli petrol is at risk while the Gazipur→Karnaphuli backup route is disrupted, "
    + "and Patiya's next diesel delivery is delayed to tick 92. Two refills are waiting for approval.",
};

type RecOverrides = Partial<Recommendation> & Pick<Recommendation, "id" | "station_id" | "depot_id" | "route_id" | "fuel" | "quantity" | "reason">;
const rec = (r: RecOverrides): Recommendation => ({
  tick: TICK, updated_tick: TICK, created_at: wall(12), status: "pending", signals: [], constraints: [],
  impact: { risk_before: null, risk_after: null, hours_before: null, hours_after: null }, confidence: 0.8,
  alternatives: [], engine: "greedy", explanation: "", explanation_source: "template", ...r,
});

export const recommendations: Recommendation[] = [
  rec({
    id: 11, tick: 40, station_id: "station-mirpur", depot_id: "depot-gazipur", route_id: "route-gazipur-mirpur",
    fuel: "DIESEL", quantity: 5000, reason: "Diesel stockout in 6.2h",
    signals: [
      { name: "Current inventory", value: 8400, unit: "L" }, { name: "Capacity used", value: 56, unit: "%" },
      { name: "Expected demand next 8h", value: 11900, unit: "L" }, { name: "Already in transit", value: 0, unit: "L" },
      { name: "Demand multiplier", value: 1.8 }, { name: "Forecast calibration", value: 1.12 },
    ],
    constraints: ["route max shipment 7000 L", "transit 2 ticks", "depot DIESEL stock left 38200 L",
      "depot dispatch left this tick 6000 L", "limited by: refill target"],
    impact: { risk_before: 0.72, risk_after: 0.19, hours_before: 6.2, hours_after: null }, confidence: 0.81,
    alternatives: [
      { kind: "route", depot_id: "depot-patiya", route_id: "route-patiya-mirpur", quantity: 5000, note: "transit 4 ticks, limited by route max shipment, cross-region backup", risk_after: 0.08, hours_after: null },
      { kind: "wait", quantity: 0, note: "do nothing this tick (risk stays as it is)", risk_after: 0.92, hours_after: 3.2 },
    ],
    explanation: "Mirpur Fuel Station may run out of diesel in about 6.2 hours (now 8,400 L). Sending 5,000 L from Gazipur Depot "
      + "(2 ticks in transit) lowers stockout risk from 72% to 19%. Quantity is limited by refill target.",
  }),
  rec({
    id: 12, station_id: "station-karnaphuli", depot_id: "depot-patiya", route_id: "route-patiya-karnaphuli",
    fuel: "PETROL", quantity: 7000, reason: "Petrol stockout in 5.1h",
    signals: [
      { name: "Current inventory", value: 4300, unit: "L" }, { name: "Capacity used", value: 29, unit: "%" },
      { name: "Expected demand next 8h", value: 5900, unit: "L" }, { name: "Already in transit", value: 0, unit: "L" },
      { name: "Demand multiplier", value: 1.0 }, { name: "Forecast calibration", value: 1.41 },
    ],
    constraints: ["route max shipment 7000 L", "transit 2 ticks", "depot PETROL stock left 29400 L",
      "depot dispatch left this tick 8500 L", "limited by: route max shipment"],
    impact: { risk_before: 0.64, risk_after: 0.22, hours_before: 5.1, hours_after: 14.8 }, confidence: 0.52,
    explanation: "Karnaphuli's petrol demand is running 41% above the profile, so the forecast is less certain. Shipping the "
      + "route maximum of 7,000 L from Patiya cuts stockout risk from 64% to 22%; the Gazipur backup route is disrupted, so there is no alternative.",
    explanation_source: "llm",
  }),
  rec({
    id: 13, station_id: "station-tongi", depot_id: "depot-gazipur", route_id: "route-gazipur-tongi",
    fuel: "DIESEL", quantity: 4500, reason: "Diesel stockout risk 41% within 8h",
    signals: [
      { name: "Current inventory", value: 7300, unit: "L" }, { name: "Capacity used", value: 41, unit: "%" },
      { name: "Expected demand next 8h", value: 13600, unit: "L" }, { name: "Already in transit", value: 6000, unit: "L" },
      { name: "Demand multiplier", value: 1.8 }, { name: "Forecast calibration", value: 1.05 },
    ],
    constraints: ["route max shipment 6500 L", "transit 2 ticks", "depot DIESEL stock left 33700 L",
      "depot dispatch left this tick 1500 L", "limited by: station headroom"],
    impact: { risk_before: 0.41, risk_after: 0.08, hours_before: null, hours_after: null }, confidence: 0.78,
    explanation: "Tongi Fuel Station may run out of diesel within the forecast window (now 7,300 L, 6,000 L already on the way). "
      + "Sending 4,500 L from Gazipur Depot lowers stockout risk from 41% to 8%. Quantity is limited by station headroom.",
  }),
  // history (status filter "all")
  rec({ id: 10, tick: 36, updated_tick: 38, status: "expired", station_id: "station-coxsbazar", depot_id: "depot-patiya",
    route_id: "route-patiya-coxsbazar", fuel: "DIESEL", quantity: 3000, reason: "Diesel stockout risk 22% within 8h" }),
  rec({ id: 9, status: "submitted", station_id: "station-coxsbazar", depot_id: "depot-patiya", route_id: "route-patiya-coxsbazar",
    fuel: "OCTANE", quantity: 2500, reason: "Octane stockout risk 34% within 8h" }),
  rec({ id: 8, tick: 39, updated_tick: 40, status: "failed", station_id: "station-karnaphuli", depot_id: "depot-gazipur",
    route_id: "route-gazipur-karnaphuli", fuel: "DIESEL", quantity: 5000, reason: "Diesel stockout risk 28% within 8h" }),
  rec({ id: 7, tick: 38, updated_tick: 40, status: "submitted", station_id: "station-tongi", depot_id: "depot-gazipur",
    route_id: "route-gazipur-tongi", fuel: "DIESEL", quantity: 6000, reason: "Diesel stockout in 7.5h" }),
  rec({ id: 6, tick: 31, updated_tick: 33, status: "rejected", station_id: "station-mirpur", depot_id: "depot-gazipur",
    route_id: "route-gazipur-mirpur", fuel: "PETROL", quantity: 3500, reason: "Petrol stockout risk 25% within 8h" }),
  rec({ id: 5, tick: 28, updated_tick: 30, status: "submitted", station_id: "station-mirpur", depot_id: "depot-gazipur",
    route_id: "route-gazipur-mirpur", fuel: "DIESEL", quantity: 5000, reason: "Diesel stockout in 5.8h" }),
];

export const decisions: Decision[] = [
  { id: 5, recommendation_id: 9, created_at: wall(12), actor: "operator", mode: "manual", action: "approve",
    allocation_id: 4, idempotency_key: "fuelops-r9-t42", allocation_status: "PENDING", error_code: null },
  { id: 4, recommendation_id: 7, created_at: wall(10), actor: "auto", mode: "auto", action: "approve",
    allocation_id: 3, idempotency_key: "fuelops-r7-t40", allocation_status: "IN_TRANSIT", error_code: null },
  { id: 3, recommendation_id: 8, created_at: wall(10), actor: "operator", mode: "manual", action: "approve",
    allocation_id: null, idempotency_key: "fuelops-r8-t40", allocation_status: null, error_code: "ROUTE_DISRUPTED",
    note: "Route route-gazipur-karnaphuli is DISRUPTED" },
  { id: 2, recommendation_id: 6, created_at: wall(3), actor: "operator", mode: "manual", action: "reject",
    allocation_id: null, idempotency_key: null, allocation_status: null, error_code: null,
    note: "Supply arriving at tick 36 covers it" },
  { id: 1, recommendation_id: 5, created_at: wall(1), actor: "operator", mode: "manual", action: "approve",
    allocation_id: 2, idempotency_key: "fuelops-r5-t30", allocation_status: "ARRIVED", error_code: null },
];

// Demand profiles from docs/SIMULATOR.md, used only to draw believable forecast charts.
const DAILY: Record<string, Record<Fuel, number>> = {
  urban_high: { DIESEL: 8500, PETROL: 10500, OCTANE: 5600 },
  industrial: { DIESEL: 14000, PETROL: 4500, OCTANE: 2200 },
  highway: { DIESEL: 10500, PETROL: 11000, OCTANE: 6200 },
  regional: { DIESEL: 7200, PETROL: 7600, OCTANE: 3600 },
};
export function hourFactor(profile: string, hour: number): number {
  if (profile === "industrial") return hour >= 6 && hour <= 17 ? 1.55 : 0.45;
  if (profile === "highway") return (hour >= 6 && hour <= 9) || (hour >= 16 && hour <= 20) ? 1.35 : 0.75;
  if (profile === "urban_high") return (hour >= 7 && hour <= 9) || (hour >= 16 && hour <= 20) ? 1.45 : 0.7;
  if (profile === "regional") return hour >= 7 && hour <= 20 ? 1.25 : 0.65;
  return 1;
}
export const dailyDemand = (profile: string, fuel: Fuel) => DAILY[profile]?.[fuel] ?? 5000;
