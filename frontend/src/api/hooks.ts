import { useEffect } from "react";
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
function useWrite<V>(fn: (v: V) => Promise<unknown>) {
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

/** Backend SSE → refetch. The stream is only a hint; data always comes from REST. Off in mock mode. */
export function useLiveUpdates() {
  const qc = useQueryClient();
  useEffect(() => {
    if (USE_MOCKS) return;
    let es: EventSource | null = null;
    let retry: ReturnType<typeof setTimeout>;
    const connect = () => {
      es = new EventSource("/api/stream");
      const refresh = () => qc.invalidateQueries();
      STREAM_EVENTS.forEach((e) => es!.addEventListener(e, refresh));
      es.onerror = () => { es?.close(); retry = setTimeout(connect, 3000); };
    };
    connect();
    return () => { es?.close(); clearTimeout(retry); };
  }, [qc]);
}
