"use client";
// Service health (AR-06): overall status, per-component table, p95 latency, error rate, breaker, stale.
import { useHealth } from "../../../api/hooks";
import { Card, Kpi, QueryState } from "../../../components/ui";
import { title } from "../../../lib/format";
import type { Health, Status3 } from "../../../lib/types";

const COMPONENTS: [keyof Health["components"], string, string][] = [
  ["backend", "Backend API", "FastAPI service answering this page"],
  ["database", "Database", "PostgreSQL: snapshots, recommendations, audit log"],
  ["simulator", "Simulator", "BUP Fuel Supply Simulator link (REST + SSE)"],
  ["forecast", "Prediction", "Demand forecast + stockout risk (falls back to the baseline)"],
  ["decision_engine", "Decision engine", "Planner (LP, falls back to greedy) + recommendation lifecycle"],
];

const STATUS: Record<Status3, { dot: string; text: string }> = {
  ok: { dot: "bg-ok", text: "text-ok" },
  degraded: { dot: "bg-watch", text: "text-watch" },
  down: { dot: "bg-critical", text: "text-critical" },
};

export default function HealthPage() {
  const health = useHealth();

  if (!health.data) {
    return (
      <div className="space-y-4">
        <h1 className="text-xl font-semibold">Health</h1>
        {health.isError
          ? <p className="rounded border border-critical/30 bg-critical/10 p-3 text-sm text-critical">
              Backend API is <b>down</b>: /api/health does not answer. Everything below it (database, simulator link, intelligence) is unknown.
            </p>
          : <QueryState isLoading={health.isLoading} error={health.error} />}
      </div>
    );
  }

  const h = health.data;
  const overall = STATUS[h.status] ?? STATUS.degraded;
  return (
    <div className="space-y-4">
      <div className="flex items-baseline justify-between">
        <h1 className="text-xl font-semibold">Health</h1>
        <span className="text-xs text-slate-500">Refreshes every 5s and on every backend event</span>
      </div>

      <div className="flex items-center gap-3 rounded-lg border border-slate-200 bg-white px-4 py-3">
        <span className={`h-3.5 w-3.5 rounded-full ${overall.dot}`} />
        <span className="text-sm">System is <b className={overall.text}>{h.status}</b></span>
        {health.isError && <span className="text-xs text-critical">(last check failed; showing the previous answer)</span>}
      </div>

      <div className="grid grid-cols-2 gap-3 lg:grid-cols-5">
        <Kpi label="p95 latency" value={`${Math.round(h.p95_ms)} ms`} hint="backend requests"
          tone={h.p95_ms > 1000 ? "critical" : h.p95_ms > 300 ? "watch" : undefined} />
        <Kpi label="Error rate" value={`${(h.error_rate * 100).toFixed(1)}%`} hint="5xx share of requests"
          tone={h.error_rate > 0.05 ? "critical" : h.error_rate > 0.01 ? "watch" : undefined} />
        <Kpi label="Simulator tick" value={h.sim_tick ?? "–"} hint="last snapshot" />
        <Kpi label="Circuit breaker" value={h.breaker.replace("_", "-")} hint="sim calls; open = paused"
          tone={h.breaker === "open" ? "critical" : h.breaker === "half_open" ? "watch" : undefined} />
        <Kpi label="Data" value={h.stale ? "stale" : "fresh"} hint="simulator stale flag" tone={h.stale ? "watch" : undefined} />
      </div>

      <Card className="p-0">
        <h3 className="px-4 pb-2 pt-3 text-sm font-semibold">Components</h3>
        <table className="w-full text-left text-sm">
          <thead className="border-y border-slate-200 text-xs text-slate-500">
            <tr>
              <th className="px-4 py-2 font-medium">Component</th>
              <th className="px-4 py-2 font-medium">Status</th>
              <th className="px-4 py-2 font-medium">Detail</th>
            </tr>
          </thead>
          <tbody>
            {COMPONENTS.map(([key, label, what]) => {
              const c = h.components[key];
              const s = c ? STATUS[c.status] ?? STATUS.degraded : null;
              return (
                <tr key={key} className="border-b border-slate-100 last:border-0">
                  <td className="px-4 py-2.5">
                    <div className="font-medium">{label}</div>
                    <div className="text-xs text-slate-500">{what}</div>
                  </td>
                  <td className="px-4 py-2.5">
                    {c && s
                      ? <span className={`flex items-center gap-2 font-medium ${s.text}`}><span className={`h-2.5 w-2.5 rounded-full ${s.dot}`} />{title(c.status)}</span>
                      : <span className="text-slate-400">unknown</span>}
                  </td>
                  <td className="px-4 py-2.5 text-slate-600">{c?.detail ?? "–"}</td>
                </tr>
              );
            })}
          </tbody>
        </table>
      </Card>
    </div>
  );
}
