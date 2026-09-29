"""RS-02 forecast checks against the recorded simulator fixtures (docs/results/forecast.md).
Run `uv run pytest tests/test_intel_forecast.py -s` to see the MAE table."""

from pathlib import Path
from typing import Any

import pytest

from app.intel import evaluate as ev
from app.intel.forecast import forecast
from app.sim.models import SimEvent, Snapshot

FIXTURES = Path(__file__).parent / "fixtures"
SPIKE_START, SPIKE_END = 100, 124  # spike.json: demand_spike ×1.8 on region-dhaka, rows 100..124


@pytest.fixture(scope="module")
def baseline() -> dict[str, Any]:
    return ev.load(FIXTURES / "baseline.json")


@pytest.fixture(scope="module")
def spike() -> dict[str, Any]:
    return ev.load(FIXTURES / "spike.json")


def state_at(fixture: dict[str, Any], tick: int) -> Snapshot:
    return next(s for s in ev.snapshots(fixture) if s.tick == tick)


def test_mae_per_profile_is_at_the_noise_floor(baseline: dict[str, Any]) -> None:
    scores = ev.evaluate(baseline)
    print("\nRS-02 forecast on baseline.json (MAE L/row, % of demand, share inside ±1.28σ band)")
    for profile, s in sorted(scores.items()):
        one, hor = s["1-step"], s["horizon"]
        print(
            f"  {profile:11} 1-step {one.mae:5.2f} ({one.mape:4.1f}%)  "
            f"horizon {hor.mae:5.2f} ({hor.mape:4.1f}%)  band {hor.coverage:.2f}  n={hor.n}"
        )
        # uniform noise ±n (n ≤ 0.12) gives a mean absolute error of n/2 ≤ 6% at best
        assert hor.mape < 7.0, profile
        assert 0.65 < hor.coverage < 0.85, profile  # uniform noise: 74% expected inside ±1.28σ


@pytest.mark.parametrize("name", ["baseline", "spike"])
def test_beats_reference_models(name: str, request: pytest.FixtureRequest) -> None:
    fixture = request.getfixturevalue(name)
    ours = ev.evaluate(fixture)["all"]["horizon"].mae
    naive = ev.evaluate(fixture, ev.naive_formula)["all"]["horizon"].mae
    persist = ev.evaluate(fixture, ev.persistence)["all"]["horizon"].mae
    print(f"\n{name}: horizon MAE ours {ours:.2f} · naive formula {naive:.2f} · persistence {persist:.2f}")
    assert ours < naive and ours < persist / 3


def test_first_value_is_the_next_demand_row(baseline: dict[str, Any]) -> None:
    """At tick T the sim has produced rows < T, so mean[0] must be row T. Tick 24 = 06:00, where the
    industrial profile jumps 0.45 → 1.55: an off-by-one would be off by 3×."""
    snap = state_at(baseline, 24)
    st = next(s for s in snap.stations if s.demand_profile == "industrial")
    actual = next(
        r["demand_liters"]
        for r in baseline["demand_history"]
        if r["station_id"] == st.id and r["fuel_type"] == "DIESEL" and r["tick"] == 24
    )
    pred = forecast(snap, horizon=4)[(st.id, "DIESEL")].mean[0]
    assert abs(pred - actual) / actual < 0.1


def test_scheduled_spike_is_forecast_before_it_starts(spike: dict[str, Any]) -> None:
    snap = state_at(spike, 96)  # 4 ticks before the spike; station multipliers still say 1.0
    assert all(s.demand_multiplier == 1.0 for s in snap.stations)
    fcs = forecast(snap, horizon=12)
    for st in snap.stations:
        fc = fcs[(st.id, "DIESEL")]
        # rows 96..99 normal, rows 100..107 spiked (×1.8) for dhaka only; compare same-hour rows 99 and 100
        ratio = fc.mean[4] / fc.mean[3] if fc.mean[3] else 0
        expected = 1.8 if st.region_id == "region-dhaka" else 1.0
        base_ratio = (ev._profile_rate(snap, st, "DIESEL", 100) or 0) / (ev._profile_rate(snap, st, "DIESEL", 99) or 1)
        assert ratio == pytest.approx(expected * base_ratio, rel=0.02), st.id


def test_active_spike_is_not_counted_twice(spike: dict[str, Any]) -> None:
    """Mid-spike, station.demand_multiplier already holds the ×1.8; the event must not add another."""
    snap = state_at(spike, 112)
    st = next(s for s in snap.stations if s.region_id == "region-dhaka")
    assert st.demand_multiplier == pytest.approx(1.8)
    fc = forecast(snap, horizon=20)[(st.id, "DIESEL")]
    mid = fc.mean[0] / (ev._profile_rate(snap, st, "DIESEL", 112) or 1)
    after = fc.mean[SPIKE_END + 1 - 112] / (ev._profile_rate(snap, st, "DIESEL", SPIKE_END + 1) or 1)
    assert mid == pytest.approx(1.8, rel=0.1) and after == pytest.approx(1.0, rel=0.1)


def test_spike_window_error_matches_normal_error(spike: dict[str, Any]) -> None:
    around = ev.evaluate(spike, ticks=range(80, 125))["all"]["horizon"]
    naive = ev.evaluate(spike, ev.naive_formula, ticks=range(80, 125))["all"]["horizon"]
    print(f"\nspike window states 80..124: ours {around.mape:.1f}% · naive formula {naive.mape:.1f}%")
    assert around.mape < 7.0 and around.mape < naive.mape / 2


def test_calibration_stays_quiet_on_the_known_world(baseline: dict[str, Any]) -> None:
    calibs = [fc.calibration for snap in ev.snapshots(baseline) for fc in forecast(snap).values()]
    assert sum(c == 1.0 for c in calibs) / len(calibs) > 0.9


def test_calibration_corrects_a_busier_world(baseline: dict[str, Any]) -> None:
    """Judges' sim with 30% more demand than the published profiles: the forecast must follow the data."""
    snap = state_at(baseline, 96)
    for row in snap.demand_history:
        row.demand_liters *= 1.3
    fc = forecast(snap)[("station-mirpur", "PETROL")]
    assert fc.source == "profile" and fc.calibration == pytest.approx(1.3, rel=0.05)


def test_unknown_profile_learns_the_daily_shape(baseline: dict[str, Any]) -> None:
    def unknown(snap: Snapshot, horizon: int) -> dict[tuple[str, str], Any]:
        for st in snap.stations:
            st.demand_profile = "brand_new"
        return forecast(snap, horizon)

    s = ev.evaluate(baseline, unknown, ticks=range(100, 193))["all"]["horizon"]
    print(f"\nunknown profile (history only), states 100..192: {s.mape:.1f}%")
    assert s.mape < 12.0


def test_bad_event_parameters_are_ignored(spike: dict[str, Any]) -> None:
    snap = state_at(spike, 96)
    snap.events += [
        SimEvent(id=90, type="demand_spike", start_tick=90, end_tick=None, status="ACTIVE", parameters={}),
        SimEvent(
            id=91,
            type="demand_spike",
            start_tick=90,
            end_tick=130,
            status="ACTIVE",
            parameters={"multiplier": "abc", "station_ids": "station-mirpur"},
        ),
        SimEvent(id=92, type="something_new", start_tick=90, end_tick=130, status="ACTIVE", parameters={"x": 1}),
    ]
    fcs = forecast(snap, horizon=8)
    assert all(len(f.mean) == 8 and all(m >= 0 for m in f.mean) for f in fcs.values())
