"""Optional RL fill-target policy: safe by construction (greedy sizes every truck), falls back to greedy."""

import random
from pathlib import Path

import pytest

from app.intel import greedy, rl
from app.intel.evaluate import load, snapshots
from app.intel.forecast import forecast
from app.intel.risk import assess_risk
from app.obs.metrics import FALLBACKS
from app.sim.models import Snapshot
from tests.test_intel_greedy import assert_sim_accepts, starve

FIXTURES = Path(__file__).parent / "fixtures"


def test_unvisited_state_behaves_like_greedy() -> None:
    assert rl.ACTIONS[rl.QPolicy().act("c3-s0")] == greedy.FILL_TARGET


def test_q_learning_moves_towards_the_better_action() -> None:
    pol, rng = rl.QPolicy(), random.Random(1)
    for _ in range(50):  # action 3 (fill 100%) avoids unmet demand in this toy state, action 0 does not
        pol.update("c3-s0", 3, 1.0, "c0-s1", alpha=0.3, gamma=0.9)
        pol.update("c3-s0", 0, -5.0, "c0-s1", alpha=0.3, gamma=0.9)
    assert pol.act("c3-s0") == 3 and 0 <= pol.act("c3-s0", epsilon=1.0, rng=rng) < len(rl.ACTIONS)


def test_policy_round_trips_through_its_file(tmp_path: Path) -> None:
    pol = rl.QPolicy({"c2-s1": [0.0, -1.0, -2.0, 0.5]}, "rl-test")
    f = tmp_path / "p.json"
    f.write_text(pol.to_json({"episodes": 1}))
    back = rl.QPolicy.load(f)
    assert back.q == pol.q and back.version == "rl-test" and back.act("c2-s1") == 3


def test_broken_policy_means_greedy_and_is_counted(snap: Snapshot, tmp_path: Path,
                                                   monkeypatch: pytest.MonkeyPatch) -> None:
    bad = tmp_path / "rl.json"
    bad.write_text("{oops")
    monkeypatch.setattr(rl, "POLICY_FILE", bad)
    monkeypatch.setattr(rl, "_loaded", (False, None))
    before = FALLBACKS.labels("rl")._value.get()
    fcs = forecast(snap)
    assert rl.fill_target(snap, assess_risk(snap, fcs)) == greedy.FILL_TARGET
    assert FALLBACKS.labels("rl")._value.get() == before + 1


@pytest.mark.parametrize("action", range(len(rl.ACTIONS)))
def test_every_action_keeps_every_simulator_rule(action: int) -> None:
    for snap in list(snapshots(load(FIXTURES / "spike.json")))[::4]:
        starve(snap)
        fcs = forecast(snap)
        recs = greedy.plan(snap, assess_risk(snap, fcs), fcs, fill_target=rl.ACTIONS[action])
        assert_sim_accepts(snap, recs)
