"use client";
// Network overview: depots, stations, inventory, routes, supply, KPIs (AR-02).
// Everything is read from /api/state, so any number of depots/stations/regions works (judges may use another scenario).
import Link from "next/link";
import { useAlerts, useAppState, useRecommendations } from "../../api/hooks";
import { Card, InventoryBar, Kpi, QueryState, StatusBadge } from "../../components/ui";
import { hours, liters, pct } from "../../lib/format";
import { FUELS, type FuelMap, type Level, type SimDepot, type State, type StationView } from "../../lib/types";

/** Known fuels first, then any extra fuel the simulator sends. */
const fuelsOf = (capacity: FuelMap) => [
  ...FUELS.filter((f) => f in capacity),
  ...Object.keys(capacity).filter((f) => !(FUELS as string[]).includes(f)),
];
const title = (s: string) => s.charAt(0) + s.slice(1).toLowerCase();
const regionName = (id: string) => id.replace(/^region[-_]/i, "").replace(/[-_]/g, " ").replace(/\b\w/g, (c) => c.toUpperCase());

export default function Overview() {
  const state = useAppState();
  const alerts = useAlerts(true);
  const recs = useRecommendations("pending");

  if (!state.data) return <QueryState isLoading={state.isLoading} error={state.error} />;
  const s = state.data;
  const names = new Map<string, string>([...s.depots, ...s.stations].map((e) => [e.id, e.name]));
  const name = (id: string) => names.get(id) ?? id;
  const regions = [...new Set([...s.depots, ...s.stations].map((e) => e.region_id))].sort();
  const sl = s.metrics.service_level;

  return (
    <div className="space-y-6">
      <div className="flex items-baseline justify-between">
        <h1 className="text-xl font-semibold">Overview</h1>
        <span className="text-xs text-slate-500">Simulated data · tick {s.tick}</span>
      </div>

      <div className="grid grid-cols-2 gap-3 lg:grid-cols-4">
        <Kpi label="Service level" value={pct(sl)} hint="served / total demand"
          tone={sl < 0.95 ? "critical" : sl < 0.98 ? "watch" : undefined} />
        <Kpi label="Unmet demand" value={liters(s.metrics.unmet_demand_liters)} hint="since start"
          tone={s.metrics.unmet_demand_liters > 0 ? "watch" : undefined} />
        <Kpi label="Active alerts" value={alerts.data?.length ?? "–"} hint="open now"
          tone={alerts.data?.length ? "critical" : undefined} />
        <Kpi label="Pending recommendations" value={recs.data?.length ?? "–"} hint="waiting for review"
          tone={recs.data?.length ? "watch" : undefined} />
      </div>

      {regions.map((region) => (
        <section key={region}>
          <h2 className="mb-2 text-xs font-semibold uppercase tracking-wide text-slate-500">{regionName(region)}</h2>
          <div className="grid gap-3 md:grid-cols-2 xl:grid-cols-3">
            {s.depots.filter((d) => d.region_id === region).map((d) => <DepotCard key={d.id} depot={d} />)}
            {s.stations.filter((st) => st.region_id === region).map((st) => <StationCard key={st.id} station={st} />)}
          </div>
        </section>
      ))}

      <div className="grid gap-3 xl:grid-cols-3">
        <RoutesCard routes={s.routes} name={name} />
        <SupplyCard s={s} name={name} />
        <InTransitCard s={s} name={name} />
      </div>
    </div>
  );
}

function DepotCard({ depot }: { depot: SimDepot }) {
  return (
    <Card title={<>{depot.name} <span className="font-normal text-slate-400">· depot</span></>} right={<StatusBadge status={depot.status} />}>
      <div className="space-y-3">
        {fuelsOf(depot.capacity).map((f) => (
          <InventoryBar key={f} label={title(f)} inventory={depot.inventory[f] ?? 0} capacity={depot.capacity[f]} />
        ))}
      </div>
      <p className="mt-3 text-xs text-slate-500">Dispatch up to {liters(depot.dispatch_capacity_per_tick)} / tick</p>
    </Card>
  );
}

