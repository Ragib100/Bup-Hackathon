"""Google Gemini as an alternative LLM for explanations (free tier via Google AI Studio). Saif.

Tiny adapter with the same shape the explainer already uses (`client.messages.create(...)` → an object with
`.content[].text` and `.stop_reason`), so LLMExplainer's caching, budget, background calls and template
fallback work unchanged. Plain REST over httpx (already a dependency): no extra SDK.
The key goes in the `x-goog-api-key` header, never in the URL (URLs end up in logs).
"""

from dataclasses import dataclass, field
from typing import Any

import httpx

URL = "https://generativelanguage.googleapis.com/v1beta/models/{model}:generateContent"
MIN_OUTPUT_TOKENS = 1024  # "thinking" Gemini models spend output tokens before answering; 300 can end up empty


class LLMCallError(Exception):
    """Provider-neutral failure; `result` becomes the llm_requests_total{result} label."""

    def __init__(self, result: str, message: str) -> None:
        super().__init__(message)
        self.result = result


@dataclass
class Block:
    text: str
    type: str = "text"


@dataclass
class Message:
    content: list[Block] = field(default_factory=list)
    stop_reason: str | None = None


def payload(system: str, messages: list[dict[str, str]], max_tokens: int) -> dict[str, Any]:
    return {
        "systemInstruction": {"parts": [{"text": system}]},
        "contents": [{"role": "user", "parts": [{"text": m["content"]}]} for m in messages],
        "generationConfig": {"maxOutputTokens": max(max_tokens, MIN_OUTPUT_TOKENS), "temperature": 0.2},
    }


def parse(r: httpx.Response) -> Message:
    if r.status_code == 429:
        raise LLMCallError("rate_limited", "Gemini quota exceeded (free tier: requests per minute/day)")
    if r.status_code >= 400:
        try:
            msg = r.json().get("error", {}).get("message", "")
        except ValueError:
            msg = r.text
        raise LLMCallError(f"http_{r.status_code}", str(msg)[:200])
    try:
        data = r.json()
    except ValueError as e:
        raise LLMCallError("error", "non-JSON answer from Gemini") from e
    if data.get("promptFeedback", {}).get("blockReason"):
        return Message(stop_reason="refusal")
    cands = data.get("candidates") or []
    if not cands:
        return Message()
    finish = cands[0].get("finishReason")
    parts = cands[0].get("content", {}).get("parts", [])
    text = "".join(p.get("text", "") for p in parts if not p.get("thought"))
    return Message([Block(text)], "refusal" if finish in ("SAFETY", "PROHIBITED_CONTENT", "BLOCKLIST") else finish)


class _AsyncMessages:
    def __init__(self, http: httpx.AsyncClient) -> None:
        self._http = http

    async def create(self, *, model: str, max_tokens: int, system: str, messages: list[dict[str, str]]) -> Message:
        try:
            r = await self._http.post(URL.format(model=model), json=payload(system, messages, max_tokens))
        except httpx.TimeoutException as e:
            raise LLMCallError("timeout", str(e)) from e
        except httpx.TransportError as e:
            raise LLMCallError("connection", f"{type(e).__name__}: {e}") from e
        return parse(r)


class _SyncMessages:
    def __init__(self, http: httpx.Client) -> None:
        self._http = http

    def create(self, *, model: str, max_tokens: int, system: str, messages: list[dict[str, str]]) -> Message:
        try:
            r = self._http.post(URL.format(model=model), json=payload(system, messages, max_tokens))
        except httpx.TimeoutException as e:
            raise LLMCallError("timeout", str(e)) from e
        except httpx.TransportError as e:
            raise LLMCallError("connection", f"{type(e).__name__}: {e}") from e
        return parse(r)


class GeminiAsync:
    def __init__(self, api_key: str, timeout_s: float, transport: httpx.AsyncBaseTransport | None = None) -> None:
        self.messages = _AsyncMessages(httpx.AsyncClient(
            timeout=timeout_s, headers={"x-goog-api-key": api_key}, transport=transport))


class GeminiSync:
    def __init__(self, api_key: str, timeout_s: float, transport: httpx.BaseTransport | None = None) -> None:
        self.messages = _SyncMessages(httpx.Client(
            timeout=timeout_s, headers={"x-goog-api-key": api_key}, transport=transport))
