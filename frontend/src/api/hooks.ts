import { useEffect } from "react";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { api } from "./client";
import type { Alert, Decision, Health, Recommendation, State, StationForecast } from "../lib/types";

export const useHealth = () => useQuery({ queryKey: ["health"], queryFn: () => api<Health>("/health") });
export const useAppState = () => useQuery({ queryKey: ["state"], queryFn: () => api<State>("/state") });
export const useAlerts = (active = true) =>
  useQuery({ queryKey: ["alerts", active], queryFn: () => api<Alert[]>(`/alerts?active=${active}`) });
export const useRecommendations = (status = "pending") =>
  useQuery({ queryKey: ["recommendations", status], queryFn: () => api<Recommendation[]>(`/recommendations?status=${status}`) });
export const useDecisions = () => useQuery({ queryKey: ["decisions"], queryFn: () => api<Decision[]>("/decisions") });
export const useStationForecast = (id: string, fuel: string) =>
  useQuery({ queryKey: ["forecast", id, fuel], queryFn: () => api<StationForecast>(`/stations/${id}/forecast?fuel=${fuel}`) });

export function useDecide() {
  const qc = useQueryClient();
  return useMutation({
    mutationFn: ({ id, action, reason }: { id: number; action: "approve" | "reject"; reason?: string }) =>
      api<Decision>(`/recommendations/${id}/${action}`, {
        method: "POST", body: action === "reject" ? JSON.stringify({ reason: reason ?? "" }) : undefined,
      }),
    onSettled: () => qc.invalidateQueries(),
  });
}

/** Backend SSE → refetch. The stream is only a hint; data always comes from REST. */
export function useLiveUpdates() {
  const qc = useQueryClient();
  useEffect(() => {
    let es: EventSource | null = null;
    let retry: ReturnType<typeof setTimeout>;
    const connect = () => {
      es = new EventSource("/api/stream");
      const refresh = () => qc.invalidateQueries();
      ["state.updated", "alert.created", "recommendation.created", "decision.updated", "health.changed"]
        .forEach((e) => es!.addEventListener(e, refresh));
      es.onerror = () => { es?.close(); retry = setTimeout(connect, 3000); };
    };
    connect();
    return () => { es?.close(); clearTimeout(retry); };
  }, [qc]);
}
