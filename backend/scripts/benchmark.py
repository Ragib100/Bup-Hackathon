"""Greedy vs LP over 2 simulated days → docs/results/optimizer.md (RS-06).

Run from backend/:  uv run python -m scripts.benchmark [--sim URL] [--ticks 192]
Test-only tool: it RESETS and steps the simulator it points at (/admin/*), like probe_sim.py.
Never point it at a simulator someone else is using (e.g. the judges').

Each run = /admin/reset → pause → [inject the scenario's events] → repeat N times: our real pipeline
(snapshot → forecast → risk → plan → auto-approve through the real DecisionService → POST /v1/allocations)
then /admin/step. Auto mode approves every recommendation (confidence threshold 0) so both planners are
judged on the plan alone. Score = the simulator's own /v1/metrics at the end.
"""

import argparse
import asyncio
import time
from collections import Counter
from pathlib import Path
from typing import Any

import httpx

import app.pipeline as pipeline
from app.config import settings
from app.decisions.service import DecisionService
from app.intel import optimize
from app.pipeline import Engine
from app.sim.client import SimClient
from app.state.store import Store

OUT = Path(__file__).resolve().parents[2] / "docs" / "results" / "optimizer.md"

# Scenarios. Ids are discovered from the world (first region / its first route / second depot), not hard-coded.
SCENARIOS = ["baseline", "crisis", "stress"]
ALL_SCENARIOS = [*SCENARIOS, "stress-b"]  # stress-b: a different scarcity mix, never used in RL training


def crisis_events(world: dict[str, Any]) -> list[dict[str, Any]]:
    """The demo crisis (PLAN.md) squeezed into 2 days: a regional spike, a disrupted home route, delayed supply."""
    region = world["regions"][0]["id"]
    st = next(s for s in world["stations"] if s["region_id"] == region)
    route = next(r for r in world["routes"] if r["destination_station_id"] == st["id"])
    depot = world["depots"][-1]["id"]
    return [
        {"type": "demand_spike", "start_tick": 16, "duration_ticks": 48,
         "parameters": {"multiplier": 1.8, "region_ids": [region]}},
        {"type": "route_disruption", "start_tick": 24, "duration_ticks": 32,
         "parameters": {"route_ids": [route["id"]]}},
        {"type": "shipment_delay", "start_tick": 8, "duration_ticks": 1,
         "parameters": {"delay_ticks": 8, "depot_ids": [depot], "fuel_types": ["DIESEL"]}},
    ]


def stress_events(world: dict[str, Any]) -> list[dict[str, Any]]:
    """Depots cannot serve everyone: demand ×2.5 everywhere, the first depot CONSTRAINED, all supply cut to 40%.
    This is where sharing scarce depot capacity (LP) can differ from most-urgent-first (greedy)."""
    return [
        {"type": "demand_spike", "start_tick": 4, "duration_ticks": 150, "parameters": {"multiplier": 2.5}},
        {"type": "depot_constraint", "start_tick": 4, "duration_ticks": 150,
         "parameters": {"depot_ids": [world["depots"][0]["id"]]}},
        {"type": "supply_shortfall", "start_tick": 1, "duration_ticks": 190, "parameters": {"factor": 0.4}},
    ]


class Disturbed(Exception):
    pass


def stress_b_events(world: dict[str, Any]) -> list[dict[str, Any]]:
    """Unseen by RL training: milder spike on one region only, the OTHER depot constrained, harsher supply cut."""
    return [
        {"type": "demand_spike", "start_tick": 6, "duration_ticks": 150,
         "parameters": {"multiplier": 2.2, "region_ids": [world["regions"][-1]["id"]]}},
        {"type": "depot_constraint", "start_tick": 4, "duration_ticks": 150,
         "parameters": {"depot_ids": [world["depots"][-1]["id"]]}},
        {"type": "supply_shortfall", "start_tick": 1, "duration_ticks": 190, "parameters": {"factor": 0.3}},
    ]


