"use client";
// Recommendation cards + approve/reject with confirm, stale-card (REC_CHANGED) handling, and sim-rejection display (AR-04).
import { useState } from "react";
import Link from "next/link";
import { ApiError } from "../../../api/client";
import { useAppState, useApprove, useMe, useRecommendations, useReject } from "../../../api/hooks";
import { ConfirmDialog } from "../../../components/ConfirmDialog";
import { Card, QueryState, SourceTag, StatusBadge } from "../../../components/ui";
import { hours, liters, pct, title } from "../../../lib/format";
import { hasRole } from "../../../lib/roles";
import type { Decision, Recommendation, State } from "../../../lib/types";

/** Below this confidence the card is flagged for extra human review (BRIEF: low confidence → human review). */
const REVIEW_BELOW = 0.6;

type Outcome = { rec: Recommendation; decision: Decision; reason?: string };
type Lookup = { name: (id: string) => string; state?: State };

export default function Recommendations() {
  const [tab, setTab] = useState<"pending" | "history">("pending");
  const [outcomes, setOutcomes] = useState<Record<number, Outcome>>({});
  const pending = useRecommendations("pending");
  const all = useRecommendations("all");
  const state = useAppState();
  const me = useMe();
  const canAct = hasRole(me.data, "operator");

  const names = new Map<string, string>([...(state.data?.depots ?? []), ...(state.data?.stations ?? [])].map((e) => [e.id, e.name]));
  const lookup: Lookup = { name: (id) => names.get(id) ?? id, state: state.data };

  // Most urgent first. Cards just approved/rejected stay on screen (with their outcome) until dismissed.
  // A decided card is never shown with buttons again, even before the refetch removes it from "pending".
  const open = (pending.data ?? []).filter((r) => !outcomes[r.id])
    .sort((a, b) => (b.impact.risk_before ?? 0) - (a.impact.risk_before ?? 0));
  const decided = Object.values(outcomes);
  const history = (all.data ?? []).filter((r) => r.status !== "pending").sort((a, b) => b.updated_tick - a.updated_tick || b.id - a.id);
  const dismiss = (id: number) => setOutcomes((o) => { const next = { ...o }; delete next[id]; return next; });

  return (
    <div className="space-y-4">
      <div className="flex items-baseline justify-between">
        <h1 className="text-xl font-semibold">Recommendations</h1>
        <span className="text-xs text-slate-500">
          Simulated data{me.data && !canAct && " · view only (your role is viewer)"}
        </span>
      </div>

      <div className="flex gap-1 border-b border-slate-200">
        {(["pending", "history"] as const).map((t) => (
          <button key={t} onClick={() => setTab(t)}
            className={`-mb-px border-b-2 px-4 py-2 text-sm ${tab === t ? "border-accent font-medium text-accent" : "border-transparent text-slate-600 hover:text-slate-900"}`}>
            {title(t)}{t === "pending" && pending.data ? ` (${pending.data.length})` : ""}
          </button>
        ))}
      </div>

      {tab === "pending" ? (
        !pending.data ? <QueryState isLoading={pending.isLoading} error={pending.error} /> : (
          <div className="space-y-3">
            {decided.map((o) => (
              <RecCard key={`done-${o.rec.id}`} rec={{ ...o.rec, status: statusAfter(o.decision) }} lookup={lookup} compact
                outcome={o} onDismiss={() => dismiss(o.rec.id)} />
            ))}
            {open.length === 0 && decided.length === 0 && (
              <p className="rounded-lg border border-slate-200 bg-white p-6 text-center text-sm text-slate-500">
                No pending recommendations. Every station is covered for now.
              </p>
            )}
            {open.map((r) => (
              <RecCard key={r.id} rec={r} lookup={lookup} canAct={canAct}
                onDecided={(decision, reason) => setOutcomes((o) => ({ ...o, [r.id]: { rec: r, decision, reason } }))} />
            ))}
          </div>
        )
      ) : (
        !all.data ? <QueryState isLoading={all.isLoading} error={all.error} /> : (
          <div className="space-y-3">
            {history.length === 0 && <p className="text-sm text-slate-500">No decided recommendations yet.</p>}
            {history.map((r) => <RecCard key={r.id} rec={r} lookup={lookup} compact />)}
          </div>
        )
      )}
    </div>
  );
}

