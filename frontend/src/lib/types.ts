// Mirror of docs/CONTRACTS.md §2. Keep in sync with backend/app/schemas.py.
export type Fuel = "DIESEL" | "PETROL" | "OCTANE";
export type Level = "ok" | "watch" | "critical";
export type Status3 = "ok" | "degraded" | "down";

export interface Me { username: string; role: "viewer" | "operator" | "admin" }

export interface Health {
  status: Status3;
  components: Record<"backend" | "database" | "simulator" | "forecast" | "decision_engine", { status: Status3; detail?: string | null }>;
  p95_ms: number; error_rate: number; sim_tick: number | null;
  stale: boolean; breaker: "closed" | "open" | "half_open";
}

export type FuelMap = Record<string, number>;
export interface SimDepot { id: string; name: string; region_id: string; status: string; dispatch_capacity_per_tick: number; capacity: FuelMap; inventory: FuelMap }
export interface SimStation { id: string; name: string; region_id: string; status: string; demand_profile: string | null; demand_multiplier: number; capacity: FuelMap; inventory: FuelMap }
export interface SimRoute { id: string; source_depot_id: string; destination_station_id: string; transit_ticks: number; max_shipment: number; status: string }
export interface SimSupplyArrival { id: string; depot_id: string; fuel_type: string; quantity: number; planned_tick: number; actual_tick: number | null; status: string }
export interface SimEvent { id: number | string; type: string; start_tick: number; end_tick: number | null; status: string; parameters: Record<string, unknown> }
export interface SimAllocation { id: number; source_depot_id: string; destination_station_id: string; route_id: string; fuel_type: string; quantity: number; created_tick: number; expected_arrival_tick: number | null; status: string }
export interface SimMetrics { served_demand_liters: number; unmet_demand_liters: number; service_level: number; allocation_liters: number; allocation_failures: number }

export interface StationRisk { hours_to_stockout: number | null; p_stockout: number; level: Level }
export type StationView = SimStation & { risk: Record<string, StationRisk> };

export interface State {
  tick: number; sim_time: string; sim_status: string; stale: boolean; degraded: boolean; updated_at: string;
  depots: SimDepot[]; stations: StationView[]; routes: SimRoute[];
  supply_arrivals: SimSupplyArrival[]; events: SimEvent[]; metrics: SimMetrics; in_transit: SimAllocation[];
}

export interface StationForecast {
  station_id: string; fuel: Fuel;
  history: { tick: number; demand: number; served: number; unmet: number }[];
  forecast: { tick: number; mean: number; lo: number; hi: number }[];
  projection: { tick: number; inventory: number }[];
  model: { source: "model" | "baseline"; version: string; mae: number | null };
}

export interface Alert {
  id: number; tick: number; created_at: string; resolved_at: string | null;
  type: string; severity: "info" | "warning" | "critical";
  station_id?: string | null; depot_id?: string | null; route_id?: string | null; fuel?: string | null; message: string;
}

export interface Recommendation {
  id: number; tick: number; created_at: string;
  status: "pending" | "approved" | "rejected" | "submitted" | "failed" | "expired";
  station_id: string; depot_id: string; route_id: string; fuel: Fuel; quantity: number;
  reason: string;
  signals: { name: string; value: number | string; unit?: string }[];
  constraints: string[];
  impact: { risk_before: number | null; risk_after: number | null; hours_before: number | null; hours_after: number | null };
  confidence: number;
  alternatives: { depot_id: string; route_id: string; quantity: number; note: string }[];
  engine: "lp" | "greedy";
  explanation: string; explanation_source: "llm" | "template";
}

export interface Decision {
  id: number; recommendation_id: number | null; created_at: string;
  actor: string; mode: "manual" | "auto"; action: "approve" | "reject" | "cancel";
  allocation_id: number | null; idempotency_key: string | null;
  allocation_status: string | null; error_code: string | null; note?: string | null;
}
