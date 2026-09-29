"use client";
// Admin chaos panel + manual/auto mode toggle (AR-07). Talks to /api/chaos/* (SA-06), which proxies to the
// simulator's /admin. Test/demo tool only: it is never part of the decision path.
import { useState } from "react";
import { ApiError } from "../../../api/client";
import {
  useAppState, useChaosClear, useChaosEvent, useChaosFault, useChaosStatus, useMe, useMode, useSetMode,
  type ChaosEvent, type ChaosFault,
} from "../../../api/hooks";
import { ConfirmDialog } from "../../../components/ConfirmDialog";
import { Card, QueryState } from "../../../components/ui";
import { regionName, title } from "../../../lib/format";
import { hasRole } from "../../../lib/roles";
import type { Mode, State } from "../../../lib/types";

// Simulator /admin catalogue (docs/SIMULATOR.md).
const EVENT_TYPES = ["demand_spike", "route_disruption", "station_outage", "depot_constraint", "shipment_delay", "supply_shortfall"] as const;
type EventType = (typeof EVENT_TYPES)[number];
const TARGET: Record<EventType, "regions+stations" | "routes" | "stations" | "depots"> = {
  demand_spike: "regions+stations", route_disruption: "routes", station_outage: "stations",
  depot_constraint: "depots", shipment_delay: "depots", supply_shortfall: "depots",
};
const FAULT_TYPES = ["latency", "unavailable", "error_rate", "stale_data", "stream_disconnect"] as const;
const FUELS = ["DIESEL", "PETROL", "OCTANE"];

type LogLine = { at: string; text: string; ok: boolean };

/** Prefer the id from the demo script when this world has it, otherwise the first candidate (other scenarios work too). */
const pick = (ids: string[], preferred: string) => (ids.includes(preferred) ? preferred : ids[0]);

export default function Chaos() {
  const me = useMe();
  const state = useAppState();
  const [log, setLog] = useState<LogLine[]>([]);
  const add = (text: string, ok: boolean) =>
    setLog((l) => [{ at: new Date().toLocaleTimeString(), text, ok }, ...l].slice(0, 20));

  if (!hasRole(me.data, "admin")) {
    return (
      <div className="space-y-3">
        <h1 className="text-xl font-semibold">Chaos</h1>
        <p className="text-sm text-slate-600">Admins only. You are logged in as <b>{me.data?.role ?? "unknown"}</b>.</p>
      </div>
    );
  }

  return (
    <div className="space-y-4">
      <div className="flex items-baseline justify-between">
        <h1 className="text-xl font-semibold">Chaos &amp; control</h1>
        <span className="text-xs text-slate-500">Admin · injects events into the simulator (test/demo only)</span>
      </div>

      <ModeCard />
      <ActiveNow tick={state.data?.tick} />

      {!state.data ? <QueryState isLoading={state.isLoading} error={state.error} /> : (
        <>
          <DemoScript s={state.data} add={add} />
          <div className="grid gap-4 xl:grid-cols-2">
            <EventForm s={state.data} add={add} />
            <FaultForm add={add} />
          </div>
        </>
      )}

      <Card title="Activity (this session)">
        {log.length === 0 ? <p className="text-sm text-slate-500">Nothing injected yet.</p> : (
          <ul className="space-y-1 font-mono text-xs">
            {log.map((l, i) => (
              <li key={i} className={l.ok ? "text-slate-700" : "text-critical"}>
                <span className="text-slate-400">{l.at}</span> {l.ok ? "✓" : "✗"} {l.text}
              </li>
            ))}
          </ul>
        )}
      </Card>
    </div>
  );
}

function errText(e: unknown) {
  if (e instanceof ApiError) {
    if (e.status === 404) return "chaos API not available on this backend yet (SA-06)";
    return `${e.code}: ${e.message}`;
  }
  return String(e);
}

type Add = (text: string, ok: boolean) => void;

const paramText = (p: Record<string, unknown>) =>
  Object.entries(p).filter(([, v]) => !(Array.isArray(v) && v.length === 0))
    .map(([k, v]) => `${k.replace(/_ids?$|_types$/, "")}=${Array.isArray(v) ? v.join(",") : String(v)}`).join(" · ") || "all";