/** Status the recommendation has after this decision (the refetch confirms it; this avoids showing a stale "pending"). */
function statusAfter(d: Decision): Recommendation["status"] {
  if (d.action === "reject") return "rejected";
  return d.error_code ? "failed" : "submitted";
}

function errorText(e: unknown): { text: string; tone: "watch" | "critical" } {
  if (e instanceof ApiError) {
    if (e.code === "REC_CHANGED") return { text: "Recommendation changed, please review again.", tone: "watch" };
    if (e.code === "NOT_PENDING") return { text: `Already handled: ${e.message}`, tone: "watch" };
    if (e.code === "FORBIDDEN" || e.code === "UNAUTHORIZED") return { text: "Your role is not allowed to do this.", tone: "critical" };
    return { text: `${e.code}: ${e.message}`, tone: "critical" };
  }
  return { text: String(e), tone: "critical" };
}

function RecCard({ rec, lookup, canAct = false, compact = false, outcome, onDecided, onDismiss }: {
  rec: Recommendation; lookup: Lookup; canAct?: boolean; compact?: boolean;
  outcome?: Outcome; onDecided?: (d: Decision, reason?: string) => void; onDismiss?: () => void;
}) {
  const approve = useApprove();
  const reject = useReject();
  const [dialog, setDialog] = useState<"approve" | "reject" | null>(null);
  const [notice, setNotice] = useState<{ text: string; tone: "watch" | "critical" } | null>(null);
  const busy = approve.isPending || reject.isPending;

  const { name, state } = lookup;
  const station = state?.stations.find((s) => s.id === rec.station_id);
  const route = state?.routes.find((r) => r.id === rec.route_id);
  const inventory = station?.inventory[rec.fuel] ?? rec.signals.find((s) => /current inventory/i.test(s.name))?.value;
  const demand = rec.signals.find((s) => /expected demand/i.test(s.name));
  const { risk_before, risk_after, hours_before, hours_after } = rec.impact;
  const lowConfidence = rec.confidence < REVIEW_BELOW;

  const doApprove = () => {
    setDialog(null); setNotice(null);
    // updated_tick = the version the operator is looking at; the backend answers 409 REC_CHANGED if it moved on.
    approve.mutate({ id: rec.id, updated_tick: rec.updated_tick }, { onSuccess: (d) => onDecided?.(d), onError: (e) => setNotice(errorText(e)) });
  };
  const doReject = (reason: string) => {
    setDialog(null); setNotice(null);
    reject.mutate({ id: rec.id, reason }, { onSuccess: (d) => onDecided?.(d, reason), onError: (e) => setNotice(errorText(e)) });
  };

  return (
    <Card className={lowConfidence && !compact && !outcome ? "border-watch/60" : ""}>
      {/* Header: what, where, and the one-line reason */}
      <div className="flex flex-wrap items-center gap-2">
        <Link href={`/stations/${encodeURIComponent(rec.station_id)}`} className="font-semibold hover:text-accent">
          {name(rec.station_id)}
        </Link>
        <span className="text-slate-400">·</span>
        <span className="font-medium">{title(rec.fuel)}</span>
        {(compact || outcome) && <StatusBadge status={rec.status.toUpperCase()} />}
        {lowConfidence && !compact && <span className="rounded bg-watch/15 px-1.5 py-0.5 text-[11px] font-medium text-watch">NEEDS REVIEW</span>}
        <span className="ml-auto flex items-center gap-2 text-xs text-slate-400">
          <span className="rounded bg-slate-100 px-1.5 py-0.5 font-medium text-slate-600"
            title={rec.engine === "lp" ? "Optimizer (linear program)" : "Greedy fallback planner"}>
            {rec.engine === "lp" ? "LP" : "GREEDY"}
          </span>
          #{rec.id} · tick {rec.updated_tick}
        </span>
      </div>
      <p className={`mt-1 text-sm font-medium ${(risk_before ?? 0) >= 0.5 ? "text-critical" : "text-watch"}`}>{rec.reason}</p>

      {/* The brief's one-line story: inventory, demand → action → risk before/after */}
      <div className="mt-3 grid gap-3 text-sm sm:grid-cols-2 lg:grid-cols-4">
        <Fact label="Current inventory" value={typeof inventory === "number" ? liters(inventory) : "–"} />
        <Fact label={demand?.name ?? "Expected demand"} value={typeof demand?.value === "number" ? liters(demand.value) : String(demand?.value ?? "–")} />
        <Fact label="Send" value={liters(rec.quantity)}
          hint={`from ${name(rec.depot_id)}${route ? ` · ${route.transit_ticks} ticks transit` : ""}`} />
        <Fact label="Stockout risk"
          value={<>{risk_before != null ? pct(risk_before) : "–"} <span className="text-slate-400">→</span> <span className="text-ok">{risk_after != null ? pct(risk_after) : "–"}</span></>}
          hint={hours_before != null || hours_after != null ? `runs out in ${hours(hours_before)} → ${hours_after != null ? hours(hours_after) : "not in window"}` : undefined} />
      </div>

      {!compact && (
        <>
          <div className="mt-3 flex items-center gap-3 text-xs">
            <span className="w-20 shrink-0 text-slate-500">Confidence</span>
            <div className="h-2 flex-1 overflow-hidden rounded-full bg-slate-100">
              <div className={`h-full rounded-full ${lowConfidence ? "bg-watch" : "bg-accent"}`} style={{ width: pct(rec.confidence) }} />
            </div>
            <span className={`w-10 text-right font-mono ${lowConfidence ? "text-watch" : ""}`}>{pct(rec.confidence)}</span>
          </div>

          {rec.explanation && (
            <div className="mt-3 rounded bg-slate-50 p-3 text-sm leading-relaxed text-slate-700">
              <div className="mb-1 flex justify-between text-xs text-slate-500"><span>Why</span><SourceTag source={rec.explanation_source} /></div>
              {rec.explanation}
            </div>
          )}

          <div className="mt-3 grid gap-3 text-xs lg:grid-cols-2">
            {rec.signals.length > 0 && (
              <div>
                <div className="mb-1 font-medium text-slate-500">Signals</div>
                <ul className="grid grid-cols-2 gap-x-4 gap-y-0.5">
                  {rec.signals.map((s) => (
                    <li key={s.name} className="flex justify-between gap-2">
                      <span className="text-slate-600">{s.name}</span>
                      <span className="font-mono">{typeof s.value === "number" ? s.value.toLocaleString() : s.value}{s.unit ? ` ${s.unit}` : ""}</span>
                    </li>
                  ))}
                </ul>
              </div>
            )}
            {rec.constraints.length > 0 && (
              <div>
                <div className="mb-1 font-medium text-slate-500">Constraints</div>
                <div className="flex flex-wrap gap-1">
                  {rec.constraints.map((c) => <span key={c} className="rounded bg-slate-100 px-1.5 py-0.5 text-slate-600">{c}</span>)}
                </div>
              </div>
            )}
          </div>

          <details className="mt-3 text-xs">
            <summary className="cursor-pointer text-slate-500 hover:text-slate-800">Alternatives ({rec.alternatives.length})</summary>
            {rec.alternatives.length === 0 ? <p className="mt-1 text-slate-500">No other feasible source.</p> : (
              <ul className="mt-1 space-y-1">
                {rec.alternatives.map((a, i) => (
                  <li key={`${a.kind}-${a.route_id ?? i}`} className="rounded border border-slate-100 px-2 py-1">
                    <span className="font-medium">
                      {a.kind === "wait" ? "Wait" : a.kind === "defer" ? `${liters(a.quantity)} one tick later`
                        : `${liters(a.quantity)} from ${a.depot_id ? name(a.depot_id) : "?"}`}
                    </span>
                    {a.risk_after != null && <span className="text-slate-500"> · risk after {pct(a.risk_after)}</span>}
                    <span className="text-slate-500"> · {a.note}</span>
                  </li>
                ))}
              </ul>
            )}
          </details>
        </>
      )}

      {notice && (
        <p className={`mt-3 rounded px-3 py-2 text-sm ${notice.tone === "watch" ? "bg-watch/10 text-watch" : "bg-critical/10 text-critical"}`}>{notice.text}</p>
      )}

      {outcome ? <OutcomeBanner o={outcome} onDismiss={onDismiss} /> : !compact && canAct && (
        <div className="mt-4 flex justify-end gap-2">
          <button disabled={busy} onClick={() => setDialog("reject")}
            className="rounded border border-slate-300 px-4 py-1.5 text-sm hover:bg-slate-50 disabled:opacity-40">Reject</button>
          <button disabled={busy} onClick={() => setDialog("approve")}
            className="rounded bg-accent px-4 py-1.5 text-sm font-medium text-white hover:bg-accent/90 disabled:opacity-40">
            {approve.isPending ? "Submitting…" : "Approve"}
          </button>
        </div>
      )}

      {dialog === "approve" && (
        <ConfirmDialog title="Approve this allocation?" confirmLabel="Approve and send" onConfirm={doApprove} onClose={() => setDialog(null)}>
          Send <b>{liters(rec.quantity)} {title(rec.fuel)}</b> from {name(rec.depot_id)} to {name(rec.station_id)}. This creates a real
          allocation in the simulator.
          {lowConfidence && <span className="mt-2 block text-watch">Confidence is low ({pct(rec.confidence)}). Check the signals first.</span>}
        </ConfirmDialog>
      )}
      {dialog === "reject" && (
        <ConfirmDialog title="Reject this recommendation?" confirmLabel="Reject" tone="critical" reasonLabel="Reason (saved in the audit log)"
          onConfirm={doReject} onClose={() => setDialog(null)} />
      )}
    </Card>
  );
}

