"""Detection (RS-05): turns the current snapshot + risks into the set of conditions that are true NOW.

Each condition has a stable `key`; Store.sync_alerts() opens an alert for a new key and resolves keys that
disappear, so this module stays pure and stateless (apart from the store's `first_seen_supply` memory).

- stockout_risk      risk level critical (RS-03)
- demand_spike       residual z-score: actual demand over the last 4 rows vs normal demand (profile × hour ×
                     region × base multiplier, WITHOUT spike events), relative to the station's own recent level.
                     The sim's noise is uniform ±n, so a 4-row mean alone can't pass z = 2√3 ≈ 3.46; with the
                     reference level's own error the largest noise-only z on both fixtures is 3.97 (2,200+
                     windows). Threshold z > 5; a ×1.8 spike scores z ≥ 7.7 from its first row.
                     Also: the sim's own demand_multiplier ≥ 1.2, and announced future spikes (info).
- supply_delay       arrival status DELAYED, or planned_tick later than when we first saw it
- supply_shortfall   arrival quantity cut below what we first saw
- route_disrupted / station_outage / depot_constrained   status changes, with the event's end tick if known
- data_stale         X-Simulator-Stale
"""

import math
from dataclasses import dataclass
from statistics import median

from app.intel.forecast import (
    DEFAULT_NOISE,
    PROFILES,
    UNIFORM_STD,
    Forecast,
    _profile_rate,
    base_multiplier,
    event_multiplier,
    spike_windows,
)
from app.intel.risk import Risk
from app.sim.models import SimEvent, Snapshot, Station

SPIKE_ROWS = 4  # recent rows scored
REFERENCE_ROWS = 24  # rows before them that set the station's normal level (6 sim hours)
MIN_REFERENCE_ROWS = 8
SPIKE_Z = 5.0  # noise-only max 3.97 on the fixtures; a ×1.8 spike's first row ≥ 7.7 (docs/results/detection.md)
MULTIPLIER_ALERT = 1.2
SHORTFALL_RATIO = 0.95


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


@dataclass
class Residual:
    fuel: str
    ratio: float  # recent demand / normal demand (1.0 = normal)
    z: float


def demand_residuals(snap: Snapshot, st: Station) -> list[Residual]:
    """Per fuel: how far the last SPIKE_ROWS demand rows are above normal, in noise standard errors."""
    if (st.demand_profile or "") not in PROFILES:
        return []  # no published shape to compare against; the multiplier signal still applies
    windows = spike_windows(snap, st)
    base = base_multiplier(snap, st, windows)
    noise = PROFILES[st.demand_profile or ""].get("noise", DEFAULT_NOISE)
    by_fuel: dict[str, list[tuple[int, float]]] = {}
    for row in snap.demand_history:
        if row.station_id == st.id and row.tick < snap.tick:
            by_fuel.setdefault(row.fuel_type, []).append((row.tick, row.demand_liters))

    out: list[Residual] = []
    for fuel, rows in by_fuel.items():
        rows.sort()
        recent = rows[-SPIKE_ROWS:]
        if len(recent) < SPIKE_ROWS:
            continue

        def normal(tick: int, fuel: str = fuel) -> float:
            return (_profile_rate(snap, st, fuel, tick) or 0.0) * base

        # the station's own level in the rows before (known spikes divided out), so a busier world isn't a "spike"
        ref = [
            d / (normal(t) * event_multiplier(windows, t))
            for t, d in rows[-(SPIKE_ROWS + REFERENCE_ROWS) : -SPIKE_ROWS]
            if normal(t) > 0
        ]
        level = median(ref) if len(ref) >= MIN_REFERENCE_ROWS else 1.0
        ratios = [d / (normal(t) * level) for t, d in recent if normal(t) > 0]
        if len(ratios) < SPIKE_ROWS:
            continue
        mean = sum(ratios) / len(ratios)
        # error of the recent mean + error of the reference level (a median: ~1.25× a mean's error)
        se = noise * UNIFORM_STD * math.sqrt(1 / len(ratios) + (1.25**2 / len(ref) if level != 1.0 else 0.0))
        out.append(Residual(fuel, mean, (mean - 1) / se if se > 0 else 0.0))
    return out


def _event_note(snap: Snapshot, st: Station) -> str:
    live = [(s, e, m) for s, e, m in spike_windows(snap, st) if s <= snap.tick - 1 <= e]
    if not live:
        return "no announced event"
    s, e, m = max(live, key=lambda w: w[2])
    return f"announced event ×{m:g} until tick {e}"


