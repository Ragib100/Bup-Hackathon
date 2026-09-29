"use client";
// Decision history (audit log) + allocation lifecycle + cancel while PENDING (AR-05).
import { Fragment, useState } from "react";
import Link from "next/link";
import { ApiError } from "../../../api/client";
import { useAppState, useCancelAllocation, useDecisions, useMe, useRecommendations } from "../../../api/hooks";
import { ConfirmDialog } from "../../../components/ConfirmDialog";
import { Card, QueryState, StatusBadge } from "../../../components/ui";
import { liters, title } from "../../../lib/format";
import { hasRole } from "../../../lib/roles";
import type { Decision, Recommendation, SimAllocation } from "../../../lib/types";

type What = { station_id: string; fuel: string; quantity: number } | null;

const ACTION: Record<Decision["action"], string> = {
  approve: "bg-accent/15 text-accent", reject: "bg-slate-100 text-slate-600", cancel: "bg-watch/15 text-watch",
};

function time(iso: string) {
  const t = new Date(/[zZ]|[+-]\d\d:?\d\d$/.test(iso) ? iso : `${iso}Z`);
  return Number.isNaN(t.getTime()) ? iso : t.toLocaleTimeString([], { hour: "2-digit", minute: "2-digit", second: "2-digit" });
}

