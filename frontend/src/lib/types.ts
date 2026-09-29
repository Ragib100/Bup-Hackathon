// Mirror of docs/CONTRACTS.md §2. Keep in sync with backend/app/schemas.py.
// Sim* types stay lenient (status/fuel as string): the judges' simulator may send values we don't know yet.
/** RS-04: always 2. "route"/"partial" can be submitted as they are (the backend falls back to them on
 *  ROUTE_DISRUPTED); "defer" = same shipment a tick later; "wait" = do nothing (no route). */
export type Alternative = {
  kind: "route" | "partial" | "defer" | "wait";
  depot_id?: string; route_id?: string; quantity: number; note: string;
  risk_after: number | null; hours_after: number | null;
};
export type Fuel = "DIESEL" | "PETROL" | "OCTANE";
export const FUELS: Fuel[] = ["DIESEL", "PETROL", "OCTANE"];
export type Level = "ok" | "watch" | "critical";
export type Status3 = "ok" | "degraded" | "down";
export type Role = "viewer" | "operator" | "admin";
export type Mode = "manual" | "auto";

export interface Me { username: string; role: Role }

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
export interface SimAllocation {
  id: number; idempotency_key?: string; source_depot_id: string; destination_station_id: string; route_id: string;
  fuel_type: string; quantity: number; created_tick: number; departure_tick?: number | null;
  expected_arrival_tick: number | null; actual_arrival_tick?: number | null; status: string; failure_reason?: string | null;
}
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

export type AlertType =
  | "stockout_risk" | "demand_spike" | "supply_delay" | "supply_shortfall" | "route_disrupted"
  | "station_outage" | "depot_constrained" | "sim_degraded" | "sim_invalid_response" | "data_stale";
export type Severity = "info" | "warning" | "critical";

export interface Alert {
  id: number; tick: number; created_at: string; resolved_at: string | null;
  type: AlertType; severity: Severity;
  station_id?: string | null; depot_id?: string | null; route_id?: string | null; fuel?: string | null; message: string;
}

export interface IncidentSummary {
  tick: number; alert_ids: number[]; text: string; source: "llm" | "template"; generated_at: string;
}

export type RecommendationStatus = "pending" | "approved" | "rejected" | "submitted" | "failed" | "expired";
export interface Recommendation {
  id: number; tick: number; updated_tick: number; created_at: string;
  status: RecommendationStatus;
  station_id: string; depot_id: string; route_id: string; fuel: Fuel; quantity: number;
  reason: string;
  signals: { name: string; value: number | string; unit?: string }[];
  constraints: string[];
  impact: { risk_before: number | null; risk_after: number | null; hours_before: number | null; hours_after: number | null };
  confidence: number;
  alternatives: Alternative[];
  engine: "lp" | "greedy";
  explanation: string; explanation_source: "llm" | "template";
}

export type AllocationStatus = "PENDING" | "IN_TRANSIT" | "ARRIVED" | "FAILED" | "CANCELLED";
export interface Decision {
  id: number; recommendation_id: number | null; created_at: string;
  actor: string; mode: Mode; action: "approve" | "reject" | "cancel";
  allocation_id: number | null; idempotency_key: string | null;
  allocation_status: AllocationStatus | null; error_code: string | null; note?: string | null;
}

/** Error codes from CONTRACTS §1. Sim codes (ROUTE_DISRUPTED, …) arrive in Decision.error_code, not as API errors. */
export type ErrorCode =
  | "NOT_FOUND" | "NOT_PENDING" | "REC_CHANGED" | "NO_DATA" | "SIM_UNAVAILABLE" | "VALIDATION_ERROR"
  | "UNAUTHORIZED" | "FORBIDDEN" | "RATE_LIMITED" | "NETWORK_ERROR" | "CANNOT_CANCEL" | `HTTP_${number}`;

/** Backend SSE event names (CONTRACTS §1). */
export const STREAM_EVENTS = ["state.updated", "alert.created", "recommendation.created", "decision.updated", "health.changed"] as const;
