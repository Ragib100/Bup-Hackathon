# /// script
# requires-python = ">=3.12"
# dependencies = ["httpx>=0.27"]
# ///
"""Answer the simulator questions the planner depends on (RS-01, Rashed).

Run from backend/:  uv run scripts/probe_sim.py [--sim URL]
Writes docs/results/sim-probes.md and prints it.

Test-only tool: it RESETS and steps the simulator it points at (/admin/*), like record_fixtures.py.
Every experiment starts from /admin/reset + /admin/pause, so the results are deterministic.

  A  allocation timing: when depot stock is taken, departure/arrival ticks, replay status, cancel refund
  B  dispatch capacity: what "per tick" counts (PENDING only, or also IN_TRANSIT)
  C  depot_constraint: does CONSTRAINED change dispatch capacity, acceptance, or departures
  D  station overflow: the capacity check ignores in-transit; is the overflow on arrival lost
Ids are discovered from the API (first depot, its two fastest routes), not hard-coded.
"""

from __future__ import annotations

import argparse
import os
from pathlib import Path
from typing import Any

import httpx

OUT = Path(__file__).resolve().parents[2] / "docs" / "results" / "sim-probes.md"


class Sim:
    def __init__(self, url: str) -> None:
        self.c = httpx.Client(base_url=url.rstrip("/"), timeout=10)
        self.n = 0  # idempotency key counter

    def get(self, path: str) -> Any:
        r = self.c.get(path)
        r.raise_for_status()
        return r.json()

    def admin(self, path: str, body: dict[str, Any] | None = None) -> Any:
        r = self.c.post(f"/admin/{path}", json=body)
        r.raise_for_status()
        return r.json() if r.content else None

    def fresh(self) -> int:
        self.admin("reset")
        self.admin("pause")
        return self.tick()

    def tick(self) -> int:
        return int(self.get("/v1/instance")["tick"])

    def step(self, n: int = 1) -> int:
        for _ in range(n):
            self.admin("step")
        return self.tick()

    def depot(self, depot_id: str) -> dict[str, Any]:
        return self.get(f"/v1/depots/{depot_id}")

    def station(self, station_id: str) -> dict[str, Any]:
        return self.get(f"/v1/stations/{station_id}")

    def alloc(self, route: dict[str, Any], fuel: str, qty: float, key: str | None = None) -> tuple[int, Any]:
        """POST /v1/allocations → (http status, body). Never raises on 4xx."""
        self.n += 1
        body = {
            "idempotency_key": key or f"probe-{self.n}",
            "source_depot_id": route["source_depot_id"],
            "destination_station_id": route["destination_station_id"],
            "route_id": route["id"],
            "fuel_type": fuel,
            "quantity": qty,
        }
        r = self.c.post("/v1/allocations", json=body)
        return r.status_code, r.json()

    def allocation(self, alloc_id: int) -> dict[str, Any]:
        return next(a for a in self.get("/v1/allocations") if a["id"] == alloc_id)


def code(status: int, body: Any) -> str:
    if status < 300:
        return f"{status} {body.get('status', '')}".strip()
    detail = body.get("detail") if isinstance(body, dict) else None
    return f"{status} {detail.get('code') if isinstance(detail, dict) else detail}"


def pick(sim: Sim) -> tuple[dict[str, Any], dict[str, Any], dict[str, Any], str]:
    """First depot, and its two fastest AVAILABLE routes to different stations."""
    depot = sim.get("/v1/depots")[0]
    routes = sorted(
        (r for r in sim.get("/v1/routes") if r["source_depot_id"] == depot["id"] and r["status"] == "AVAILABLE"),
        key=lambda r: r["transit_ticks"],
    )
    r1 = routes[0]
    r2 = next(r for r in routes if r["destination_station_id"] != r1["destination_station_id"])
    fuel = "DIESEL" if "DIESEL" in depot["inventory"] else next(iter(depot["inventory"]))
    return depot, r1, r2, fuel


