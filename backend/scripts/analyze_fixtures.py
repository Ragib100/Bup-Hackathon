"""Check the SIMULATOR.md demand formula against recorded fixtures (RS-01, Rashed).

Run from backend/:  uv run python scripts/analyze_fixtures.py
Prints the markdown tables used in docs/results/data-notes.md.

Formula under test:
    demand/tick = daily/96 x hour_factor x region_factor x demand_multiplier x (1 + noise)
Profile tables below are the documented prior only (not used in app logic).
"""

from __future__ import annotations

import json
import statistics as st
from collections import defaultdict
from datetime import datetime
from pathlib import Path
from typing import Any

FIXTURES = Path(__file__).resolve().parent.parent / "tests" / "fixtures"

DAILY = {  # profile -> fuel -> litres/day
    "urban_high": {"DIESEL": 8500, "PETROL": 10500, "OCTANE": 5600},
    "industrial": {"DIESEL": 14000, "PETROL": 4500, "OCTANE": 2200},
    "highway": {"DIESEL": 10500, "PETROL": 11000, "OCTANE": 6200},
    "regional": {"DIESEL": 7200, "PETROL": 7600, "OCTANE": 3600},
}
NOISE = {"urban_high": 0.10, "industrial": 0.08, "highway": 0.12, "regional": 0.10}


def hour_factor(profile: str, hour: int) -> float:
    if profile == "industrial":
        return 1.55 if 6 <= hour < 18 else 0.45
    if profile == "highway":
        return 1.35 if 6 <= hour < 10 or 16 <= hour < 21 else 0.75
    if profile == "urban_high":
        return 1.45 if 7 <= hour < 10 or 16 <= hour < 21 else 0.70
    if profile == "regional":
        return 1.25 if 7 <= hour < 21 else 0.65
    return 1.0


def load(name: str) -> dict[str, Any]:
    return json.loads((FIXTURES / f"{name}.json").read_text())


def world(d: dict[str, Any]) -> tuple[dict[str, dict[str, Any]], dict[str, float]]:
    s0 = d["states"][0]
    return {s["id"]: s for s in s0["stations"]}, {r["id"]: r["demand_factor"] for r in s0["regions"]}


def multiplier_at(d: dict[str, Any], station: str, tick: int) -> float:
    """Multiplier in force while demand row `tick` was generated (state after the step)."""
    ticks = d["ticks"]
    i = min(tick + 1, len(ticks) - 1)
    return float(ticks[i]["stations"][station]["demand_multiplier"] or 1.0)


def ratios(d: dict[str, Any], hour_shift: int = 0) -> dict[tuple[str, str], list[float]]:
    stations, regions = world(d)
    out: dict[tuple[str, str], list[float]] = defaultdict(list)
    for r in d["demand_history"]:
        s = stations[r["station_id"]]
        prof = s["demand_profile"]
        hour = (datetime.fromisoformat(r["sim_time"].replace("Z", "")).hour + hour_shift) % 24
        exp = (
            DAILY[prof][r["fuel_type"]]
            / 96
            * hour_factor(prof, hour)
            * regions[s["region_id"]]
            * multiplier_at(d, s["id"], r["tick"])
        )
        out[(prof, r["fuel_type"])].append(r["demand_liters"] / exp)
    return out


def formula_table(d: dict[str, Any]) -> None:
    print("| profile | fuel | n | mean ratio | std | min | max | doc noise |")
    print("|---|---|---|---|---|---|---|---|")
    for (prof, fuel), xs in sorted(ratios(d).items()):
        print(
            f"| {prof} | {fuel} | {len(xs)} | {st.mean(xs):.3f} | {st.pstdev(xs):.3f} "
            f"| {min(xs):.3f} | {max(xs):.3f} | ±{NOISE[prof]:.2f} |"
        )
    allx = [x for xs in ratios(d).values() for x in xs]
    for shift in (-1, 0, 1):
        ys = [x for xs in ratios(d, shift).values() for x in xs]
        print(f"\nhour shift {shift:+d}: overall ratio std {st.pstdev(ys):.4f}")
    print(f"overall mean ratio {st.mean(allx):.4f}")


