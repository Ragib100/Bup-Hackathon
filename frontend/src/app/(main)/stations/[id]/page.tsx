"use client";
// Station detail: fuel tabs, demand vs forecast band, projected inventory with stockout marker, related alerts (AR-03).
import { useState } from "react";
import Link from "next/link";
import { useParams } from "next/navigation";
import {
  Area, CartesianGrid, ComposedChart, Line, LineChart, ReferenceDot, ReferenceLine, ResponsiveContainer, Tooltip, XAxis, YAxis,
} from "recharts";
import { useAlerts, useAppState, useStationForecast } from "../../../../api/hooks";
import { AlertList } from "../../../../components/AlertList";
import { Card, QueryState, StatusBadge } from "../../../../components/ui";
import { compact, fuelsOf, hours, levelColor, liters, pct, regionName, title } from "../../../../lib/format";
import type { Fuel, StationForecast } from "../../../../lib/types";

// Recharts draws SVG attributes, so colors are hex (same values as the Tailwind theme in globals.css).
const C = { accent: "#2563eb", ok: "#16a34a", watch: "#d97706", critical: "#dc2626", grid: "#e2e8f0", muted: "#64748b" };
const axis = { fontSize: 11, fill: C.muted };
const fmtL = (v: unknown) => (typeof v === "number" ? liters(v) : Array.isArray(v) ? v.map((x) => liters(Number(x))).join(" – ") : String(v));

function safeDecode(s: string) {
  try { return decodeURIComponent(s); } catch { return s; }
}

export default function Station() {
  const params = useParams<{ id: string }>();
  const id = safeDecode(params?.id ?? "");
  const state = useAppState();
  const alerts = useAlerts(true);
  const [picked, setPicked] = useState<string | null>(null);

  const station = state.data?.stations.find((s) => s.id === id);
  const fuels = station ? fuelsOf(station.capacity) : [];
  const fuel = picked && fuels.includes(picked) ? picked : fuels[0];
  const fc = useStationForecast(id, fuel as Fuel | undefined);

  if (!state.data) return <QueryState isLoading={state.isLoading} error={state.error} />;
  if (!station) {
    return (
      <div className="space-y-3">
        <BackLink />
        <p className="text-sm text-slate-600">Station <span className="font-mono">{id}</span> is not in the current simulation.</p>
      </div>
    );
  }

  const names = new Map<string, string>([...state.data.depots, ...state.data.stations].map((e) => [e.id, e.name]));
  const name = (x: string) => names.get(x) ?? x;
  const risk = fuel ? station.risk?.[fuel] : undefined;
  const related = (alerts.data ?? []).filter((a) => a.station_id === id).sort((a, b) => b.tick - a.tick);

  return (
    <div className="space-y-4">
      <BackLink />
      <div className="flex flex-wrap items-center gap-3">
        <h1 className="text-xl font-semibold">{station.name}</h1>
        <StatusBadge status={station.status} />
        <span className="text-xs text-slate-500">
          {regionName(station.region_id)}{station.demand_profile && ` · ${station.demand_profile} profile`}
        </span>
        {station.demand_multiplier !== 1 && <span className="text-xs text-watch">Demand ×{station.demand_multiplier.toFixed(2)}</span>}
        <span className="ml-auto text-xs text-slate-500">Simulated data · tick {state.data.tick}</span>
      </div>

      <div className="flex gap-1 border-b border-slate-200" role="tablist">
        {fuels.map((f) => {
          const lvl = station.risk?.[f]?.level;
          return (
            <button key={f} role="tab" aria-selected={f === fuel} onClick={() => setPicked(f)}
              className={`-mb-px flex items-center gap-2 border-b-2 px-4 py-2 text-sm ${f === fuel ? "border-accent font-medium text-accent" : "border-transparent text-slate-600 hover:text-slate-900"}`}>
              <span className={`h-2 w-2 rounded-full ${lvl ? levelColor[lvl] : "bg-slate-300"}`} />
              {title(f)}
            </button>
          );
        })}
      </div>

      {fuel && (
        <div className="grid grid-cols-2 gap-3 lg:grid-cols-4">
          <Fact label="Inventory" value={liters(station.inventory[fuel] ?? 0)}
            hint={`${pct((station.inventory[fuel] ?? 0) / (station.capacity[fuel] || 1))} of ${liters(station.capacity[fuel])}`} />
          <Fact label="Stockout in" value={risk?.hours_to_stockout != null ? hours(risk.hours_to_stockout) : "not expected"}
            hint="within the forecast window" tone={risk?.level} />
          <Fact label="Stockout probability" value={risk ? pct(risk.p_stockout) : "–"} tone={risk?.level} />
          <Fact label="Forecast model" value={fc.data ? fc.data.model.source : "–"}
            hint={fc.data ? `${fc.data.model.version}${fc.data.model.mae != null ? ` · MAE ${fc.data.model.mae.toFixed(1)} L/tick` : ""}` : undefined}
            tone={fc.data?.model.source === "baseline" ? "watch" : undefined} />
        </div>
      )}

      {fc.data ? <Charts fc={fc.data} now={state.data.tick} current={station.inventory[fuel!] ?? 0} />
        : <Card><QueryState isLoading={fc.isLoading} error={fc.error} notFound="No forecast for this fuel yet. It appears after the next tick." /></Card>}

      <Card title="Related alerts" right={<span className="text-xs text-slate-500">{related.length} active</span>}>
        {alerts.data ? <AlertList alerts={related} name={name} empty="No active alerts for this station." />
          : <QueryState isLoading={alerts.isLoading} error={alerts.error} />}
      </Card>
    </div>
  );
}

