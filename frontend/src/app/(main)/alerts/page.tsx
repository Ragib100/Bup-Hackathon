"use client";
// Alerts list with incident summary, type filter, and active/resolved switch (AR-03).
import { useState } from "react";
import { useAlerts, useAppState, useIncidentSummary } from "../../../api/hooks";
import { AlertList } from "../../../components/AlertList";
import { Card, QueryState, SourceTag } from "../../../components/ui";
import { title } from "../../../lib/format";

type View = "active" | "resolved";

export default function Alerts() {
  const [view, setView] = useState<View>("active");
  const [type, setType] = useState("all");
  const active = useAlerts(true);
  const all = useAlerts(false); // "resolved" is filtered client-side, so it works whatever active=false returns
  const summary = useIncidentSummary();
  const state = useAppState();

  const names = new Map<string, string>([...(state.data?.depots ?? []), ...(state.data?.stations ?? [])].map((e) => [e.id, e.name]));
  const name = (id: string) => names.get(id) ?? id;

  const source = view === "active" ? active : all;
  const list = (source.data ?? [])
    .filter((a) => (view === "active" ? a.resolved_at === null : a.resolved_at !== null))
    .sort((a, b) => b.tick - a.tick || b.id - a.id);
  const types = [...new Set(list.map((a) => a.type))].sort();
  const shown = type === "all" ? list : list.filter((a) => a.type === type);
  const hasActive = (active.data?.length ?? 0) > 0;

  return (
    <div className="space-y-4">
      <div className="flex items-baseline justify-between">
        <h1 className="text-xl font-semibold">Alerts</h1>
        <span className="text-xs text-slate-500">Simulated data</span>
      </div>

      {hasActive && summary.data && (
        <Card title="Incident summary" right={<SourceTag source={summary.data.source} />}>
          <p className="text-sm leading-relaxed text-slate-700">{summary.data.text}</p>
          <p className="mt-2 text-xs text-slate-400">Generated at tick {summary.data.tick} from {summary.data.alert_ids.length} alerts</p>
        </Card>
      )}

      <Card
        title={
          <div className="flex gap-1">
            {(["active", "resolved"] as const).map((v) => (
              <button key={v} onClick={() => { setView(v); setType("all"); }}
                className={`rounded px-3 py-1 text-sm ${view === v ? "bg-slate-100 font-medium text-accent" : "font-normal text-slate-600 hover:bg-slate-50"}`}>
                {title(v)}{v === "active" && active.data ? ` (${active.data.length})` : ""}
              </button>
            ))}
          </div>
        }
        right={
          <select value={type} onChange={(e) => setType(e.target.value)}
            className="rounded border border-slate-200 bg-white px-2 py-1 text-sm" aria-label="Filter by type">
            <option value="all">All types</option>
            {types.map((t) => <option key={t} value={t}>{title(t)}</option>)}
          </select>
        }
      >
        {source.data
          ? <AlertList alerts={shown} name={name} empty={view === "active" ? "No active alerts. All clear." : "No resolved alerts yet."} />
          : <QueryState isLoading={source.isLoading} error={source.error} />}
      </Card>
    </div>
  );
}
