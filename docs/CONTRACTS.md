# Contracts (the glue between members)

Frontend (Arafat) builds against these shapes using mocks. Backend (Ragib/Saif) must return exactly these shapes. Intel (Rashed) implements the Python signatures.
**Changing anything here:** update this file in the same PR and tell the team in the group chat.

## 1. Backend REST (`/api`, JSON, cookie auth)
| Method & path | Role | Returns |
|---|---|---|
| GET /api/health | public | `Health` |
| GET /api/state | viewer | `State` |
| GET /api/stations/{id}/forecast?fuel=DIESEL | viewer | `StationForecast` |
| GET /api/alerts?active=true | viewer | `Alert[]` |
| GET /api/incidents/summary | viewer | `IncidentSummary` |
| GET /api/recommendations?status=pending | viewer | `Recommendation[]` |
| POST /api/recommendations/{id}/approve `{updated_tick?}` | operator | `Decision` |
| POST /api/recommendations/{id}/reject `{reason}` | operator | `Decision` |
| GET /api/decisions?limit=50 | viewer | `Decision[]` |
| POST /api/allocations/{id}/cancel | operator | `Decision` |
| GET · PUT /api/settings/mode `{mode:"manual"\|"auto"}` | admin (PUT) | `{mode}` |
| POST /api/auth/login `{username,password}` | public | `Me` + sets cookie |
| POST /api/auth/logout · GET /api/auth/me | any | `Me` |
| POST /api/chaos/event `{type,start_tick,duration_ticks,parameters}` | admin | sim event |
| POST /api/chaos/fault `{type,duration_seconds,parameters}` · POST /api/chaos/clear | admin | sim response |
| GET /api/chaos/status | admin | `{faults: active[], events: SCHEDULED/ACTIVE[]}` (sim objects) |
| GET /api/stream (SSE) | viewer | events below |
| GET /metrics | internal | Prometheus text |

Auth: httpOnly cookie `fuelops_session` (8h, SameSite=Strict) set by login. Writes always need the role above. GETs need `viewer` only when the backend runs with `AUTH_READS=true` (off until the login page ships). Login is rate-limited to 5 tries/min per (IP, username); approve/reject/cancel to 30/min per IP.

Errors: `{"error":{"code":"UPPER_SNAKE","message":"..."}}` with the correct HTTP status (401/403/404/409/422/429/503).
- **Every** error uses this shape, including FastAPI's own: exception handlers in `main.py` map `RequestValidationError` → 422 `VALIDATION_ERROR` and `HTTPException` → its status with code `HTTP_<status>` (FastAPI's default `{"detail":…}` must never reach the UI).
- Codes the UI must handle: `NOT_FOUND` · `NOT_PENDING` (rec already approved/rejected/expired) · `REC_CHANGED` (approve sent an old `updated_tick`: refetch and show the new version) · `NO_DATA` (no snapshot yet) · `SIM_UNAVAILABLE` · `VALIDATION_ERROR` · `UNAUTHORIZED` · `FORBIDDEN` · `RATE_LIMITED` · `CANNOT_CANCEL` (cancel of a non-PENDING allocation, passed through from the sim).
- Approve when the **sim** rejects the allocation (409 ROUTE_DISRUPTED etc.) still returns 200 with a `Decision` whose `error_code` holds the sim code and whose recommendation becomes `failed`. Show it; it's not an API error.
- Approve outcomes (RG-06): rec `submitted` (allocation created) · `failed` with `error_code` = sim code or `PRECHECK_FAILED` (our re-check found the route/station/depot unusable or no room; `note` says why, nothing was sent) · stays `approved` with `error_code` `SIM_UNAVAILABLE` or `DISPATCH_CAPACITY_EXCEEDED` = frozen, retried every tick with the same key (`decision.updated` fires when it resolves). A ROUTE_DISRUPTED answer silently switches to the next alternative (the Decision shows the route used).
- `updated_tick` changes only when the shipment itself changes (route/depot, or quantity by ≥10% and ≥500 L), not on every tick.
- Chaos: `start_tick` defaults to the current tick; parameters per type are checked (SIMULATOR.md "Admin"), ids must exist in the live world, else 422 `VALIDATION_ERROR`.
SSE events (payload is small; the UI then re-fetches): `state.updated {tick}` · `alert.created {id}` · `recommendation.created {id}` · `decision.updated {id}` · `health.changed {status}`.