/** What the simulator is doing right now (GET /api/chaos/status), refreshed with everything else. */
function ActiveNow({ tick }: { tick?: number }) {
  const st = useChaosStatus(true);
  const d = st.data;
  const empty = d && d.faults.length === 0 && d.events.length === 0;
  return (
    <Card title="Active now">
      {!d ? <QueryState isLoading={st.isLoading} error={st.error} /> : empty ? (
        <p className="text-sm text-slate-500">No active faults or events. The simulator runs normally.</p>
      ) : (
        <ul className="space-y-1 text-sm">
          {d.faults.map((f) => (
            <li key={`f${f.id}`} className="flex flex-wrap gap-2">
              <span className="rounded bg-critical/10 px-1.5 text-xs font-medium text-critical">FAULT</span>
              <b>{title(f.type)}</b><span className="text-slate-500">{paramText(f.parameters)}</span>
              {f.end_wall_time && <span className="text-xs text-slate-400">until {new Date(f.end_wall_time + (f.end_wall_time.endsWith("Z") || f.end_wall_time.includes("+") ? "" : "Z")).toLocaleTimeString()}</span>}
            </li>
          ))}
          {d.events.map((e) => (
            <li key={`e${e.id}`} className="flex flex-wrap gap-2">
              <span className={`rounded px-1.5 text-xs font-medium ${e.status === "ACTIVE" ? "bg-watch/15 text-watch" : "bg-slate-100 text-slate-600"}`}>{e.status}</span>
              <b>{title(e.type)}</b><span className="text-slate-500">{paramText(e.parameters)}</span>
              <span className="text-xs text-slate-400">
                ticks {e.start_tick}–{e.end_tick ?? "?"}{tick !== undefined && e.status !== "ACTIVE" ? ` (starts in ${Math.max(0, e.start_tick - tick)})` : ""}
              </span>
            </li>
          ))}
        </ul>
      )}
    </Card>
  );
}

function ModeCard() {
  const mode = useMode();
  const setMode = useSetMode();
  const [confirm, setConfirm] = useState<Mode | null>(null);
  const current = mode.data?.mode;
  return (
    <Card title="Decision mode" right={setMode.error ? <span className="text-xs text-critical">{errText(setMode.error)}</span> : undefined}>
      <div className="flex flex-wrap items-center gap-4">
        <div className="inline-flex rounded border border-slate-300 p-0.5">
          {(["manual", "auto"] as const).map((m) => (
            <button key={m} disabled={setMode.isPending || current === m} onClick={() => setConfirm(m)}
              className={`rounded px-4 py-1.5 text-sm ${current === m ? "bg-accent font-medium text-white" : "text-slate-600 hover:bg-slate-50"}`}>
              {title(m)}
            </button>
          ))}
        </div>
        <p className="text-xs text-slate-500">
          {current === "auto"
            ? "Auto: high-confidence recommendations are submitted without a human. Low confidence or stale data still waits for review."
            : "Manual: every allocation needs an operator's approval."}
        </p>
      </div>
      {confirm && (
        <ConfirmDialog title={`Switch to ${confirm} mode?`} confirmLabel={`Switch to ${confirm}`} tone={confirm === "auto" ? "critical" : "accent"}
          onClose={() => setConfirm(null)} onConfirm={() => { setMode.mutate(confirm); setConfirm(null); }}>
          {confirm === "auto"
            ? "The system will send allocations to the simulator on its own when confidence is high enough."
            : "New recommendations will wait for an operator again."}
        </ConfirmDialog>
      )}
    </Card>
  );
}

function worldIds(s: State) {
  return {
    regions: [...new Set([...s.depots, ...s.stations].map((e) => e.region_id))].sort(),
    stations: s.stations.map((x) => x.id),
    depots: s.depots.map((x) => x.id),
    routes: s.routes.map((x) => x.id),
  };
}

