import { useEffect, useState } from "react";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { api, USE_MOCKS } from "./client";
import {
  STREAM_EVENTS,
  type Alert, type Decision, type Fuel, type Health, type IncidentSummary, type Me, type Mode,
  type Recommendation, type RecommendationStatus, type State, type StationForecast,
} from "../lib/types";

const post = (body?: unknown): RequestInit => ({ method: "POST", body: body === undefined ? undefined : JSON.stringify(body) });

// --- reads ---------------------------------------------------------------------------------------
export const useHealth = () => useQuery({ queryKey: ["health"], queryFn: () => api<Health>("/health") });
export const useAppState = () => useQuery({ queryKey: ["state"], queryFn: () => api<State>("/state") });
export const useAlerts = (active = true) =>
  useQuery({ queryKey: ["alerts", active], queryFn: () => api<Alert[]>(`/alerts?active=${active}`) });
export const useIncidentSummary = () =>
  useQuery({ queryKey: ["incident-summary"], queryFn: () => api<IncidentSummary>("/incidents/summary") });
export const useRecommendations = (status: RecommendationStatus | "all" = "pending") =>
  useQuery({ queryKey: ["recommendations", status], queryFn: () => api<Recommendation[]>(`/recommendations?status=${status}`) });
export const useDecisions = (limit = 50) =>
  useQuery({ queryKey: ["decisions", limit], queryFn: () => api<Decision[]>(`/decisions?limit=${limit}`) });
/** Waits until both id and fuel are known (the station page learns its fuels from /state). */
export const useStationForecast = (id: string, fuel: Fuel | undefined) =>
  useQuery({
    queryKey: ["forecast", id, fuel], enabled: Boolean(id && fuel),
    queryFn: () => api<StationForecast>(`/stations/${encodeURIComponent(id)}/forecast?fuel=${fuel}`),
  });
export const useMe = () =>
  useQuery({ queryKey: ["me"], queryFn: () => api<Me>("/auth/me"), retry: false, refetchInterval: false });
export const useMode = () => useQuery({ queryKey: ["mode"], queryFn: () => api<{ mode: Mode }>("/settings/mode") });

// --- writes (every write refetches everything; the backend is the source of truth) ----------------
function useWrite<V, R>(fn: (v: V) => Promise<R>) {
  const qc = useQueryClient();
  return useMutation({ mutationFn: fn, onSettled: () => qc.invalidateQueries() });
}

/** Sends the updated_tick the operator saw; the backend answers 409 REC_CHANGED if the card changed since. */
export const useApprove = () =>
  useWrite((rec: Pick<Recommendation, "id" | "updated_tick">) =>
    api<Decision>(`/recommendations/${rec.id}/approve`, post({ updated_tick: rec.updated_tick })));
export const useReject = () =>
  useWrite(({ id, reason }: { id: number; reason: string }) => api<Decision>(`/recommendations/${id}/reject`, post({ reason })));
export const useCancelAllocation = () =>
  useWrite((allocationId: number) => api<Decision>(`/allocations/${allocationId}/cancel`, post()));
export const useSetMode = () =>
  useWrite((mode: Mode) => api<{ mode: Mode }>("/settings/mode", { method: "PUT", body: JSON.stringify({ mode }) }));

// --- auth (SA-03): the session is an httpOnly cookie, so the UI only ever sees Me ----------------
export function useLogin() {
  const qc = useQueryClient();
  return useMutation({
    mutationFn: (body: { username: string; password: string }) => api<Me>("/auth/login", post(body)),
    onSuccess: (me) => { qc.clear(); qc.setQueryData(["me"], me); },
  });
}
export function useLogout() {
  const qc = useQueryClient();
  return useMutation({ mutationFn: () => api<Me>("/auth/logout", post()), onSettled: () => qc.clear() });
}

// --- chaos (admin only; proxies to the simulator's /admin, never used in the decision path) --------
export type ChaosEvent = { type: string; start_tick: number; duration_ticks: number; parameters: Record<string, unknown> };
export type ChaosFault = { type: string; duration_seconds: number; parameters: Record<string, unknown> };
export type ChaosStatus = {
  faults: { id: number; type: string; end_wall_time?: string; parameters: Record<string, unknown> }[];
  events: { id: number | string; type: string; start_tick: number; end_tick: number | null; status: string; parameters: Record<string, unknown> }[];
};
/** Active faults + scheduled/active events (admin only). */
export const useChaosStatus = (enabled: boolean) =>
  useQuery({ queryKey: ["chaos-status"], queryFn: () => api<ChaosStatus>("/chaos/status"), enabled });
export const useChaosEvent = () => useWrite((e: ChaosEvent) => api<unknown>("/chaos/event", post(e)));
export const useChaosFault = () => useWrite((f: ChaosFault) => api<unknown>("/chaos/fault", post(f)));
export const useChaosClear = () => useWrite(() => api<unknown>("/chaos/clear", post()));

// --- live updates ----------------------------------------------------------------------------------
export type LiveStatus = "live" | "connecting" | "mock";
const REFRESH_EVERY_MS = 1000; // the sim can tick several times per second; refetch at most once a second
const BACKOFF_MS = [1000, 2000, 5000, 10000, 30000];

/** Backend SSE → refetch. The stream is only a hint; data always comes from REST (and 5s polling
 *  keeps working while the stream is down). Reconnects with backoff. Off in mock mode. */
export function useLiveUpdates(): LiveStatus {
  const qc = useQueryClient();
  const [status, setStatus] = useState<LiveStatus>(USE_MOCKS ? "mock" : "connecting");
  useEffect(() => {
    if (USE_MOCKS) return;
    let es: EventSource | null = null;
    let retry: ReturnType<typeof setTimeout> | undefined;
    let pending: ReturnType<typeof setTimeout> | undefined;
    let last = 0;
    let attempt = 0;
    const refresh = () => {
      if (pending) return;
      const wait = Math.max(0, last + REFRESH_EVERY_MS - Date.now());
      pending = setTimeout(() => { pending = undefined; last = Date.now(); qc.invalidateQueries(); }, wait);
    };
    const connect = () => {
      es = new EventSource("/api/stream");
      es.onopen = () => { attempt = 0; setStatus("live"); refresh(); }; // no replay on reconnect: re-GET everything
      STREAM_EVENTS.forEach((e) => es!.addEventListener(e, refresh));
      es.onerror = () => {
        es?.close();
        setStatus("connecting");
        retry = setTimeout(connect, BACKOFF_MS[Math.min(attempt++, BACKOFF_MS.length - 1)]);
      };
    };
    connect();
    return () => { es?.close(); clearTimeout(retry); clearTimeout(pending); };
  }, [qc]);
  return status;
}
