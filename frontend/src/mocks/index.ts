// In-memory mock backend, used when NEXT_PUBLIC_USE_MOCKS=true (`pnpm dev`). Follows docs/CONTRACTS.md §1,
// including roles and error codes, so pages behave the same against the real backend.
// Role: NEXT_PUBLIC_MOCK_ROLE=viewer|operator|admin (default operator).
import { ApiError } from "../api/client";
import type { Decision, Me, Mode, Role, StationForecast, Fuel } from "../lib/types";
import * as data from "./data";

const LATENCY_MS = 150;
const envRole = process.env.NEXT_PUBLIC_MOCK_ROLE as Role | undefined;

const db = {
  me: { username: "mock-user", role: envRole ?? "operator" } as Me | null,
  mode: "manual" as Mode,
  state: structuredClone(data.state),
  alerts: structuredClone(data.alerts),
  recommendations: structuredClone(data.recommendations),
  decisions: structuredClone(data.decisions),
  nextId: { decision: 6, allocation: 5 },
};

const RANK: Record<Role, number> = { viewer: 0, operator: 1, admin: 2 };
function requireRole(role: Role): Me {
  if (!db.me) throw new ApiError(401, "UNAUTHORIZED", "Not logged in");
  if (RANK[db.me.role] < RANK[role]) throw new ApiError(403, "FORBIDDEN", `Needs role ${role}`);
  return db.me;
}

function body<T>(init?: RequestInit): Partial<T> {
  try { return init?.body ? (JSON.parse(String(init.body)) as Partial<T>) : {}; } catch { return {}; }
}

function addDecision(d: Omit<Decision, "id" | "created_at">): Decision {
  const decision: Decision = { id: db.nextId.decision++, created_at: new Date().toISOString(), ...d };
  db.decisions.unshift(decision);
  return decision;
}

function approve(id: number, updatedTick: number | undefined): Decision {
  const me = requireRole("operator");
  const rec = db.recommendations.find((r) => r.id === id);
  if (!rec) throw new ApiError(404, "NOT_FOUND", "Recommendation not found");
  if (rec.status !== "pending") throw new ApiError(409, "NOT_PENDING", `Recommendation is ${rec.status}`);
  if (updatedTick !== undefined && updatedTick !== rec.updated_tick) {
    throw new ApiError(409, "REC_CHANGED", "Recommendation changed, please review again");
  }
  const key = `fuelops-r${rec.id}-t${rec.updated_tick}`;
  const route = db.state.routes.find((r) => r.id === rec.route_id);
  if (route && route.status !== "AVAILABLE") {  // mirrors the sim rejecting it: a Decision, not an API error
    rec.status = "failed";
    return addDecision({ recommendation_id: rec.id, actor: me.username, mode: "manual", action: "approve",
      allocation_id: null, idempotency_key: key, allocation_status: null, error_code: "ROUTE_DISRUPTED",
      note: `Route ${route.id} is ${route.status}` });
  }
  const allocationId = db.nextId.allocation++;
  db.state.in_transit.unshift({
    id: allocationId, idempotency_key: key, source_depot_id: rec.depot_id, destination_station_id: rec.station_id,
    route_id: rec.route_id, fuel_type: rec.fuel, quantity: rec.quantity, created_tick: db.state.tick,
    departure_tick: null, expected_arrival_tick: null, actual_arrival_tick: null, status: "PENDING", failure_reason: null,
  });
  rec.status = "submitted";
  return addDecision({ recommendation_id: rec.id, actor: me.username, mode: "manual", action: "approve",
    allocation_id: allocationId, idempotency_key: key, allocation_status: "PENDING", error_code: null });
}

function reject(id: number, reason: string): Decision {
  const me = requireRole("operator");
  const rec = db.recommendations.find((r) => r.id === id);
  if (!rec) throw new ApiError(404, "NOT_FOUND", "Recommendation not found");
  if (rec.status !== "pending") throw new ApiError(409, "NOT_PENDING", `Recommendation is ${rec.status}`);
  rec.status = "rejected";
  return addDecision({ recommendation_id: rec.id, actor: me.username, mode: "manual", action: "reject",
    allocation_id: null, idempotency_key: null, allocation_status: null, error_code: null, note: reason || null });
}

function cancel(allocationId: number): Decision {
  const me = requireRole("operator");
  const alloc = db.state.in_transit.find((a) => a.id === allocationId);
  if (!alloc) throw new ApiError(404, "ALLOCATION_NOT_FOUND", "Allocation not found");
  if (alloc.status !== "PENDING") throw new ApiError(409, "CANNOT_CANCEL", `Allocation is ${alloc.status}`);
  db.state.in_transit = db.state.in_transit.filter((a) => a.id !== allocationId);
  for (const d of db.decisions) if (d.allocation_id === allocationId) d.allocation_status = "CANCELLED";
  return addDecision({ recommendation_id: null, actor: me.username, mode: "manual", action: "cancel",
    allocation_id: allocationId, idempotency_key: null, allocation_status: "CANCELLED", error_code: null });
}