def hourly_table(d: dict[str, Any]) -> None:
    stations, regions = world(d)
    acc: dict[tuple[str, int], list[float]] = defaultdict(list)
    for r in d["demand_history"]:
        s = stations[r["station_id"]]
        prof = s["demand_profile"]
        hour = datetime.fromisoformat(r["sim_time"].replace("Z", "")).hour
        base = DAILY[prof][r["fuel_type"]] / 96 * regions[s["region_id"]]
        acc[(prof, hour)].append(r["demand_liters"] / base)
    profs = sorted({p for p, _ in acc})
    print("| hour | " + " | ".join(profs) + " |")
    print("|---|" + "---|" * len(profs))
    for h in range(24):
        cells = []
        for p in profs:
            obs = st.mean(acc[(p, h)])
            exp = hour_factor(p, h)
            flag = "" if abs(obs - exp) / exp < 0.1 else " ⚠"
            cells.append(f"{obs:.2f} ({exp:.2f}){flag}")
        print(f"| {h:02d} | " + " | ".join(cells) + " |")


def stockout_table(d: dict[str, Any]) -> None:
    first: dict[tuple[str, str], int] = {}
    unmet: dict[tuple[str, str], float] = defaultdict(float)
    for r in d["demand_history"]:
        k = (r["station_id"], r["fuel_type"])
        if r["unmet_liters"] > 0:
            first.setdefault(k, r["tick"])
            unmet[k] += r["unmet_liters"]
    stations, _ = world(d)
    print("| station | fuel | start inv L | first unmet tick | sim time | unmet L (2 days) |")
    print("|---|---|---|---|---|---|")
    for sid in sorted(stations):
        for fuel in ("DIESEL", "PETROL", "OCTANE"):
            k = (sid, fuel)
            t = first.get(k)
            when = f"day {t // 96 + 1} {(t % 96) // 4:02d}:{(t % 4) * 15:02d}" if t is not None else "never"
            inv = stations[sid]["inventory"][fuel]
            first_t = t if t is not None else "-"
            print(f"| {sid} | {fuel} | {inv:,.0f} | {first_t} | {when} | {unmet[k]:,.0f} |")
    m = d["ticks"][-1]["metrics"]
    print(f"\nfinal metrics: service_level {m['service_level']:.3f}, unmet {m['unmet_demand_liters']:,.0f} L")


def depot_table(d: dict[str, Any]) -> None:
    arr = d["states"][-1]["supply_arrivals"]
    print(f"supply arrivals: {len(arr)} total, planned ticks {sorted({a['planned_tick'] for a in arr})}")
    first, last = d["ticks"][0]["depots"], d["ticks"][-1]["depots"]
    for dep in sorted(first):
        print(f"  {dep}: start {first[dep]['inventory']} -> end {last[dep]['inventory']}")


def spike_check(base: dict[str, Any], spike: dict[str, Any]) -> None:
    ev = spike["meta"]["injected_events"][0]
    start, dur = ev["start_tick"], ev["duration_ticks"]
    stations, _ = world(spike)
    b = {(r["station_id"], r["fuel_type"], r["tick"]): r["demand_liters"] for r in base["demand_history"]}
    print("| station | ticks | spike/baseline demand |")
    print("|---|---|---|")
    end = start + dur
    windows = ((start - 8, start, "before"), (start, end, "during"), (end, end + 8, "after"))
    for sid in sorted(stations):
        for lo, hi, label in windows:
            xs = [
                r["demand_liters"] / b[(sid, r["fuel_type"], r["tick"])]
                for r in spike["demand_history"]
                if r["station_id"] == sid and lo <= r["tick"] < hi and b.get((sid, r["fuel_type"], r["tick"]))
            ]
            print(f"| {sid} | {label} {lo}-{hi - 1} | {st.mean(xs):.3f} |")
    for t in range(start - 1, start + 3):
        row = [r for r in spike["demand_history"] if r["tick"] == t and r["station_id"] == "station-mirpur"]
        mult = multiplier_at(spike, "station-mirpur", t)
        base_d = sum(b[(r["station_id"], r["fuel_type"], t)] for r in row)
        got = sum(r["demand_liters"] for r in row)
        print(f"  tick {t}: mirpur demand {got:.0f} vs base {base_d:.0f}, mult after step {mult}")


def main() -> None:
    base, spike = load("baseline"), load("spike")
    print("## formula check (baseline)\n")
    formula_table(base)
    print("\n## hourly shape: observed/expected\n")
    hourly_table(base)
    print("\n## stockouts (no allocations)\n")
    stockout_table(base)
    print()
    depot_table(base)
    print("\n## spike\n")
    spike_check(base, spike)
    print("\n## spike run stockouts\n")
    stockout_table(spike)


if __name__ == "__main__":
    main()