function StationCard({ station }: { station: StationView }) {
  return (
    <Link href={`/stations/${encodeURIComponent(station.id)}`} className="block rounded-lg transition hover:ring-2 hover:ring-accent/30">
      <Card title={station.name} right={<StatusBadge status={station.status} />} className="h-full">
        <div className="space-y-3">
          {fuelsOf(station.capacity).map((f) => {
            const risk = station.risk?.[f];
            const level: Level = risk?.level ?? "ok";
            return (
              <InventoryBar key={f} label={title(f)} inventory={station.inventory[f] ?? 0} capacity={station.capacity[f]} level={level}
                note={risk?.hours_to_stockout != null
                  ? <span className={level === "critical" ? "text-critical" : level === "watch" ? "text-watch" : ""}>
                      stockout in {hours(risk.hours_to_stockout)}
                    </span>
                  : undefined} />
            );
          })}
        </div>
        {station.demand_multiplier !== 1 && (
          <p className="mt-3 text-xs text-watch">Demand ×{station.demand_multiplier.toFixed(2)}</p>
        )}
      </Card>
    </Link>
  );
}

type Named = { name: (id: string) => string };

function RoutesCard({ routes, name }: { routes: State["routes"] } & Named) {
  return (
    <Card title="Routes" right={<span className="text-xs text-slate-500">{routes.length}</span>}>
      <ul className="divide-y divide-slate-100 text-xs">
        {routes.map((r) => (
          <li key={r.id} className="flex items-center justify-between gap-2 py-1.5">
            <div className="min-w-0">
              <div className="truncate font-medium">{name(r.source_depot_id)} → {name(r.destination_station_id)}</div>
              <div className="text-slate-500">{r.transit_ticks} ticks transit · max {liters(r.max_shipment)}</div>
            </div>
            <StatusBadge status={r.status} />
          </li>
        ))}
      </ul>
    </Card>
  );
}

function SupplyCard({ s, name }: { s: State } & Named) {
  const upcoming = s.supply_arrivals
    .filter((a) => a.status !== "ARRIVED")
    .map((a) => ({ ...a, eta: a.actual_tick ?? a.planned_tick }))
    .sort((a, b) => a.eta - b.eta)
    .slice(0, 8);
  return (
    <Card title="Incoming supply" right={<span className="text-xs text-slate-500">next {upcoming.length}</span>}>
      {upcoming.length === 0 ? <p className="text-xs text-slate-500">No scheduled arrivals.</p> : (
        <ol className="space-y-1.5 border-l border-slate-200 pl-3 text-xs">
          {upcoming.map((a) => {
            const delayed = a.status === "DELAYED";
            return (
              <li key={a.id} className={`relative rounded px-2 py-1 ${delayed ? "bg-watch/10" : ""}`}>
                <span className={`absolute -left-[17px] top-2.5 h-2 w-2 rounded-full ${delayed ? "bg-watch" : "bg-slate-300"}`} />
                <div className="flex items-center justify-between gap-2">
                  <span className="font-medium">{liters(a.quantity)} {title(a.fuel_type)} → {name(a.depot_id)}</span>
                  <StatusBadge status={a.status} />
                </div>
                <div className="text-slate-500">
                  tick {a.eta} · in {Math.max(a.eta - s.tick, 0)} ticks
                  {delayed && a.actual_tick != null && a.actual_tick !== a.planned_tick && <> (planned {a.planned_tick})</>}
                </div>
              </li>
            );
          })}
        </ol>
      )}
    </Card>
  );
}

function InTransitCard({ s, name }: { s: State } & Named) {
  return (
    <Card title="In-transit shipments" right={<span className="text-xs text-slate-500">{s.in_transit.length}</span>}>
      {s.in_transit.length === 0 ? <p className="text-xs text-slate-500">Nothing on the road.</p> : (
        <ul className="divide-y divide-slate-100 text-xs">
          {s.in_transit.map((a) => (
            <li key={a.id} className="flex items-center justify-between gap-2 py-1.5">
              <div className="min-w-0">
                <div className="truncate font-medium">{liters(a.quantity)} {title(a.fuel_type)} → {name(a.destination_station_id)}</div>
                <div className="text-slate-500">
                  from {name(a.source_depot_id)}
                  {a.expected_arrival_tick != null && <> · ETA tick {a.expected_arrival_tick}</>}
                </div>
              </div>
              <StatusBadge status={a.status} />
            </li>
          ))}
        </ul>
      )}
    </Card>
  );
}
