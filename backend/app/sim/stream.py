"""SSE listener. SSE is only a hint: every tick event just wakes the pipeline, which re-GETs REST.
Reconnects with backoff; while disconnected the pipeline keeps polling on its own timer."""

import asyncio
from collections.abc import Callable

import httpx

from app.obs.logging import log


class StreamListener:
    def __init__(self, base_url: str, on_tick: Callable[[], None]) -> None:
        self.url = base_url.rstrip("/") + "/v1/stream"
        self.on_tick = on_tick
        self.connected = False

    async def run_forever(self) -> None:
        backoff = 1.0
        while True:
            try:
                # read timeout > 15s keepalive, so silence alone never drops us
                timeout = httpx.Timeout(5.0, read=45.0)
                async with httpx.AsyncClient(timeout=timeout) as http, http.stream("GET", self.url) as r:
                    if r.status_code != 200:
                        raise httpx.HTTPStatusError("stream refused", request=r.request, response=r)
                    self.connected, backoff = True, 1.0
                    log.info("sim_stream_connected")
                    event = ""
                    async for line in r.aiter_lines():
                        if line.startswith("event:"):
                            event = line[6:].strip()
                        elif line.startswith("data:") and event in ("simulation.tick", "simulator.notice"):
                            self.on_tick()
                        elif not line:
                            event = ""
            except asyncio.CancelledError:
                raise
            except Exception as e:  # noqa: BLE001 - any failure means reconnect
                log.warning("sim_stream_down", error=f"{type(e).__name__}: {e}", retry_in=backoff)
            self.connected = False
            self.on_tick()  # force a REST refresh after any disconnect (no Last-Event-ID replay)
            await asyncio.sleep(backoff)
            backoff = min(backoff * 2, 30.0)