export default function Decisions() {
  const decisions = useDecisions(100);
  const recs = useRecommendations("all");
  const state = useAppState();
  const me = useMe();
  const canAct = hasRole(me.data, "operator");
  const [open, setOpen] = useState<number | null>(null);

  const names = new Map<string, string>([...(state.data?.depots ?? []), ...(state.data?.stations ?? [])].map((e) => [e.id, e.name]));
  const name = (id: string) => names.get(id) ?? id;
  const recById = new Map<number, Recommendation>((recs.data ?? []).map((r) => [r.id, r]));
  const allocById = new Map<number, SimAllocation>((state.data?.in_transit ?? []).map((a) => [a.id, a]));
  // A cancel decision has no recommendation_id: find it through the approve decision of the same allocation.
  const recOfAlloc = new Map<number, number>();
  for (const d of decisions.data ?? []) if (d.allocation_id != null && d.recommendation_id != null) recOfAlloc.set(d.allocation_id, d.recommendation_id);

  const what = (d: Decision): What => {
    const alloc = d.allocation_id != null ? allocById.get(d.allocation_id) : undefined;
    if (alloc) return { station_id: alloc.destination_station_id, fuel: alloc.fuel_type, quantity: alloc.quantity };
    const recId = d.recommendation_id ?? (d.allocation_id != null ? recOfAlloc.get(d.allocation_id) : undefined);
    const rec = recId != null ? recById.get(recId) : undefined;
    return rec ? { station_id: rec.station_id, fuel: rec.fuel, quantity: rec.quantity } : null;
  };

  return (
    <div className="space-y-4">
      <div className="flex items-baseline justify-between">
        <h1 className="text-xl font-semibold">Decisions</h1>
        <span className="text-xs text-slate-500">Audit log · simulated data</span>
      </div>

      <Card className="overflow-x-auto p-0">
        {!decisions.data ? <div className="p-4"><QueryState isLoading={decisions.isLoading} error={decisions.error} /></div>
          : decisions.data.length === 0 ? <p className="p-6 text-center text-sm text-slate-500">No decisions yet.</p> : (
          <table className="w-full text-left text-sm">
            <thead className="border-b border-slate-200 text-xs text-slate-500">
              <tr>
                <th className="w-8 px-3 py-2" />
                <th className="px-3 py-2 font-medium">Time</th>
                <th className="px-3 py-2 font-medium">Actor</th>
                <th className="px-3 py-2 font-medium">Mode</th>
                <th className="px-3 py-2 font-medium">Action</th>
                <th className="px-3 py-2 font-medium">Station · fuel · qty</th>
                <th className="px-3 py-2 font-medium">Allocation</th>
                <th className="px-3 py-2 font-medium">Error</th>
                <th className="px-3 py-2" />
              </tr>
            </thead>
            <tbody>
              {decisions.data.map((d) => {
                const w = what(d);
                const expanded = open === d.id;
                return (
                  <Fragment key={d.id}>
                    <tr onClick={() => setOpen(expanded ? null : d.id)}
                      className={`cursor-pointer border-b border-slate-100 hover:bg-slate-50 ${expanded ? "bg-slate-50" : ""}`}>
                      <td className="px-3 py-2 text-slate-400">{expanded ? "▾" : "▸"}</td>
                      <td className="px-3 py-2 font-mono text-xs">{time(d.created_at)}</td>
                      <td className="px-3 py-2">{d.actor}</td>
                      <td className="px-3 py-2">
                        <span className={`rounded px-1.5 py-0.5 text-[11px] font-medium ${d.mode === "auto" ? "bg-accent/15 text-accent" : "bg-slate-100 text-slate-600"}`}>
                          {d.mode.toUpperCase()}
                        </span>
                      </td>
                      <td className="px-3 py-2">
                        <span className={`rounded px-1.5 py-0.5 text-[11px] font-medium ${ACTION[d.action] ?? ""}`}>{d.action.toUpperCase()}</span>
                      </td>
                      <td className="px-3 py-2">
                        {w ? <>
                          <Link href={`/stations/${encodeURIComponent(w.station_id)}`} onClick={(e) => e.stopPropagation()} className="hover:text-accent">
                            {name(w.station_id)}
                          </Link>
                          <span className="text-slate-500"> · {title(w.fuel)} · {liters(w.quantity)}</span>
                        </> : <span className="text-slate-400">–</span>}
                      </td>
                      <td className="px-3 py-2">
                        {d.allocation_status ? <StatusBadge status={d.allocation_status} /> : <span className="text-slate-400">–</span>}
                        {d.allocation_id != null && <span className="ml-1.5 font-mono text-xs text-slate-400">#{d.allocation_id}</span>}
                      </td>
                      <td className="px-3 py-2 font-mono text-xs text-critical">{d.error_code ?? ""}</td>
                      <td className="px-3 py-2 text-right" onClick={(e) => e.stopPropagation()}>
                        {canAct && d.action === "approve" && d.allocation_status === "PENDING" && d.allocation_id != null && (
                          <CancelButton allocationId={d.allocation_id} label={w ? `${liters(w.quantity)} ${title(w.fuel)} to ${name(w.station_id)}` : `allocation #${d.allocation_id}`} />
                        )}
                      </td>
                    </tr>
                    {expanded && (
                      <tr className="border-b border-slate-100 bg-slate-50">
                        <td />
                        <td colSpan={8} className="px-3 pb-4 pt-1">
                          <Details d={d} alloc={d.allocation_id != null ? allocById.get(d.allocation_id) : undefined} name={name} />
                        </td>
                      </tr>
                    )}
                  </Fragment>
                );
              })}
            </tbody>
          </table>
        )}
      </Card>
    </div>
  );
}

function CancelButton({ allocationId, label }: { allocationId: number; label: string }) {
  const cancel = useCancelAllocation();
  const [confirm, setConfirm] = useState(false);
  const [error, setError] = useState<string | null>(null);
  return (
    <>
      <button disabled={cancel.isPending} onClick={() => { setError(null); setConfirm(true); }}
        className="rounded border border-slate-300 px-2.5 py-1 text-xs hover:border-critical hover:text-critical disabled:opacity-40">
        {cancel.isPending ? "Cancelling…" : "Cancel"}
      </button>
      {error && <div className="mt-1 text-xs text-critical">{error}</div>}
      {confirm && (
        <ConfirmDialog title="Cancel this allocation?" confirmLabel="Cancel allocation" tone="critical" onClose={() => setConfirm(false)}
          onConfirm={() => {
            setConfirm(false);
            cancel.mutate(allocationId, {
              onError: (e) => setError(e instanceof ApiError && e.code === "CANNOT_CANCEL"
                ? `Too late: ${e.message}` : e instanceof Error ? e.message : String(e)),
            });
          }}>
          Stop {label} before it leaves the depot. This only works while the allocation is still PENDING.
        </ConfirmDialog>
      )}
    </>
  );
}

const STEPS = ["PENDING", "IN_TRANSIT", "ARRIVED"] as const;

/** Lifecycle PENDING → IN_TRANSIT → ARRIVED (or FAILED / CANCELLED), plus audit fields. */
function Details({ d, alloc, name }: { d: Decision; alloc?: SimAllocation; name: (id: string) => string }) {
  const status = alloc?.status ?? d.allocation_status;
  const ended = status === "FAILED" || status === "CANCELLED" ? status : null;
  // Index of the last step reached. A failed/cancelled allocation stops after PENDING (cancel) or IN_TRANSIT (fail).
  const reached = status === "ARRIVED" ? 2 : status === "IN_TRANSIT" ? 1 : status === "FAILED" ? (alloc?.departure_tick != null ? 1 : 0) : 0;
  const tickOf = [alloc?.created_tick, alloc?.departure_tick, alloc?.actual_arrival_tick ?? alloc?.expected_arrival_tick];

  return (
    <div className="grid gap-4 text-xs lg:grid-cols-[2fr_1fr]">
      <div>
        {d.allocation_id == null ? (
          <p className="text-slate-500">
            {d.action === "reject" ? "Rejected: no allocation was created." : d.error_code ? "The simulator refused the allocation, so nothing was sent." : "No allocation."}
          </p>
        ) : (
          <ol className="flex items-start">
            {STEPS.map((s, i) => {
              const done = i <= reached;
              const isEnd = ended && i === reached + 1;
              const label = isEnd ? ended : s;
              const color = isEnd ? "bg-critical" : done ? (i === reached && !ended && s !== "ARRIVED" ? "bg-accent" : "bg-ok") : "bg-slate-300";
              if (ended && i > reached + 1) return null;
              return (
                <li key={s} className="flex flex-1 items-start">
                  <div className="flex flex-col items-center text-center">
                    <span className={`h-3 w-3 rounded-full ${color}`} />
                    <span className={`mt-1 font-medium ${isEnd ? "text-critical" : done ? "text-slate-800" : "text-slate-400"}`}>{label}</span>
                    <span className="text-slate-400">
                      {!isEnd && tickOf[i] != null ? `tick ${tickOf[i]}${i === 2 && alloc?.actual_arrival_tick == null ? " (ETA)" : ""}` : ""}
                    </span>
                  </div>
                  {i < STEPS.length - 1 && !(ended && i >= reached + 1) && (
                    <span className={`mx-2 mt-1.5 h-0.5 flex-1 ${i < reached ? "bg-ok" : "bg-slate-200"}`} />
                  )}
                </li>
              );
            })}
          </ol>
        )}
        {alloc?.failure_reason && <p className="mt-2 text-critical">Failure: {alloc.failure_reason}</p>}
        {d.note && <p className="mt-2 text-slate-600">Note: {d.note}</p>}
      </div>
      <dl className="grid grid-cols-[auto_1fr] gap-x-3 gap-y-0.5 text-slate-600">
        <dt className="text-slate-400">Decision</dt><dd className="font-mono">#{d.id}</dd>
        <dt className="text-slate-400">Recommendation</dt><dd className="font-mono">{d.recommendation_id != null ? `#${d.recommendation_id}` : "–"}</dd>
        {alloc && <><dt className="text-slate-400">Route</dt><dd>{name(alloc.source_depot_id)} → {name(alloc.destination_station_id)}</dd></>}
        <dt className="text-slate-400">Idempotency key</dt><dd className="break-all font-mono">{d.idempotency_key ?? "–"}</dd>
        <dt className="text-slate-400">Recorded</dt><dd>{d.created_at}</dd>
      </dl>
    </div>
  );
}