def exp_a(sim: Sim, lines: list[str]) -> None:
    t0 = sim.fresh()
    depot, r1, _, fuel = pick(sim)
    d = depot["id"]
    inv0 = sim.depot(d)["inventory"][fuel]
    st, a = sim.alloc(r1, fuel, 3000, key="probe-a1")
    inv_created = sim.depot(d)["inventory"][fuel]
    st_replay, _ = sim.alloc(r1, fuel, 3000, key="probe-a1")
    st_mismatch, b_mismatch = sim.alloc(r1, fuel, 2000, key="probe-a1")
    _, c = sim.alloc(r1, fuel, 1000)
    inv_before_cancel = sim.depot(d)["inventory"][fuel]
    rc = sim.c.post(f"/v1/allocations/{c['id']}/cancel")
    inv_after_cancel = sim.depot(d)["inventory"][fuel]
    rc2 = sim.c.post(f"/v1/allocations/{c['id']}/cancel")

    t1 = sim.step()
    a1 = sim.allocation(a["id"])
    inv_departed = sim.depot(d)["inventory"][fuel]
    station_inv: list[str] = []
    arrived = None
    for _ in range(r1["transit_ticks"] + 4):
        s_inv = sim.station(r1["destination_station_id"])["inventory"][fuel]
        cur = sim.allocation(a["id"])
        station_inv.append(f"t{sim.tick()}: {cur['status']} station {s_inv:,.0f} L")
        if cur["status"] == "ARRIVED":
            arrived = cur
            break
        sim.step()

    again = rc2.json().get("detail", {}) if rc2.content else {}
    again_code = again.get("code", "") if isinstance(again, dict) else ""
    lines += [
        "## A. Allocation timing and depot stock",
        f"Route `{r1['id']}` (transit {r1['transit_ticks']}), {fuel} 3,000 L, created at tick {t0}.",
        "",
        "| check | result |",
        "|---|---|",
        f"| POST new | {code(st, a)} |",
        f"| depot {fuel} before → after create (PENDING) | {inv0:,.0f} → {inv_created:,.0f} L "
        f"(**{'taken at creation' if inv_created < inv0 else 'not taken yet'}**) |",
        f"| after 1 step (tick {t1}): status / departure_tick / expected_arrival_tick | "
        f"{a1['status']} / {a1['departure_tick']} / {a1['expected_arrival_tick']} |",
        f"| depot {fuel} after departure | {inv_departed:,.0f} L |",
        f"| actual arrival | tick {arrived['actual_arrival_tick'] if arrived else 'not within window'} |",
        f"| idempotent replay (same key + body) | HTTP **{st_replay}** |",
        f"| same key, different body | {code(st_mismatch, b_mismatch)} |",
        f"| cancel PENDING: depot before → after | {inv_before_cancel:,.0f} → {inv_after_cancel:,.0f} L "
        f"(HTTP {rc.status_code}) |",
        f"| cancel again | HTTP {rc2.status_code} {again_code} |",
        "",
        "Station inventory per tick: " + " · ".join(station_inv),
        "",
    ]


def dispatch_probe(sim: Sim, depot: dict[str, Any], r1: dict[str, Any], r2: dict[str, Any], fuel: str) -> list[str]:
    """Fill the depot's dispatch capacity this tick, try 500 L more, then step and retry."""
    d = sim.depot(depot["id"])
    cap = float(d["dispatch_capacity_per_tick"])
    q1 = min(r1["max_shipment"], cap / 2)
    q2 = min(r2["max_shipment"], cap - q1)
    out = [f"dispatch_capacity_per_tick = {cap:,.0f} (depot status {d['status']})"]
    s1, b1 = sim.alloc(r1, fuel, q1)
    s2, b2 = sim.alloc(r2, fuel, q2)
    s3, b3 = sim.alloc(r1, fuel, 500)
    out.append(f"tick {sim.tick()}: {q1:,.0f} L → {code(s1, b1)} · {q2:,.0f} L → {code(s2, b2)}")
    out.append(f"then +500 L the same tick → {code(s3, b3)}")
    sim.step()
    statuses = [sim.allocation(b["id"])["status"] for s, b in ((s1, b1), (s2, b2)) if s < 300]
    s4, b4 = sim.alloc(r1, fuel, 500)
    out.append(f"after 1 step (tick {sim.tick()}), first two are {statuses}: +500 L → {code(s4, b4)}")
    return out