def _spike_alerts(snap: Snapshot, fcs: dict[tuple[str, str], Forecast]) -> list[AlertIn]:
    out: list[AlertIn] = []
    for st in snap.stations:
        high = [r for r in demand_residuals(snap, st) if r.z > SPIKE_Z]
        if not high and st.demand_multiplier < MULTIPLIER_ALERT:
            continue
        name = st.name or st.id
        if high:
            top = max(high, key=lambda r: r.ratio)
            fuels = ", ".join(r.fuel for r in sorted(high, key=lambda r: r.fuel))
            msg = f"{name} demand ×{top.ratio:.2f} above normal ({fuels}; z={top.z:.1f}), {_event_note(snap, st)}"
        else:
            msg = f"{name} demand multiplier ×{st.demand_multiplier:.2f} ({_event_note(snap, st)})"
        out.append(AlertIn(f"spike:{st.id}", "demand_spike", "warning", msg, station_id=st.id))

    for ev in snap.events:  # announced but not started yet: warn ahead (the forecast already includes it)
        if ev.type != "demand_spike" or ev.start_tick < snap.tick:
            continue
        hit = [st for st in snap.stations if any(w[0] == ev.start_tick for w in spike_windows(snap, st))]
        if not hit:
            continue
        mult = ev.parameters.get("multiplier", "?")
        hours = (ev.start_tick - snap.tick) * snap.instance.tick_minutes / 60
        out.append(
            AlertIn(
                f"spike_scheduled:{ev.id}",
                "demand_spike",
                "info",
                f"Demand spike ×{mult} scheduled at tick {ev.start_tick} (in {hours:.1f} h) for "
                f"{', '.join(st.name or st.id for st in hit)}",
                station_id=hit[0].id if len(hit) == 1 else None,
            )
        )
    return out


def _until(snap: Snapshot, type_: str, id_key: str, entity_id: str) -> str:
    """' until tick N' if an active event of this type explains the status."""
    ends = [ev.end_tick for ev in snap.events if _covers(ev, type_, id_key, entity_id, snap.tick - 1)]
    return f" until tick {max(e for e in ends if e is not None)}" if any(e is not None for e in ends) else ""


def _covers(ev: SimEvent, type_: str, id_key: str, entity_id: str, tick: int) -> bool:
    if ev.type != type_ or ev.end_tick is None or not ev.start_tick <= tick <= ev.end_tick:
        return False
    ids = ev.parameters.get(id_key)
    return not ids or (isinstance(ids, list) and entity_id in [str(i) for i in ids])


def detect(
    snap: Snapshot,
    risks: list[Risk],
    fcs: dict[tuple[str, str], Forecast],
    first_seen_supply: dict[str, float],
) -> list[AlertIn]:
    out: list[AlertIn] = []
    for r in risks:
        if r.level == "critical":
            when = f"in {r.hours_to_stockout:.1f}h" if r.hours_to_stockout is not None else "likely"
            out.append(
                AlertIn(
                    f"stockout:{r.station_id}:{r.fuel}",
                    "stockout_risk",
                    "critical",
                    f"{r.station_id} {r.fuel} stockout {when} (p={r.p_stockout:.0%})",
                    station_id=r.station_id,
                    fuel=r.fuel,
                )
            )
    out += _spike_alerts(snap, fcs)
    for st in snap.stations:
        if st.status != "OPEN":
            out.append(
                AlertIn(
                    f"outage:{st.id}",
                    "station_outage",
                    "critical",
                    f"{st.name or st.id} is {st.status}{_until(snap, 'station_outage', 'station_ids', st.id)}",
                    station_id=st.id,
                )
            )
    for rt in snap.routes:
        if rt.status != "AVAILABLE":
            out.append(
                AlertIn(
                    f"route:{rt.id}",
                    "route_disrupted",
                    "warning",
                    f"Route {rt.id} is {rt.status}{_until(snap, 'route_disruption', 'route_ids', rt.id)}",
                    route_id=rt.id,
                )
            )
    for d in snap.depots:
        if d.status != "OPEN":
            policy = ": planning with 50% dispatch capacity" if d.status == "CONSTRAINED" else ": not shippable"
            out.append(
                AlertIn(
                    f"depot:{d.id}",
                    "depot_constrained",
                    "warning",
                    f"{d.name or d.id} is {d.status}{_until(snap, 'depot_constraint', 'depot_ids', d.id)}{policy}",
                    depot_id=d.id,
                )
            )
    for s in snap.supply_arrivals:
        if s.status == "ARRIVED":
            continue
        # first_seen_supply is the store's memory across ticks: "<id>" = quantity, "<id>@tick" = planned tick
        first_qty = first_seen_supply.setdefault(s.id, s.quantity)
        first_tick = int(first_seen_supply.setdefault(f"{s.id}@tick", float(s.planned_tick)))
        late = s.planned_tick - first_tick
        if s.status == "DELAYED" or late > 0:
            by = f" by {late} ticks ({late * snap.instance.tick_minutes / 60:.1f} h)" if late > 0 else ""
            out.append(
                AlertIn(
                    f"delay:{s.id}",
                    "supply_delay",
                    "warning",
                    f"Supply {s.id} ({s.fuel_type} {s.quantity:,.0f} L → {s.depot_id}) delayed{by}, "
                    f"now due at tick {s.planned_tick}",
                    depot_id=s.depot_id,
                    fuel=s.fuel_type,
                )
            )
        if s.quantity < first_qty * SHORTFALL_RATIO:
            out.append(
                AlertIn(
                    f"shortfall:{s.id}",
                    "supply_shortfall",
                    "warning",
                    f"Supply {s.id} ({s.fuel_type} → {s.depot_id}) cut from {first_qty:,.0f} L to {s.quantity:,.0f} L",
                    depot_id=s.depot_id,
                    fuel=s.fuel_type,
                )
            )
    if snap.stale:
        out.append(AlertIn("stale", "data_stale", "warning", "Simulator reports stale data"))
    return out