/** One click per step of the demo crisis script (docs/PLAN.md). */
function DemoScript({ s, add }: { s: State; add: Add }) {
  const event = useChaosEvent();
  const fault = useChaosFault();
  const clear = useChaosClear();
  const w = worldIds(s);
  const region = pick(w.regions, "region-dhaka");
  const route = pick(s.routes.filter((r) => r.status === "AVAILABLE").map((r) => r.id), "route-gazipur-mirpur") ?? w.routes[0];
  const depot = pick(w.depots, "depot-patiya");

  const sendEvent = (label: string, e: ChaosEvent) =>
    event.mutate(e, { onSuccess: () => add(`${label} (start tick ${e.start_tick})`, true), onError: (x) => add(`${label}: ${errText(x)}`, false) });
  const sendFault = (label: string, f: ChaosFault) =>
    fault.mutate(f, { onSuccess: () => add(label, true), onError: (x) => add(`${label}: ${errText(x)}`, false) });

  const steps: { n: number; label: string; detail: string; run: () => void; disabled?: boolean }[] = [
    { n: 1, label: "Demand spike", detail: `${regionName(region ?? "?")} ×1.8 from tick +4 for 24 ticks`, disabled: !region,
      run: () => sendEvent(`demand_spike ${region} ×1.8`, { type: "demand_spike", start_tick: s.tick + 4, duration_ticks: 24, parameters: { multiplier: 1.8, region_ids: [region], station_ids: [] } }) },
    { n: 2, label: "Route disruption", detail: `${route ?? "?"} for 24 ticks (watch the reroute)`, disabled: !route,
      run: () => sendEvent(`route_disruption ${route}`, { type: "route_disruption", start_tick: s.tick + 1, duration_ticks: 24, parameters: { route_ids: [route] } }) },
    { n: 3, label: "Shipment delay", detail: `${depot ?? "?"} DIESEL +8 ticks`, disabled: !depot,
      run: () => sendEvent(`shipment_delay ${depot} DIESEL +8`, { type: "shipment_delay", start_tick: s.tick + 1, duration_ticks: 1, parameters: { delay_ticks: 8, depot_ids: [depot], fuel_types: ["DIESEL"] } }) },
    { n: 4, label: "Error-rate fault", detail: "50% of simulator calls fail for 60s (breaker, degraded mode)",
      run: () => sendFault("fault error_rate 0.5 for 60s", { type: "error_rate", duration_seconds: 60, parameters: { rate: 0.5 } }) },
    { n: 5, label: "Stream disconnect", detail: "simulator SSE drops for 60s (polling fallback)",
      run: () => sendFault("fault stream_disconnect for 60s", { type: "stream_disconnect", duration_seconds: 60, parameters: {} }) },
  ];
  const busy = event.isPending || fault.isPending || clear.isPending;

  return (
    <Card title="Demo crisis script" right={
      <button disabled={busy} onClick={() => clear.mutate(undefined, { onSuccess: () => add("cleared all faults", true), onError: (x) => add(`clear: ${errText(x)}`, false) })}
        className="rounded border border-slate-300 px-3 py-1 text-xs hover:bg-slate-50 disabled:opacity-40">Clear faults</button>
    }>
      <ol className="grid gap-2 md:grid-cols-2 xl:grid-cols-5">
        {steps.map((st) => (
          <li key={st.n}>
            <button disabled={busy || st.disabled} onClick={st.run}
              className="h-full w-full rounded border border-slate-200 p-3 text-left hover:border-accent hover:bg-accent/5 disabled:opacity-40">
              <div className="text-xs text-slate-400">Step {st.n}</div>
              <div className="text-sm font-medium">{st.label}</div>
              <div className="mt-1 text-xs text-slate-500">{st.detail}</div>
            </button>
          </li>
        ))}
      </ol>
    </Card>
  );
}

const input = "mt-1 w-full rounded border border-slate-300 px-2 py-1.5 text-sm focus:border-accent focus:outline-none";

