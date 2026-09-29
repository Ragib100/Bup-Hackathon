"""Turns the current snapshot + risks into a set of active conditions.
The store diffs them against the previous set to open/resolve alerts."""

from dataclasses import dataclass

from app.intel.forecast import Forecast
from app.intel.risk import Risk
from app.sim.models import Snapshot


@dataclass
class AlertIn:
    key: str  # identity for dedupe: one active alert per key
    type: str
    severity: str
    message: str
    station_id: str | None = None
    depot_id: str | None = None
    route_id: str | None = None
    fuel: str | None = None


def detect(
    snap: Snapshot, risks: list[Risk], fcs: dict[tuple[str, str], Forecast],
    first_seen_supply: dict[str, float],
) -> list[AlertIn]:
    out: list[AlertIn] = []
    for r in risks:
        if r.level == "critical":
            when = f"in {r.hours_to_stockout:.1f}h" if r.hours_to_stockout is not None else "likely"
            out.append(AlertIn(f"stockout:{r.station_id}:{r.fuel}", "stockout_risk", "critical",
                               f"{r.station_id} {r.fuel} stockout {when} (p={r.p_stockout:.0%})",
                               station_id=r.station_id, fuel=r.fuel))
    for st in snap.stations:
        if st.status != "OPEN":
            out.append(AlertIn(f"outage:{st.id}", "station_outage", "critical",
                               f"{st.name or st.id} is {st.status}", station_id=st.id))
        spiking = [f for f in st.capacity if fcs.get((st.id, f)) and fcs[(st.id, f)].calibration >= 1.3]
        if st.demand_multiplier >= 1.2 or spiking:
            out.append(AlertIn(f"spike:{st.id}", "demand_spike", "warning",
                               f"{st.name or st.id} demand ×{st.demand_multiplier:.2f}"
                               + (f", observed above forecast for {', '.join(spiking)}" if spiking else ""),
                               station_id=st.id))
    for rt in snap.routes:
        if rt.status != "AVAILABLE":
            out.append(AlertIn(f"route:{rt.id}", "route_disrupted", "warning",
                               f"Route {rt.id} is {rt.status}", route_id=rt.id))
    for d in snap.depots:
        if d.status != "OPEN":
            out.append(AlertIn(f"depot:{d.id}", "depot_constrained", "warning",
                               f"{d.name or d.id} is {d.status}", depot_id=d.id))
    for s in snap.supply_arrivals:
        if s.status == "ARRIVED":
            continue
        if s.status == "DELAYED":
            out.append(AlertIn(f"delay:{s.id}", "supply_delay", "warning",
                               f"Supply {s.id} ({s.fuel_type} → {s.depot_id}) delayed to tick {s.planned_tick}",
                               depot_id=s.depot_id, fuel=s.fuel_type))
        first = first_seen_supply.setdefault(s.id, s.quantity)
        if s.quantity < first * 0.95:
            out.append(AlertIn(f"shortfall:{s.id}", "supply_shortfall", "warning",
                               f"Supply {s.id} cut from {first:.0f} L to {s.quantity:.0f} L",
                               depot_id=s.depot_id, fuel=s.fuel_type))
    if snap.stale:
        out.append(AlertIn("stale", "data_stale", "warning", "Simulator reports stale data"))
    return out