function Charts({ fc, now, current }: { fc: StationForecast; now: number; current: number }) {
  // One row per tick: actual demand (past) and forecast mean + band (future).
  const demand = [
    ...fc.history.map((h) => ({ tick: h.tick, demand: h.demand })),
    ...fc.forecast.map((f) => ({ tick: f.tick, mean: f.mean, band: [f.lo, f.hi] as [number, number] })),
  ];
  // Projection starts at the current level; negative inventory is shown as 0 (that is the stockout).
  const projection = [{ tick: now, inventory: current }, ...fc.projection.map((p) => ({ tick: p.tick, inventory: Math.max(p.inventory, 0) }))];
  const stockout = fc.projection.find((p) => p.inventory <= 0);

  return (
    <div className="grid gap-3 xl:grid-cols-2">
      <Card title="Demand per tick (L)" right={<Legend items={[["Actual", C.accent, false], ["Forecast", C.muted, true], ["80% band", "#cbd5e1", false]]} />}>
        <div className="h-64">
          <ResponsiveContainer>
            <ComposedChart data={demand} margin={{ top: 8, right: 8, bottom: 0, left: 0 }}>
              <CartesianGrid stroke={C.grid} vertical={false} />
              <XAxis dataKey="tick" type="number" domain={["dataMin", "dataMax"]} tick={axis} />
              <YAxis tick={axis} width={40} tickFormatter={compact} />
              <Tooltip formatter={fmtL} labelFormatter={(t) => `tick ${t}`} />
              <Area dataKey="band" name="80% band" stroke="none" fill="#cbd5e1" fillOpacity={0.6} isAnimationActive={false} />
              <Line dataKey="demand" name="Actual" stroke={C.accent} dot={false} strokeWidth={2} isAnimationActive={false} />
              <Line dataKey="mean" name="Forecast" stroke={C.muted} dot={false} strokeDasharray="5 4" strokeWidth={2} isAnimationActive={false} />
              <ReferenceLine x={now} stroke={C.muted} strokeDasharray="2 3" label={{ value: "now", position: "insideTopRight", ...axis }} />
            </ComposedChart>
          </ResponsiveContainer>
        </div>
      </Card>

      <Card title="Projected inventory (L)"
        right={stockout
          ? <span className="text-xs font-medium text-critical">Stockout at tick {stockout.tick}</span>
          : <span className="text-xs text-ok">No stockout in window</span>}>
        <div className="h-64">
          <ResponsiveContainer>
            <LineChart data={projection} margin={{ top: 8, right: 8, bottom: 0, left: 0 }}>
              <CartesianGrid stroke={C.grid} vertical={false} />
              <XAxis dataKey="tick" type="number" domain={["dataMin", "dataMax"]} tick={axis} />
              <YAxis tick={axis} width={40} tickFormatter={compact} domain={[0, "auto"]} />
              <Tooltip formatter={fmtL} labelFormatter={(t) => `tick ${t}`} />
              <Line dataKey="inventory" name="Inventory" stroke={stockout ? C.critical : C.ok} dot={false} strokeWidth={2} isAnimationActive={false} />
              {stockout && <ReferenceLine x={stockout.tick} stroke={C.critical} strokeDasharray="4 3" />}
              {stockout && <ReferenceDot x={stockout.tick} y={0} r={5} fill={C.critical} stroke="white"
                label={{ value: "stockout", position: "top", fontSize: 11, fill: C.critical }} />}
            </LineChart>
          </ResponsiveContainer>
        </div>
      </Card>
    </div>
  );
}

function Fact({ label, value, hint, tone }: { label: string; value: string; hint?: string; tone?: "ok" | "watch" | "critical" }) {
  const color = tone === "critical" ? "text-critical" : tone === "watch" ? "text-watch" : "text-slate-900";
  return (
    <div className="rounded-lg border border-slate-200 bg-white px-4 py-3">
      <div className="text-xs text-slate-500">{label}</div>
      <div className={`mt-1 font-mono text-lg font-semibold ${color}`}>{value}</div>
      {hint && <div className="mt-0.5 truncate text-xs text-slate-400">{hint}</div>}
    </div>
  );
}

function Legend({ items }: { items: [string, string, boolean][] }) {
  return (
    <div className="flex gap-3 text-xs text-slate-500">
      {items.map(([label, color, dashed]) => (
        <span key={label} className="flex items-center gap-1">
          <span className="inline-block w-4 border-t-2" style={{ borderColor: color, borderStyle: dashed ? "dashed" : "solid" }} />
          {label}
        </span>
      ))}
    </div>
  );
}

function BackLink() {
  return <Link href="/" className="text-sm text-accent hover:underline">← Overview</Link>;
}
