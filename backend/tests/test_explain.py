"""SA-05: template path without a key, LLM path with a (fake) client, every failure falls back."""

import asyncio
from types import SimpleNamespace
from typing import Any

import anthropic
import httpx2
import pytest

from app.intel import explain as ex
from app.schemas import Alert, Recommendation


def rec(i: int = 1, qty: float = 5000, hours: float | None = 4.2) -> Recommendation:
    return Recommendation(
        id=i, tick=10, updated_tick=10, station_id="station-mirpur", depot_id="depot-gazipur",
        route_id="route-gazipur-mirpur", fuel="DIESEL", quantity=qty, reason="Diesel stockout in 4.2h",
        signals=[{"name": "Current inventory", "value": 900, "unit": "L"}], constraints=["route max 7000 L"],
        impact={"risk_before": 0.8, "risk_after": 0.1, "hours_before": hours, "hours_after": None},
        confidence=0.9, alternatives=[], explanation="template text", explanation_source="template")


def reply(text: str, stop: str = "end_turn") -> Any:
    return SimpleNamespace(stop_reason=stop, content=[SimpleNamespace(type="text", text=text)])


class FakeAsync:
    def __init__(self, outcome: Any) -> None:
        self.calls: list[dict[str, Any]] = []
        self.outcome = outcome
        self.messages = self

    async def create(self, **kw: Any) -> Any:
        self.calls.append(kw)
        if isinstance(self.outcome, Exception):
            raise self.outcome
        return self.outcome


def make(outcome: Any, per_minute: int = 20) -> tuple[ex.LLMExplainer, FakeAsync, list[str]]:
    fallbacks: list[str] = []
    fake = FakeAsync(outcome)
    return ex.LLMExplainer("", "claude-haiku-4-5", per_minute=per_minute, on_fallback=fallbacks.append,
                           async_client=fake), fake, fallbacks


async def settle(llm: ex.LLMExplainer) -> None:
    await asyncio.gather(*list(llm._tasks))


async def test_no_key_keeps_template_and_counts_once() -> None:
    fallbacks: list[str] = []
    llm = ex.LLMExplainer("", "claude-haiku-4-5", on_fallback=fallbacks.append)
    r = rec()
    for _ in range(3):  # three ticks
        llm.apply([r], None, on_update=lambda _: None)
    assert r.explanation_source == "template" and fallbacks == ["llm"]


async def test_llm_text_replaces_template_and_is_cached() -> None:
    llm, fake, fallbacks = make(reply("Mirpur is about to run dry; the shipment fixes it."))
    r, updates = rec(), []
    llm.apply([r], None, on_update=updates.append)
    assert r.explanation_source == "template"  # never waits on the tick path
    await settle(llm)
    assert r.explanation_source == "llm" and updates == [r] and not fallbacks
    call = fake.calls[0]
    assert call["model"] == "claude-haiku-4-5" and "never invent" in call["system"]
    assert '"ship_liters": 5000' in call["messages"][0]["content"]
    r2 = rec(qty=5100)  # same bucket (next tick, tiny change) → cached, no new call
    llm.apply([r2], None, on_update=updates.append)
    assert r2.explanation_source == "llm" and len(fake.calls) == 1


async def test_changed_facts_get_a_new_text() -> None:
    llm, fake, _ = make(reply("text"))
    llm.apply([rec()], None, on_update=lambda _: None)
    await settle(llm)
    llm.apply([rec(qty=7000, hours=1.0)], None, on_update=lambda _: None)
    await settle(llm)
    assert len(fake.calls) == 2


@pytest.mark.parametrize("error", [
    anthropic.APITimeoutError(request=httpx2.Request("POST", "https://api.anthropic.com/v1/messages")),
    anthropic.APIConnectionError(request=httpx2.Request("POST", "https://api.anthropic.com/v1/messages")),
    RuntimeError("boom"),
])
async def test_failures_keep_template(error: Exception) -> None:
    llm, _, fallbacks = make(error)
    r = rec()
    llm.apply([r], None, on_update=lambda _: None)
    await settle(llm)
    assert r.explanation == "template text" and fallbacks == ["llm"] and not llm._inflight


async def test_refusal_or_empty_answer_keeps_template() -> None:
    for outcome in (reply("", "end_turn"), reply("no", "refusal")):
        llm, _, fallbacks = make(outcome)
        r = rec()
        llm.apply([r], None, on_update=lambda _: None)
        await settle(llm)
        assert r.explanation_source == "template" and fallbacks == ["llm"]


async def test_budget_caps_calls_per_minute() -> None:
    llm, fake, _ = make(reply("text"), per_minute=1)
    llm.apply([rec(1), rec(2), rec(3)], None, on_update=lambda _: None)
    await settle(llm)
    assert len(fake.calls) == 1


def test_incident_summary_template_and_llm() -> None:
    alerts = [Alert(id=1, tick=5, type="stockout_risk", severity="critical", message="Mirpur DIESEL dry in 2h")]
    ex.configure(None)
    text, source = ex.summarize_incident(alerts, None)
    assert source == "template" and "1 active alerts" in text

    class FakeSync:
        def __init__(self) -> None:
            self.messages = self

        def create(self, **kw: Any) -> Any:
            assert "never invent" in kw["system"]
            return reply("One critical diesel shortage at Mirpur.")

    ex.configure(ex.LLMExplainer("", "claude-haiku-4-5", sync_client=FakeSync(), async_client=FakeAsync(None)))
    try:
        assert ex.summarize_incident(alerts, None) == ("One critical diesel shortage at Mirpur.", "llm")
        assert ex.summarize_incident([], None)[1] == "template"  # nothing to summarize → no call
    finally:
        ex.configure(None)