## 2. Types (TypeScript notation; Python mirrors with Pydantic)
```ts
type Fuel = "DIESEL" | "PETROL" | "OCTANE";
type Me = { username: string; role: "viewer" | "operator" | "admin" };
type Health = {
  status: "ok" | "degraded" | "down";
  components: Record<"backend"|"database"|"simulator"|"forecast"|"decision_engine",
    { status: "ok"|"degraded"|"down"; detail?: string }>;
  p95_ms: number; error_rate: number; sim_tick: number | null;
  stale: boolean; breaker: "closed" | "open" | "half_open";
};
type State = {
  tick: number; sim_time: string; sim_status: string /* PAUSED | RUNNING */; stale: boolean; degraded: boolean; updated_at: string;
  depots: SimDepot[]; stations: StationView[]; routes: SimRoute[];
  supply_arrivals: SimSupplyArrival[]; events: SimEvent[]; metrics: SimMetrics;
  in_transit: SimAllocation[];
};
// Sim* types = exact simulator shapes (docs/SIMULATOR.md)
type StationView = SimStation & {
  risk: Record<Fuel, { hours_to_stockout: number | null; p_stockout: number; level: "ok"|"watch"|"critical" }>;
};
type StationForecast = {
  station_id: string; fuel: Fuel;
  history: { tick: number; demand: number; served: number; unmet: number }[];
  forecast: { tick: number; mean: number; lo: number; hi: number }[];
  projection: { tick: number; inventory: number }[];
  model: { source: "model" | "baseline"; version: string; mae: number | null };
};
type Alert = {
  id: number; tick: number; created_at: string; resolved_at: string | null;
  type: "stockout_risk"|"demand_spike"|"supply_delay"|"supply_shortfall"|"route_disrupted"
      |"station_outage"|"depot_constrained"|"sim_degraded"|"sim_invalid_response"|"data_stale";
  severity: "info" | "warning" | "critical";
  station_id?: string; depot_id?: string; route_id?: string; fuel?: Fuel; message: string;
};
type IncidentSummary = {           // GenAI summary of the active alerts (SA-05), generated off the tick path
  tick: number; alert_ids: number[]; text: string; source: "llm" | "template"; generated_at: string;
};
// One pending Recommendation per (station, fuel): refreshed in place each tick (same id, new updated_tick),
// "expired" once the planner stops proposing it. "approved" = submit in progress (frozen, retried with the same key).
type Recommendation = {
  id: number; tick: number; updated_tick: number; created_at: string;
  status: "pending"|"approved"|"rejected"|"submitted"|"failed"|"expired";
  station_id: string; depot_id: string; route_id: string; fuel: Fuel; quantity: number;
  reason: string;                                  // one line, e.g. "Diesel stockout in 6.2h"
  signals: { name: string; value: number | string; unit?: string }[];
  constraints: string[];                           // e.g. "route max 7000 L", "depot dispatch left 5000 L"
  impact: { risk_before: number; risk_after: number;
            hours_before: number | null; hours_after: number | null };
  confidence: number;                              // 0..1, < 0.6 means needs human review
  alternatives: Alternative[]; // always 2 (RS-04)
  engine: "lp" | "greedy";
  explanation: string; explanation_source: "llm" | "template";
};
type Alternative = { kind: "route" | "partial" | "defer" | "wait"; // route/partial are submittable (depot_id+route_id set);
  depot_id?: string; route_id?: string; quantity: number; note: string; // defer = same shipment next tick; wait = none
  risk_after: number | null; hours_after: number | null };

type Decision = {
  id: number; recommendation_id: number | null; created_at: string;
  actor: string; mode: "manual" | "auto"; action: "approve" | "reject" | "cancel";
  allocation_id: number | null; idempotency_key: string | null;
  allocation_status: "PENDING"|"IN_TRANSIT"|"ARRIVED"|"FAILED"|"CANCELLED"|null;
  error_code: string | null; note?: string;
};
```