function EventForm({ s, add }: { s: State; add: Add }) {
  const event = useChaosEvent();
  const w = worldIds(s);
  const [type, setType] = useState<EventType>("demand_spike");
  const [startIn, setStartIn] = useState(1);
  const [duration, setDuration] = useState(12);
  const [targets, setTargets] = useState<string[]>([]);
  const [factor, setFactor] = useState(1.5);
  const [fuels, setFuels] = useState<string[]>([]);

  const kind = TARGET[type];
  const options = kind === "routes" ? w.routes : kind === "stations" ? w.stations : kind === "depots" ? w.depots : [...w.regions, ...w.stations];
  const factorLabel = type === "demand_spike" ? "Multiplier" : type === "shipment_delay" ? "Delay (ticks)" : type === "supply_shortfall" ? "Supply factor" : null;
  const toggle = (list: string[], v: string) => (list.includes(v) ? list.filter((x) => x !== v) : [...list, v]);

  const submit = () => {
    const parameters: Record<string, unknown> = {};
    if (kind === "regions+stations") {
      parameters.region_ids = targets.filter((t) => w.regions.includes(t));
      parameters.station_ids = targets.filter((t) => w.stations.includes(t));
      parameters.multiplier = factor;
    } else {
      parameters[kind === "routes" ? "route_ids" : kind === "stations" ? "station_ids" : "depot_ids"] = targets;
    }
    if (type === "shipment_delay") { parameters.delay_ticks = Math.round(factor); parameters.fuel_types = fuels; }
    if (type === "supply_shortfall") { parameters.factor = factor; parameters.fuel_types = fuels; }
    const e: ChaosEvent = { type, start_tick: s.tick + Math.max(0, startIn), duration_ticks: Math.max(1, duration), parameters };
    event.mutate(e, {
      onSuccess: () => add(`${type} → ${targets.length ? targets.join(", ") : "all"}`, true),
      onError: (x) => add(`${type}: ${errText(x)}`, false),
    });
  };

  return (
    <Card title="Custom event">
      <div className="grid grid-cols-3 gap-3 text-sm">
        <label className="col-span-3 sm:col-span-1">Type
          <select value={type} onChange={(e) => { setType(e.target.value as EventType); setTargets([]); setFactor(e.target.value === "shipment_delay" ? 2 : e.target.value === "supply_shortfall" ? 0.5 : 1.5); }} className={input}>
            {EVENT_TYPES.map((t) => <option key={t} value={t}>{title(t)}</option>)}
          </select>
        </label>
        <label>Start in (ticks)<input type="number" min={0} value={startIn} onChange={(e) => setStartIn(Number(e.target.value))} className={input} /></label>
        <label>Duration (ticks)<input type="number" min={1} value={duration} onChange={(e) => setDuration(Number(e.target.value))} className={input} /></label>
        {factorLabel && (
          <label>{factorLabel}<input type="number" step={type === "shipment_delay" ? 1 : 0.1} min={0} value={factor} onChange={(e) => setFactor(Number(e.target.value))} className={input} /></label>
        )}
      </div>
      <div className="mt-3 text-sm">
        <div className="mb-1 text-slate-700">Targets <span className="text-xs text-slate-400">(none selected = all)</span></div>
        <div className="flex flex-wrap gap-1">
          {options.map((id) => (
            <button key={id} onClick={() => setTargets((t) => toggle(t, id))}
              className={`rounded border px-2 py-0.5 text-xs ${targets.includes(id) ? "border-accent bg-accent/10 text-accent" : "border-slate-200 text-slate-600 hover:bg-slate-50"}`}>
              {id}
            </button>
          ))}
        </div>
        {(type === "shipment_delay" || type === "supply_shortfall") && (
          <div className="mt-2 flex gap-1">
            {FUELS.map((f) => (
              <button key={f} onClick={() => setFuels((x) => toggle(x, f))}
                className={`rounded border px-2 py-0.5 text-xs ${fuels.includes(f) ? "border-accent bg-accent/10 text-accent" : "border-slate-200 text-slate-600"}`}>
                {title(f)}
              </button>
            ))}
          </div>
        )}
      </div>
      <div className="mt-4 flex justify-end">
        <button disabled={event.isPending} onClick={submit}
          className="rounded bg-accent px-4 py-1.5 text-sm font-medium text-white hover:bg-accent/90 disabled:opacity-40">Inject event</button>
      </div>
    </Card>
  );
}

function FaultForm({ add }: { add: Add }) {
  const fault = useChaosFault();
  const [type, setType] = useState<(typeof FAULT_TYPES)[number]>("latency");
  const [seconds, setSeconds] = useState(60);
  const [value, setValue] = useState(500);
  const param = type === "latency" ? { label: "Delay (ms)", key: "delay_ms", step: 100 } : type === "error_rate" ? { label: "Error rate (0–1)", key: "rate", step: 0.05 } : null;

  const submit = () => {
    const f: ChaosFault = { type, duration_seconds: Math.min(3600, Math.max(1, seconds)), parameters: param ? { [param.key]: value } : {} };
    fault.mutate(f, { onSuccess: () => add(`fault ${type} for ${f.duration_seconds}s`, true), onError: (x) => add(`fault ${type}: ${errText(x)}`, false) });
  };

  return (
    <Card title="Simulator fault">
      <div className="grid grid-cols-3 gap-3 text-sm">
        <label>Type
          <select value={type} onChange={(e) => { const t = e.target.value as typeof type; setType(t); setValue(t === "error_rate" ? 0.25 : 500); }} className={input}>
            {FAULT_TYPES.map((t) => <option key={t} value={t}>{title(t)}</option>)}
          </select>
        </label>
        <label>Duration (s)<input type="number" min={1} max={3600} value={seconds} onChange={(e) => setSeconds(Number(e.target.value))} className={input} /></label>
        {param && <label>{param.label}<input type="number" step={param.step} min={0} value={value} onChange={(e) => setValue(Number(e.target.value))} className={input} /></label>}
      </div>
      <p className="mt-3 text-xs text-slate-500">Faults hit the simulator API our backend calls. Watch the Health page: breaker, stale flag, and the degraded banner.</p>
      <div className="mt-4 flex justify-end">
        <button disabled={fault.isPending} onClick={submit}
          className="rounded bg-critical px-4 py-1.5 text-sm font-medium text-white hover:bg-critical/90 disabled:opacity-40">Inject fault</button>
      </div>
    </Card>
  );
}
