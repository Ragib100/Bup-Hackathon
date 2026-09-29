"""SA-05: template path without a key, LLM path with a (fake) client, every failure falls back."""

import asyncio
import json
from types import SimpleNamespace
from typing import Any

import anthropic
import httpx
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


# --- Gemini (free-tier alternative) ------------------------------------------------------------
def gemini(handler: Any) -> tuple[ex.LLMExplainer, list[str]]:
    from app.intel.llm_gemini import GeminiAsync, GeminiSync

    fallbacks: list[str] = []
    llm = ex.LLMExplainer("", "gemini-3.8-flash", on_fallback=fallbacks.append,
                          async_client=GeminiAsync("test-key", 5, transport=httpx.MockTransport(handler)),
                          sync_client=GeminiSync("test-key", 5, transport=httpx.MockTransport(handler)))
    return llm, fallbacks


def gemini_answer(text: str, finish: str = "STOP") -> httpx.Response:
    return httpx.Response(200, json={"candidates": [{"content": {"parts": [{"text": text}]}, "finishReason": finish}]})


async def test_gemini_text_replaces_template_and_key_stays_out_of_the_url() -> None:
    seen: list[httpx.Request] = []

    def handler(req: httpx.Request) -> httpx.Response:
        seen.append(req)
        return gemini_answer("Mirpur runs dry in 4 hours; this shipment prevents it.")

    llm, fallbacks = gemini(handler)
    r = rec()
    llm.apply([r], None, on_update=lambda _: None)
    await settle(llm)
    assert r.explanation_source == "llm" and "Mirpur" in r.explanation and not fallbacks
    req = seen[0]
    assert req.url.path == "/v1beta/models/gemini-3.8-flash:generateContent"
    assert req.headers["x-goog-api-key"] == "test-key" and "test-key" not in str(req.url)
    body = json.loads(req.content)
    assert "never invent" in body["systemInstruction"]["parts"][0]["text"]
    assert body["generationConfig"]["maxOutputTokens"] >= 1024


@pytest.mark.parametrize(("response", "result"), [
    (httpx.Response(429, json={"error": {"message": "quota"}}), "rate_limited"),
    (httpx.Response(400, json={"error": {"message": "API key not valid"}}), "http_400"),
    (gemini_answer("", "SAFETY"), "refusal"),
    (httpx.Response(200, json={"promptFeedback": {"blockReason": "OTHER"}}), "refusal"),
])
async def test_gemini_failures_keep_the_template(response: httpx.Response, result: str) -> None:
    llm, fallbacks = gemini(lambda req: response)
    r = rec()
    llm.apply([r], None, on_update=lambda _: None)
    await settle(llm)
    assert r.explanation_source == "template" and fallbacks == ["llm"]


def test_gemini_timeout_falls_back_in_incident_summary() -> None:
    def handler(req: httpx.Request) -> httpx.Response:
        raise httpx.ReadTimeout("slow", request=req)

    llm, fallbacks = gemini(handler)
    alert = Alert(id=1, tick=5, type="stockout_risk", severity="critical", message="Mirpur DIESEL in 2h")
    assert llm.summarize_sync([alert], None) == "" and fallbacks == ["llm"]


def test_provider_choice(monkeypatch: pytest.MonkeyPatch) -> None:
    from app.config import Settings

    base = {"POSTGRES_PASSWORD": "", "ANTHROPIC_API_KEY": "", "GEMINI_API_KEY": "", "LLM_PROVIDER": "auto",
            "GEMINI_MODEL": "gemini-3.8-flash"}  # independent of the developer's own .env
    for k, v in base.items():
        monkeypatch.setenv(k, v)
    assert Settings().llm is None
    monkeypatch.setenv("GEMINI_API_KEY", "g")
    assert Settings().llm == ("gemini", "g", "gemini-3.8-flash")
    monkeypatch.setenv("ANTHROPIC_API_KEY", "a")
    assert Settings().llm is not None and Settings().llm[0] == "anthropic"  # type: ignore[index]
    monkeypatch.setenv("LLM_PROVIDER", "gemini")
    assert Settings().llm == ("gemini", "g", "gemini-3.8-flash")


async def test_quota_error_pauses_calls() -> None:
    """After a 429 the explainer stops calling for a minute instead of burning the free quota every tick."""
    calls: list[int] = []

    def handler(req: httpx.Request) -> httpx.Response:
        calls.append(1)
        return httpx.Response(429, json={"error": {"message": "quota"}})

    llm, fallbacks = gemini(handler)
    llm.apply([rec(1)], None, on_update=lambda _: None)
    await settle(llm)
    llm.apply([rec(2), rec(3)], None, on_update=lambda _: None)  # next tick, new facts
    await settle(llm)
    assert len(calls) == 1 and fallbacks == ["llm"]


def test_template_for_an_empty_station_does_not_say_100_to_100(snap: Any) -> None:
    from app.intel.greedy import RecommendationIn

    st, route = snap.stations[0], next(r for r in snap.routes if r.destination_station_id == snap.stations[0].id)
    r = RecommendationIn(st.id, route.source_depot_id, route.id, "DIESEL", 7000, "x", [], [],
                         {"risk_before": 1.0, "risk_after": 1.0, "hours_before": 0.0, "hours_after": None}, 0.9,
                         binding="route max shipment", transit_ticks=2)
    text, _ = ex.explain(r, snap)
    assert "100% to 100%" not in text and "out of diesel now" in text and "ends the shortage" in text