## 3. Python intel interfaces (`backend/app/intel/`, pure functions)
These match the code on `main`. Each type lives next to the function that returns it; change a type only together with its callers (`pipeline.py`, `state/store.py`).
```python
# app/sim/models.py (Ragib). Lenient: fuels/statuses are plain str. Fields: stale, instance(tick, sim_time,
# tick_minutes, status), regions, depots, stations, routes, supply_arrivals, events, allocations,
# demand_history, metrics. Helpers: .tick, .depot(id), .station(id), .route(id), .region_factor(id), .arrival_tick(alloc)
Key = tuple[str, str]  # (station_id, fuel)

# intel/forecast.py (Rashed)
@dataclass class Forecast: mean: list[float]; std: list[float]   # L per tick, index 0 = next tick
                           source: str  # "profile" | "recent" | "none"   calibration: float = 1.0
def forecast(snap: Snapshot, horizon: int = 32) -> dict[Key, Forecast]

# intel/risk.py (Rashed)
@dataclass class Risk: station_id; fuel; inventory; capacity; inbound; expected_demand;
                       hours_to_stockout: float | None; p_stockout: float; level: str; projected: list[float]
                       unmet: float = 0.0   # expected liters not served over the horizon
# projected[k] = inventory at tick T+k+1, never < 0; a shipment arriving at tick A counts after row A-1.
def assess_risk(snap: Snapshot, fcs: dict[Key, Forecast]) -> list[Risk]
@dataclass class DepotRisk: depot_id; fuel; inventory; capacity; arrivals; delayed; next_arrival_tick: int | None;
                            need; cover: float | None; overflow; level: str   # over the next 96 ticks (1 day)
def assess_depot_risk(snap: Snapshot, horizon: int = 96) -> list[DepotRisk]  # not wired into the pipeline yet

# intel/detect.py (Rashed). Returns the conditions that are true NOW, each with a stable `key`.
# It does not dedupe or resolve: Store.sync_alerts() opens new keys and resolves keys that disappeared.
@dataclass class AlertIn: key; type; severity; message; station_id=None; depot_id=None; route_id=None; fuel=None
def detect(snap: Snapshot, risks: list[Risk], fcs: dict[Key, Forecast],
           first_seen_supply: dict[str, float]) -> list[AlertIn]
# first_seen_supply (store memory): "<arrival id>" = first quantity, "<arrival id>@tick" = first planned tick

# intel/greedy.py (Rashed); intel/optimize.py has the SAME signature and falls back to greedy. Never raises.
@dataclass class RecommendationIn: station_id; depot_id; route_id; fuel; quantity; reason; signals;
    constraints; impact; confidence; alternatives=[]; engine="greedy"; binding=""; transit_ticks=0
def plan(snap: Snapshot, risks: list[Risk], fcs: dict[Key, Forecast]) -> list[RecommendationIn]

# intel/explain.py (Saif). Must return instantly: template now, LLM text filled in later (cached).
def explain(rec: RecommendationIn, snap: Snapshot) -> tuple[str, Literal["llm", "template"]]
def summarize_incident(alerts: list[Alert], snap: Snapshot) -> tuple[str, Literal["llm", "template"]]
```
Pipeline (`app/pipeline.py`, Ragib), woken by each SSE tick and a polling timer (ticks that arrive while it runs are merged into one run):
snapshot → forecast → assess_risk → detect → sync_alerts → plan → merge recommendations → explain → publish SSE.
