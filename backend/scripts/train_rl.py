"""Train the RL fill-target policy (intel/rl.py) with Q-learning on the simulator → backend/models/rl_policy.json.

Run from backend/:  uv run python -m scripts.train_rl [--sim URL] [--episodes 16] [--ticks 96]
Test-only tool: RESETS and steps the simulator (like benchmark.py). Never point it at the judges' simulator.

Every episode is a randomized crisis (demand ×1.6-2.8 everywhere, a random CONSTRAINED depot, supply cut to 30-70%)
so the policy learns a rule for scarcity, not one memorized world. Our real pipeline runs each tick in auto mode;
the policy only picks greedy's fill target. Reward = −unmet liters during the tick / 1000.
"""

import argparse
import asyncio
import random
import time
from datetime import UTC, datetime
from typing import Any

import httpx

import app.pipeline as pipeline
from app.config import settings
from app.decisions.service import DecisionService
from app.intel import greedy, rl
from app.pipeline import Engine
from app.sim.client import SimClient
from app.state.store import Store

ALPHA, GAMMA = 0.3, 0.9


def random_crisis(world: dict[str, Any], rng: random.Random, ticks: int) -> list[dict[str, Any]]:
    return [
        {"type": "demand_spike", "start_tick": rng.randint(1, 8), "duration_ticks": ticks,
         "parameters": {"multiplier": round(rng.uniform(1.6, 2.8), 2)}},
        {"type": "depot_constraint", "start_tick": 1, "duration_ticks": ticks,
         "parameters": {"depot_ids": [rng.choice(world["depots"])["id"]]}},
        {"type": "supply_shortfall", "start_tick": 1, "duration_ticks": ticks,
         "parameters": {"factor": round(rng.uniform(0.3, 0.7), 2)}},
    ]


async def episode(sim_url: str, policy: rl.QPolicy, epsilon: float, ticks: int, rng: random.Random) -> float:
    admin = httpx.AsyncClient(base_url=sim_url, timeout=30)
    await admin.post("/admin/reset")
    await admin.post("/admin/pause")
    world = {k: (await admin.get(f"/v1/{k}")).json() for k in ("depots",)}
    for e in random_crisis(world, rng, ticks):
        (await admin.post("/admin/events", json=e)).raise_for_status()

    last: dict[str, Any] = {}

    def planner(snap: Any, risks: Any, fcs: Any) -> Any:
        s = rl.state_of(snap, risks)
        a = policy.act(s, epsilon, rng)
        last.update(state=s, action=a)
        return greedy.plan(snap, risks, fcs, fill_target=rl.ACTIONS[a])

    pipeline.plan = planner
    settings.auto_confidence_min = 0.0
    store, client = Store(), SimClient(sim_url)
    engine = Engine(store, client, DecisionService(store, client))
    engine.mode = "auto"
    unmet_prev = (await admin.get("/v1/metrics")).json()["unmet_demand_liters"]
    prev: tuple[str, int, float] | None = None
    for _ in range(ticks):
        last.clear()
        await engine.run_once()
        if prev is not None and "state" in last:
            policy.update(prev[0], prev[1], prev[2], last["state"], ALPHA, GAMMA)
        (await admin.post("/admin/step")).raise_for_status()
        unmet = (await admin.get("/v1/metrics")).json()["unmet_demand_liters"]
        reward = -(unmet - unmet_prev) / 1000
        unmet_prev = unmet
        prev = (last["state"], last["action"], reward) if "state" in last else None
    await client.close()
    await admin.aclose()
    return float(unmet_prev)


async def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--sim", default="http://localhost:8000")
    ap.add_argument("--episodes", type=int, default=16)
    ap.add_argument("--ticks", type=int, default=96)
    args = ap.parse_args()
    rng = random.Random(7)
    policy = rl.QPolicy()
    started = time.perf_counter()
    for ep in range(args.episodes):
        eps = max(0.05, 0.5 * (1 - ep / max(args.episodes - 1, 1)))
        unmet = await episode(args.sim, policy, eps, args.ticks, rng)
        print(f"episode {ep + 1:2}/{args.episodes} ε={eps:.2f} unmet {unmet:,.0f} L  states={len(policy.q)}",
              flush=True)
    rl.POLICY_FILE.write_text(policy.to_json({
        "trained_at": datetime.now(UTC).isoformat(timespec="seconds"),
        "episodes": args.episodes, "ticks_per_episode": args.ticks, "alpha": ALPHA, "gamma": GAMMA,
        "state": "critical pairs bucket × depot stock bucket", "reward": "-unmet L per tick / 1000",
    }))
    greedy_policy = {s: rl.ACTIONS[policy.act(s)] for s in sorted(policy.q)}
    print(f"\nlearned fill target per state: {greedy_policy}\nwritten {rl.POLICY_FILE} "
          f"({time.perf_counter() - started:.0f}s)")


if __name__ == "__main__":
    asyncio.run(main())
