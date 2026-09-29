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
| GET /api/recommendations?status=pending | viewer | `Recommendation[]` |
| POST /api/recommendations/{id}/approve | operator | `Decision` |
| POST /api/recommendations/{id}/reject `{reason}` | operator | `Decision` |
| GET /api/decisions?limit=50 | viewer | `Decision[]` |
| POST /api/allocations/{id}/cancel | operator | `Decision` |
| GET · PUT /api/settings/mode `{mode:"manual"\|"auto"}` | admin (PUT) | `{mode}` |
| POST /api/auth/login `{username,password}` | public | `Me` + sets cookie |
| POST /api/auth/logout · GET /api/auth/me | any | `Me` |
| POST /api/chaos/event `{type,start_tick,duration_ticks,parameters}` | admin | sim event |
| POST /api/chaos/fault `{type,duration_seconds,parameters}` · POST /api/chaos/clear | admin | sim response |
| GET /api/stream (SSE) | viewer | events below |
| GET /metrics | internal | Prometheus text |

Errors: `{"error":{"code":"UPPER_SNAKE","message":"..."}}` with the correct HTTP status (400/401/403/404/409/503).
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
  tick: number; sim_time: string; stale: boolean; degraded: boolean; updated_at: string;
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
      |"station_outage"|"depot_constrained"|"sim_degraded"|"data_stale";
  severity: "info" | "warning" | "critical";
  station_id?: string; depot_id?: string; route_id?: string; fuel?: Fuel; message: string;
};
type Recommendation = {
  id: number; tick: number; created_at: string;
  status: "pending"|"approved"|"rejected"|"submitted"|"failed"|"expired";
  station_id: string; depot_id: string; route_id: string; fuel: Fuel; quantity: number;
  reason: string;                                  // one line, e.g. "Diesel stockout in 6.2h"
  signals: { name: string; value: number | string; unit?: string }[];
  constraints: string[];                           // e.g. "route max 7000 L", "depot dispatch left 5000 L"
  impact: { risk_before: number; risk_after: number;
            hours_before: number | null; hours_after: number | null };
  confidence: number;                              // 0..1, < 0.6 means needs human review
  alternatives: { depot_id: string; route_id: string; quantity: number; note: string }[];
  engine: "lp" | "greedy";
  explanation: string; explanation_source: "llm" | "template";
};
type Decision = {
  id: number; recommendation_id: number | null; created_at: string;
  actor: string; mode: "manual" | "auto"; action: "approve" | "reject" | "cancel";
  allocation_id: number | null; idempotency_key: string | null;
  allocation_status: "PENDING"|"IN_TRANSIT"|"ARRIVED"|"FAILED"|"CANCELLED"|null;
  error_code: string | null; note?: string;
};
```

## 3. Python intel interfaces (`backend/app/intel/`, pure functions)
```python
# Snapshot lives in app/sim/models.py (owner Ragib). Fields: tick, sim_time, stale,
# depots, stations, routes, supply_arrivals, events, allocations, demand_history.
def forecast(snap: Snapshot, horizon: int = 16) -> dict[tuple[str, Fuel], Forecast]  # Forecast(mean, std, source, version)
def assess_risk(snap: Snapshot, fc: dict) -> list[Risk]     # Risk(station_id, fuel, hours_to_stockout, p_stockout, level, projected)
def detect(prev: Snapshot | None, snap: Snapshot, fc: dict) -> list[AlertIn]
def plan(snap: Snapshot, risks: list[Risk], fc: dict) -> list[RecommendationIn]  # LP with greedy fallback, never raises
def explain(rec: RecommendationIn, snap: Snapshot) -> tuple[str, Literal["llm", "template"]]  # owner Saif
```
Pipeline, called once per tick by `app/pipeline.py` (owner Ragib): snapshot → forecast → assess_risk → detect → plan → explain → save → SSE.