/** Believable demand history + forecast band + projected inventory for one station/fuel. */
function forecast(stationId: string, fuel: Fuel): StationForecast {
  const st = db.state.stations.find((s) => s.id === stationId);
  if (!st || !(fuel in st.capacity)) throw new ApiError(404, "NOT_FOUND", "Unknown station/fuel or no data yet");
  const profile = st.demand_profile ?? "";
  const perTick = (tick: number, mult: number) =>
    (data.dailyDemand(profile, fuel) / 96) * data.hourFactor(profile, Math.floor((tick % 96) / 4)) * mult;
  const now = db.state.tick;
  const history = Array.from({ length: 48 }, (_, i) => {
    const tick = now - 47 + i;
    const mult = tick >= 36 ? st.demand_multiplier : 1;
    const demand = Math.round(perTick(tick, mult) * (1 + 0.08 * Math.sin(tick * 1.7)) * 10) / 10;
    return { tick, demand, served: demand, unmet: 0 };
  });
  const inbound = new Map<number, number>();
  for (const a of db.state.in_transit) {
    if (a.destination_station_id === stationId && a.fuel_type === fuel) {
      const route = db.state.routes.find((r) => r.id === a.route_id);
      const eta = a.expected_arrival_tick ?? now + 1 + (route?.transit_ticks ?? 2);
      inbound.set(eta, (inbound.get(eta) ?? 0) + a.quantity);
    }
  }
  // Calibrate like the real forecast does, so the projection crosses zero where the station's risk says it will.
  const raw = Array.from({ length: 32 }, (_, i) => perTick(now + 1 + i, st.demand_multiplier));
  const hts = st.risk[fuel]?.hours_to_stockout;
  let calib = 1.1;
  if (hts != null) {
    const k = Math.max(1, Math.round(hts * 4));
    let supply = st.inventory[fuel] ?? 0;
    inbound.forEach((q, t) => { if (t <= now + k) supply += q; });
    calib = supply / raw.slice(0, k).reduce((a, b) => a + b, 0);
  }
  let level = st.inventory[fuel] ?? 0;
  const fc: StationForecast["forecast"] = [];
  const projection: StationForecast["projection"] = [];
  for (let k = 1; k <= 32; k++) {
    const tick = now + k;
    const mean = raw[k - 1] * calib;
    const sd = mean * 0.1 * Math.sqrt(k);
    fc.push({ tick, mean, lo: Math.max(mean - 1.28 * sd, 0), hi: mean + 1.28 * sd });
    level = level + (inbound.get(tick) ?? 0) - mean;
    projection.push({ tick, inventory: level });
  }
  return { station_id: stationId, fuel, history, forecast: fc, projection,
    model: { source: "model", version: "profile-calib-0.1", mae: 3.8 } };
}

function route(method: string, path: string, query: URLSearchParams, init?: RequestInit): unknown {
  const match = (re: RegExp) => path.match(re);
  let m: RegExpMatchArray | null;

  if (method === "GET") {
    if (path === "/health") return data.health;
    if (path === "/auth/me") { if (!db.me) throw new ApiError(401, "UNAUTHORIZED", "Not logged in"); return db.me; }
    requireRole("viewer");
    if (path === "/state") return db.state;
    if (path === "/alerts") return db.alerts.filter((a) => query.get("active") !== "true" || a.resolved_at === null);
    if (path === "/incidents/summary") return data.incidentSummary;
    if (path === "/recommendations") {
      const status = query.get("status") ?? "pending";
      return db.recommendations.filter((r) => status === "all" || r.status === status);
    }
    if (path === "/decisions") return db.decisions.slice(0, Number(query.get("limit") ?? 50));
    if (path === "/settings/mode") return { mode: db.mode };
    if ((m = match(/^\/stations\/([^/]+)\/forecast$/))) return forecast(m[1], (query.get("fuel") ?? "DIESEL") as Fuel);
    if (path === "/chaos/status") { requireRole("admin"); return { faults: [], events: [] }; }
  }
  if (method === "POST") {
    if (path === "/auth/login") {
      const { username } = body<{ username: string; password: string }>(init);
      if (!username) throw new ApiError(422, "VALIDATION_ERROR", "username is required");
      db.me = { username, role: envRole ?? "operator" };
      return db.me;
    }
    if (path === "/auth/logout") { const me = db.me; db.me = null; return me; }
    if ((m = match(/^\/recommendations\/(\d+)\/approve$/))) return approve(Number(m[1]), body<{ updated_tick: number }>(init).updated_tick);
    if ((m = match(/^\/recommendations\/(\d+)\/reject$/))) return reject(Number(m[1]), body<{ reason: string }>(init).reason ?? "");
    if ((m = match(/^\/allocations\/(\d+)\/cancel$/))) return cancel(Number(m[1]));
    if ((m = match(/^\/chaos\/(event|fault|clear)$/))) { requireRole("admin"); return { status: "ok", mock: true, action: m[1] }; }
  }
  if (method === "PUT" && path === "/settings/mode") {
    requireRole("admin");
    const { mode } = body<{ mode: Mode }>(init);
    if (mode !== "manual" && mode !== "auto") throw new ApiError(422, "VALIDATION_ERROR", "mode must be manual or auto");
    db.mode = mode;
    return { mode };
  }
  throw new ApiError(404, "NOT_FOUND", `No mock for ${method} ${path}`);
}

export async function mockApi<T>(pathWithQuery: string, init?: RequestInit): Promise<T> {
  await new Promise((r) => setTimeout(r, LATENCY_MS));
  const url = new URL(pathWithQuery, "http://mock");
  const result = route((init?.method ?? "GET").toUpperCase(), url.pathname, url.searchParams, init);
  return structuredClone(result) as T;  // callers never share references with the mock db
}
