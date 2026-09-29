# Reinforcement learning (optional)

**What:** tabular Q-learning (`backend/app/intel/rl.py`). Each tick it picks greedy's *fill target* (50 / 70 / 85 / 100 %)
from a tiny state: number of critical station-fuel pairs (0, 1-2, 3-5, 6+) × depot stock left (<20 %, 20-50 %, >50 %).
Greedy still sizes every truck inside every simulator rule, so the policy can never produce an illegal shipment.
Reward = −liters of demand left unmet in the next tick. Policy file: `backend/models/rl_policy.json` (version `rl-1`).

**Training:** `cd backend && uv run python -m scripts.train_rl --episodes 12 --ticks 192` (11 min): 12 two-day episodes on the
simulator, each a *randomized* crisis (demand ×1.6-2.8, a random constrained depot, supply cut to 30-70 %), ε 0.5 → 0.05.
Learned rule: when many stations are critical, fill each one less (50-70 %) to reach more stations; 85 % otherwise.

**Result** (same 2-day runs as `optimizer.md`, simulator's own metrics):

| scenario | greedy (default) | RL | LP |
|---|---|---|---|
| crisis | 100.00 % | 100.00 % | 100.00 % |
| stress | **93.99 %** (24,360 L unmet) | 93.52 % (26,285 L unmet, 0 re-check refusals) | 93.05 % (28,196 L) |

**Decision:** RL beats the LP but not the greedy heuristic, so greedy stays the default (the brief: RL must beat a heuristic
baseline to be worth it). RL is kept as an option, `PLANNER=rl`, with greedy as its fallback (missing/broken policy →
greedy, counted as `fallback_activations_total{component="rl"}`). More episodes / a richer state are the obvious next step.
