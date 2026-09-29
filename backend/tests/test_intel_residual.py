"""RS-07: learned residual + model versioning. Silent on the published world, fixes a reshaped day,
falls back to the plain baseline (counted) when the model file or the model breaks."""

import json
from pathlib import Path
from typing import Any

import pytest

from app.intel import forecast as fc_mod
from app.intel import residual
from app.intel.evaluate import evaluate, load
from app.intel.forecast import baseline_forecast, forecast
from app.obs.metrics import FALLBACKS
from app.sim.models import Snapshot
from scripts.train_residual import reshaped

FIXTURES = Path(__file__).parent / "fixtures"


def fallbacks() -> float:
    return FALLBACKS.labels("forecast_model")._value.get()  # type: ignore[no-any-return]


def test_model_file_is_versioned_and_loads() -> None:
    data = json.loads(residual.MODEL_FILE.read_text())
    assert data["version"].startswith("residual-") and {"alpha", "shrink_k", "z"} <= data["params"].keys()
    p = residual.ResidualParams.load()
    assert p.version == data["version"]


def test_forecast_reports_the_model_version(snap: Snapshot) -> None:
    fcs = forecast(snap)
    profile = [f for f in fcs.values() if f.source == "profile"]
    assert profile and all(f.model == f"{fc_mod.VERSION}+{residual.ResidualParams.load().version}" for f in profile)


def test_published_world_is_left_almost_alone() -> None:
    """The baseline is at the noise floor there; the significance gate must keep the residual quiet."""
    fixture = load(FIXTURES / "baseline.json")
    ticks = range(120, 193)  # states with a full day of history
    base = evaluate(fixture, baseline_forecast, ticks=ticks)["all"]["horizon"].mae
    model = evaluate(fixture, forecast, ticks=ticks)["all"]["horizon"].mae
    assert model <= base * 1.01


def test_reshaped_day_is_corrected() -> None:
    fixture = reshaped(load(FIXTURES / "baseline.json"))
    ticks = range(120, 193)
    base = evaluate(fixture, baseline_forecast, ticks=ticks)["all"]["horizon"].mae
    model = evaluate(fixture, forecast, ticks=ticks)["all"]["horizon"].mae
    print(f"\nreshaped day, horizon MAE: baseline {base:.1f} → with residual {model:.1f} L/row")
    assert model < base * 0.85


def test_broken_model_file_means_baseline_and_is_counted(snap: Snapshot, tmp_path: Path,
                                                         monkeypatch: pytest.MonkeyPatch) -> None:
    bad = tmp_path / "residual.json"
    bad.write_text("{not json")
    monkeypatch.setattr(residual, "MODEL_FILE", bad)
    monkeypatch.setattr(residual, "_loaded", (False, None))
    before = fallbacks()
    fcs = forecast(snap)
    assert all(f.model == fc_mod.VERSION for f in fcs.values()) and fallbacks() == before + 1
    forecast(snap)
    assert fallbacks() == before + 1  # loaded once, counted once


def test_model_crash_falls_back_to_baseline(snap: Snapshot, monkeypatch: pytest.MonkeyPatch) -> None:
    def boom(*_: Any) -> Any:
        raise RuntimeError("model exploded")

    monkeypatch.setattr(residual, "apply", boom)
    before = fallbacks()
    fcs = forecast(snap)
    assert fcs and all(f.model == fc_mod.VERSION for f in fcs.values())
    assert fallbacks() == before + 1