function OutcomeBanner({ o, onDismiss }: { o: Outcome; onDismiss?: () => void }) {
  const d = o.decision;
  const [cls, text] = d.action === "reject"
    ? ["bg-slate-100 text-slate-700", `Rejected${o.reason ? `: ${o.reason}` : ""}`]
    : d.error_code
      ? ["bg-critical/10 text-critical", `Simulator rejected the allocation: ${d.error_code}${d.note ? `. ${d.note}` : ""}`]
      : ["bg-ok/10 text-ok", `Approved. Allocation #${d.allocation_id ?? "?"} is ${d.allocation_status ?? "submitted"}.`];
  return (
    <div className={`mt-4 flex items-center justify-between gap-3 rounded px-3 py-2 text-sm ${cls}`}>
      <span>{text}</span>
      <span className="flex shrink-0 gap-3 text-xs">
        <Link href="/decisions" className="underline">Decisions</Link>
        {onDismiss && <button onClick={onDismiss} className="underline">Dismiss</button>}
      </span>
    </div>
  );
}

function Fact({ label, value, hint }: { label: string; value: React.ReactNode; hint?: string }) {
  return (
    <div>
      <div className="text-xs text-slate-500">{label}</div>
      <div className="font-mono font-semibold">{value}</div>
      {hint && <div className="text-xs text-slate-500">{hint}</div>}
    </div>
  );
}