def exp_b(sim: Sim, lines: list[str]) -> None:
    sim.fresh()
    depot, r1, r2, fuel = pick(sim)
    lines += ["## B. Dispatch capacity (depot OPEN)", *[f"- {x}" for x in dispatch_probe(sim, depot, r1, r2, fuel)], ""]


def exp_c(sim: Sim, lines: list[str]) -> None:
    t0 = sim.fresh()
    depot, r1, r2, fuel = pick(sim)
    sim.admin(
        "events",
        {"type": "depot_constraint", "start_tick": t0, "duration_ticks": 6, "parameters": {"depot_ids": [depot["id"]]}},
    )
    sim.step()  # events start on a step
    d = sim.depot(depot["id"])
    ev = sim.get("/v1/events")[0]
    lines += [
        "## C. depot_constraint",
        f"- after 1 step: depot status **{d['status']}**, event {ev['status']} ({ev['start_tick']}→{ev['end_tick']}), "
        f"dispatch_capacity_per_tick {d['dispatch_capacity_per_tick']:,.0f} "
        f"(was {depot['dispatch_capacity_per_tick']:,.0f})",
        *[f"- {x}" for x in dispatch_probe(sim, depot, r1, r2, fuel)],
    ]
    sim.step(8)
    lines += [f"- after the event (tick {sim.tick()}): depot status {sim.depot(depot['id'])['status']}", ""]


def exp_d(sim: Sim, lines: list[str]) -> None:
    sim.fresh()
    depot, r1, _, fuel = pick(sim)
    s = sim.station(r1["destination_station_id"])
    inv, cap = s["inventory"][fuel], s["capacity"][fuel]
    q = min(r1["max_shipment"], cap - inv, float(depot["dispatch_capacity_per_tick"]) / 2)
    s1, b1 = sim.alloc(r1, fuel, q)
    s2, b2 = sim.alloc(r1, fuel, q)  # accepted only if the capacity check ignores in-transit
    before = sim.get("/v1/metrics")
    rows: list[str] = []
    for _ in range(r1["transit_ticks"] + 2):
        sim.step()
        rows.append(f"t{sim.tick()}: {sim.station(s['id'])['inventory'][fuel]:,.0f} L")
    after = sim.get("/v1/metrics")
    statuses = [sim.allocation(b["id"])["status"] for st, b in ((s1, b1), (s2, b2)) if st < 300]
    lines += [
        "## D. Station overflow",
        f"- `{s['id']}` {fuel}: {inv:,.0f} / {cap:,.0f} L. Two shipments of {q:,.0f} L: "
        f"{code(s1, b1)} · {code(s2, b2)} (2nd accepted ⇒ the capacity check ignores in-transit)",
        f"- final statuses {statuses}; station per tick: " + " · ".join(rows),
        f"- capacity is {cap:,.0f} L: a value stuck at capacity after arrival ⇒ the overflow is lost",
        f"- metrics.allocation_liters {before['allocation_liters']:,.0f} → {after['allocation_liters']:,.0f}",
        "",
    ]


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--sim", default=os.environ.get("SIM_BASE_URL", "http://localhost:8000"))
    args = ap.parse_args()
    sim = Sim(args.sim)
    inst = sim.get("/v1/instance")
    lines = [
        "# Simulator probes (RS-01)",
        f"Generated by `backend/scripts/probe_sim.py` against {args.sim} (scenario `{inst.get('scenario_id')}`, "
        f"seed {inst.get('seed')}). Re-run: `cd backend && uv run scripts/probe_sim.py`.",
        "",
    ]
    for exp in (exp_a, exp_b, exp_c, exp_d):
        try:
            exp(sim, lines)
        except Exception as e:  # one broken probe must not hide the others
            lines += [f"## {exp.__name__}: FAILED `{type(e).__name__}: {e}`", ""]
    sim.fresh()  # leave the sim clean and paused
    text = "\n".join(lines)
    OUT.write_text(text + "\n", encoding="utf-8")
    print(text)
    print(f"\nwritten: {OUT}")


if __name__ == "__main__":
    main()
