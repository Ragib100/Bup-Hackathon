"""Judge-compatibility check: `uv run python -m app.sim.check [SIM_URL]` (or `make check-sim`).
Read-only. Verifies every endpoint we depend on parses and our pipeline runs on that world."""

import asyncio
import sys

from app.config import settings
from app.intel.detect import detect
from app.intel.forecast import forecast
from app.intel.greedy import plan
from app.intel.risk import assess_risk
from app.sim.client import SimClient


async def main(url: str) -> int:
    client = SimClient(url, timeout_s=5)
    ok = True

    def report(name: str, passed: bool, detail: str = "") -> None:
        nonlocal ok
        ok &= passed
        print(f"  {'PASS' if passed else 'FAIL'}  {name}  {detail}")

    print(f"Checking simulator at {url}")
    try:
        h = await client.health()
        report("GET /v1/health", h.get("status") == "ok", str(h.get("simulation")))
        snap = await client.snapshot()
        i = snap.instance
        report("snapshot parses", True, f"scenario={i.scenario_id} seed={i.seed} tick={i.tick} status={i.status}")
        report("world discovered", bool(snap.stations and snap.depots and snap.routes),
               f"{len(snap.depots)} depots, {len(snap.stations)} stations, {len(snap.routes)} routes, "
               f"fuels={sorted({f for s in snap.stations for f in s.capacity})}")
        report("time parses", True, str(i.time_at(i.tick)))
        fcs = forecast(snap, settings.forecast_horizon_ticks)
        risks = assess_risk(snap, fcs)
        alerts = detect(snap, risks, fcs, {})
        recs = plan(snap, risks, fcs)
        sources = sorted({f.source for f in fcs.values()})
        report("pipeline runs", True, f"forecast sources={sources}, alerts={len(alerts)}, recommendations={len(recs)}")
        report("events visible", True, f"{len(snap.events)} events ({[e.type for e in snap.events][:5]})")
        report("not stale", not snap.stale)
    except Exception as e:  # noqa: BLE001
        report("unexpected error", False, f"{type(e).__name__}: {e}")
    finally:
        await client.close()
    print("RESULT:", "COMPATIBLE" if ok else "PROBLEMS FOUND")
    return 0 if ok else 1


if __name__ == "__main__":
    sys.exit(asyncio.run(main(sys.argv[1] if len(sys.argv) > 1 else settings.sim_base_url)))
