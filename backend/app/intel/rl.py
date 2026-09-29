"""Simple reinforcement learning on top of the greedy planner (optional, brief: "RL must beat a heuristic").

Tabular Q-learning. Each tick the policy looks at a tiny state and picks how full greedy refills stations:
  state  = (critical pairs: 0 | 1-2 | 3-5 | 6+,  depot stock left: <20% | 20-50% | >50% of capacity)
  action = fill target 0.5 | 0.7 | 0.85 | 1.0 (greedy's fixed default is 0.85)
  reward = −(liters of demand left unmet during the next tick) / 1000
Greedy still sizes every truck inside every simulator rule, so the policy can never produce an illegal shipment;
it only learns *how aggressive* to be when stock is scarce (fill urgent stations fully, or spread thinner).
Trained on the simulator by scripts/train_rl.py → versioned backend/models/rl_policy.json.
Missing/broken policy → plain greedy (fill 0.85), counted as fallback_activations_total{component="rl"}.
"""

import json
import random
from pathlib import Path
from typing import Any

from app.intel.risk import Risk
from app.sim.models import Snapshot

POLICY_FILE = Path(__file__).resolve().parents[2] / "models" / "rl_policy.json"
ACTIONS = [0.5, 0.7, 0.85, 1.0]
DEFAULT_ACTION = 2  # 0.85 = greedy's own setting


def state_of(snap: Snapshot, risks: list[Risk]) -> str:
    crit = sum(r.level == "critical" for r in risks)
    c = 0 if crit == 0 else 1 if crit <= 2 else 2 if crit <= 5 else 3
    stock = sum(sum(d.inventory.values()) for d in snap.depots)
    cap = sum(sum(d.capacity.values()) for d in snap.depots) or 1.0
    ratio = stock / cap
    s = 0 if ratio < 0.2 else 1 if ratio < 0.5 else 2
    return f"c{c}-s{s}"


class QPolicy:
    def __init__(self, q: dict[str, list[float]] | None = None, version: str = "rl-1") -> None:
        self.q: dict[str, list[float]] = q or {}
        self.version = version

    def values(self, state: str) -> list[float]:
        return self.q.setdefault(state, [0.0] * len(ACTIONS))

    def act(self, state: str, epsilon: float = 0.0, rng: random.Random | None = None) -> int:
        """ε-greedy while training; greedy (argmax, ties → the 0.85 default) when serving."""
        if epsilon > 0 and (rng or random).random() < epsilon:
            return (rng or random).randrange(len(ACTIONS))
        vals = self.q.get(state)
        if vals is None or all(v == vals[0] for v in vals):
            return DEFAULT_ACTION  # never visited: behave exactly like greedy
        return max(range(len(ACTIONS)), key=lambda a: (vals[a], a == DEFAULT_ACTION))

    def update(self, s: str, a: int, reward: float, s_next: str, alpha: float, gamma: float) -> None:
        target = reward + gamma * max(self.values(s_next))
        self.values(s)[a] += alpha * (target - self.values(s)[a])

    def to_json(self, meta: dict[str, Any]) -> str:
        return json.dumps({"version": self.version, "actions": ACTIONS, "q": self.q, **meta}, indent=1) + "\n"

    @classmethod
    def load(cls, path: Path | None = None) -> "QPolicy":
        data = json.loads((path or POLICY_FILE).read_text(encoding="utf-8"))
        if data.get("actions") != ACTIONS:
            raise ValueError("policy was trained with different actions")
        q = {str(k): [float(x) for x in v] for k, v in data["q"].items()}
        if any(len(v) != len(ACTIONS) for v in q.values()):
            raise ValueError("bad Q table")
        return cls(q, str(data["version"]))


_loaded: tuple[bool, QPolicy | None] = (False, None)


def current_policy() -> QPolicy | None:
    global _loaded
    if not _loaded[0]:
        try:
            _loaded = (True, QPolicy.load())
        except Exception as e:  # noqa: BLE001
            from app.obs.logging import log
            from app.obs.metrics import record_fallback

            log.warning("fallback", component="rl", error=f"policy file: {type(e).__name__}: {e}"[:200])
            record_fallback("rl")
            _loaded = (True, None)
    return _loaded[1]


def fill_target(snap: Snapshot, risks: list[Risk], policy: QPolicy | None = None) -> float:
    policy = policy or current_policy()
    if policy is None:
        return ACTIONS[DEFAULT_ACTION]
    return ACTIONS[policy.act(state_of(snap, risks))]