async def run(sim_url: str, engine_name: str, scenario: str, ticks: int) -> dict[str, Any]:
    admin = httpx.AsyncClient(base_url=sim_url, timeout=30)
    await admin.post("/admin/reset")
    await admin.post("/admin/pause")
    if scenario != "baseline":
        world = {k: (await admin.get(f"/v1/{k}")).json() for k in ("regions", "stations", "routes", "depots")}
        events = {"crisis": crisis_events, "stress": stress_events, "stress-b": stress_b_events}[scenario]
        for e in events(world):
            (await admin.post("/admin/events", json=e)).raise_for_status()

    start_tick = (await admin.get("/v1/instance")).json()["tick"]
    settings.auto_confidence_min = 0.0
    def planner(snap: Any, risks: Any, fcs: Any) -> Any:
        return optimize.plan(snap, risks, fcs, engine=engine_name)

    pipeline.plan = planner
    store, client = Store(), SimClient(sim_url)
    engine = Engine(store, client, DecisionService(store, client))
    engine.mode = "auto"
    plan_ms: list[float] = []
    started = time.perf_counter()
    for _ in range(ticks):
        t0 = time.perf_counter()
        await engine.run_once()
        plan_ms.append((time.perf_counter() - t0) * 1000)
        (await admin.post("/admin/step")).raise_for_status()
    await engine.run_once()
    end_tick = (await admin.get("/v1/instance")).json()["tick"]
    if end_tick != start_tick + ticks:  # someone else ran/stepped the sim: the score is not comparable
        await client.close()
        await admin.aclose()
        raise Disturbed(f"sim at tick {end_tick}, expected {start_tick + ticks}")
    m = (await admin.get("/v1/metrics")).json()
    allocs = (await admin.get("/v1/allocations")).json()
    await client.close()
    await admin.aclose()
    submitted = [d for d in store.decisions if d.action == "approve"]
    return {
        "engine": engine_name, "scenario": scenario, "ticks": ticks,
        "service_level": m.get("service_level", 0.0), "unmet": m.get("unmet_demand_liters", 0.0),
        "served": m.get("served_demand_liters", 0.0), "failures": m.get("allocation_failures", 0),
        "shipments": len(allocs), "liters_shipped": sum(a["quantity"] for a in allocs),
        "rejected": sum(1 for d in submitted if d.error_code),
        "codes": ", ".join(f"{c}×{n}" for c, n in
                           Counter(d.error_code for d in submitted if d.error_code).items()) or "–",
        "fallbacks": store.fallbacks.get("optimizer", 0),
        "run_ms_p50": sorted(plan_ms)[len(plan_ms) // 2], "wall_s": time.perf_counter() - started,
    }


def report(rows: list[dict[str, Any]], sim_url: str) -> str:
    lines = [
        "# Optimizer benchmark (RS-06)",
        f"Generated by `backend/scripts/benchmark.py` against {sim_url} (scenario from the sim, seed as configured). "
        f"Each run: reset, {rows[0]['ticks']} ticks (2 sim days), our real pipeline in auto mode approving every "
        "recommendation. Score = the simulator's own `/v1/metrics`. Re-run: "
        "`cd backend && uv run python -m scripts.benchmark`.",
        "",
        "| scenario | engine | service level | unmet L | served L | failed allocations | approvals not sent (codes) | "
        "shipments | L shipped | pipeline p50 ms |",
        "|---|---|---|---|---|---|---|---|---|---|",
    ]
    for r in rows:
        lines.append(
            f"| {r['scenario']} | {r['engine']} | {r['service_level']:.2%} | {r['unmet']:,.0f} | {r['served']:,.0f} | "
            f"{r['failures']} | {r['rejected']} ({r['codes']}) | {r['shipments']} | {r['liters_shipped']:,.0f} | "
            f"{r['run_ms_p50']:.0f} |")
    return "\n".join(lines) + "\n"


async def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--sim", default="http://localhost:8000")
    ap.add_argument("--ticks", type=int, default=192)
    ap.add_argument("--engines", default="greedy,lp", help="comma list of greedy, lp, rl")
    ap.add_argument("--scenarios", default=",".join(SCENARIOS), help=f"comma list of {ALL_SCENARIOS}")
    ap.add_argument("--out", default=str(OUT))
    args = ap.parse_args()
    rows = []
    for scenario in args.scenarios.split(","):
        for engine_name in args.engines.split(","):
            for attempt in range(3):
                try:
                    r = await run(args.sim, engine_name, scenario, args.ticks)
                    break
                except Disturbed as e:
                    print(f"{scenario:8} {engine_name:6} disturbed ({e}), retry {attempt + 1}", flush=True)
            else:
                raise SystemExit("the simulator keeps being stepped by something else; stop it and re-run")
            print(f"{scenario:8} {engine_name:6} service {r['service_level']:.2%} unmet {r['unmet']:,.0f} L "
                  f"failures {r['failures']} rejected {r['rejected']} ({r['wall_s']:.0f}s)", flush=True)
            rows.append(r)
    text = report(rows, args.sim)
    Path(args.out).write_text(text)  # noqa: ASYNC240 - one write at the very end
    print(f"\nwritten: {args.out}")


if __name__ == "__main__":
    asyncio.run(main())
