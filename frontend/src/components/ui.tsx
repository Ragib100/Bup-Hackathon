// Small presentational building blocks shared by pages. No data fetching here.
import { ApiError } from "../api/client";
import { levelColor, liters, pct } from "../lib/format";
import type { Level } from "../lib/types";

export function Card({ title, right, children, className = "" }: {
  title?: React.ReactNode; right?: React.ReactNode; children: React.ReactNode; className?: string;
}) {
  return (
    <section className={`rounded-lg border border-slate-200 bg-white p-4 ${className}`}>
      {(title || right) && (
        <div className="mb-3 flex items-center justify-between gap-2">
          <h3 className="truncate text-sm font-semibold">{title}</h3>
          {right}
        </div>
      )}
      {children}
    </section>
  );
}

// Sim statuses are strings; unknown values (another simulator version) fall back to grey.
const BADGE: Record<string, string> = {
  OPEN: "bg-ok/15 text-ok", AVAILABLE: "bg-ok/15 text-ok", ARRIVED: "bg-ok/15 text-ok", RUNNING: "bg-ok/15 text-ok",
  CONSTRAINED: "bg-watch/15 text-watch", DELAYED: "bg-watch/15 text-watch", PAUSED: "bg-watch/15 text-watch",
  OUTAGE: "bg-critical/15 text-critical", DISRUPTED: "bg-critical/15 text-critical", FAILED: "bg-critical/15 text-critical",
  IN_TRANSIT: "bg-accent/15 text-accent", APPROVED: "bg-accent/15 text-accent", SUBMITTED: "bg-ok/15 text-ok",
};

export function StatusBadge({ status }: { status: string }) {
  return (
    <span className={`shrink-0 rounded px-1.5 py-0.5 text-[11px] font-medium tracking-wide ${BADGE[status] ?? "bg-slate-100 text-slate-600"}`}>
      {status}
    </span>
  );
}

/** Fill bar for one fuel: label, bar (% of capacity), liters, and an optional right-hand note. */
export function InventoryBar({ label, inventory, capacity, level, note }: {
  label: string; inventory: number; capacity: number; level?: Level; note?: React.ReactNode;
}) {
  const ratio = capacity > 0 ? Math.min(Math.max(inventory / capacity, 0), 1) : 0;
  return (
    <div className="text-xs">
      <div className="mb-1 flex justify-between gap-2">
        <span className="font-medium text-slate-700">{label}</span>
        <span className="text-slate-500">{note}</span>
      </div>
      <div className="h-2 overflow-hidden rounded-full bg-slate-100" title={`${liters(inventory)} of ${liters(capacity)}`}>
        <div className={`h-full rounded-full ${level ? levelColor[level] : "bg-slate-400"}`} style={{ width: pct(ratio) }} />
      </div>
      <div className="mt-0.5 flex justify-between text-slate-500">
        <span className="font-mono">{liters(inventory)}</span>
        <span>{pct(ratio)}</span>
      </div>
    </div>
  );
}

export function Kpi({ label, value, hint, tone }: { label: string; value: React.ReactNode; hint?: string; tone?: Level }) {
  const color = tone === "critical" ? "text-critical" : tone === "watch" ? "text-watch" : "text-slate-900";
  return (
    <div className="rounded-lg border border-slate-200 bg-white px-4 py-3">
      <div className="text-xs text-slate-500">{label}</div>
      <div className={`mt-1 font-mono text-2xl font-semibold ${color}`}>{value}</div>
      {hint && <div className="mt-0.5 text-xs text-slate-400">{hint}</div>}
    </div>
  );
}

/** Marks text written by the LLM vs. the template fallback. */
export function SourceTag({ source }: { source: "llm" | "template" }) {
  return (
    <span className={`rounded px-1.5 py-0.5 text-[11px] font-medium tracking-wide ${source === "llm" ? "bg-accent/15 text-accent" : "bg-slate-100 text-slate-600"}`}
      title={source === "llm" ? "Written by the LLM" : "LLM unavailable: built from a template"}>
      {source === "llm" ? "LLM" : "TEMPLATE"}
    </span>
  );
}

/** Loading / error placeholder so every page shows *something* while data is missing.
 *  NO_DATA (backend just started, no simulator snapshot yet) is a normal wait, not an error. */
export function QueryState({ isLoading, error, notFound }: { isLoading: boolean; error: unknown; notFound?: string }) {
  if (isLoading) return <p className="text-sm text-slate-500">Loading…</p>;
  if (error instanceof ApiError && error.code === "NO_DATA") {
    return <p className="text-sm text-slate-500">Waiting for the first simulator snapshot… (is the simulator running? try <code>make sim-run</code>)</p>;
  }
  if (notFound && error instanceof ApiError && error.status === 404) return <p className="text-sm text-slate-500">{notFound}</p>;
  if (error) {
    return (
      <p className="rounded border border-critical/30 bg-critical/10 p-3 text-sm text-critical">
        Could not load data: {error instanceof Error ? error.message : String(error)}
      </p>
    );
  }
  return null;
}
