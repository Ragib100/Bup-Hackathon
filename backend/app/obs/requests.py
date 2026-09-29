"""Rolling request latency / error stats for /api/health (Prometheus metrics come in SA-04)."""

import time
from collections import deque
from collections.abc import Awaitable, Callable

from starlette.requests import Request
from starlette.responses import Response


class RequestStats:
    def __init__(self, window: int = 1000) -> None:
        self.samples: deque[tuple[float, bool]] = deque(maxlen=window)  # (ms, is_error)

    def p95_ms(self) -> float:
        if not self.samples:
            return 0.0
        ms = sorted(s[0] for s in self.samples)
        return ms[min(int(len(ms) * 0.95), len(ms) - 1)]

    def error_rate(self) -> float:
        return sum(e for _, e in self.samples) / len(self.samples) if self.samples else 0.0

    async def middleware(self, request: Request, call_next: Callable[[Request], Awaitable[Response]]) -> Response:
        if request.url.path == "/api/stream":
            return await call_next(request)
        start = time.perf_counter()
        response = await call_next(request)
        self.samples.append(((time.perf_counter() - start) * 1000, response.status_code >= 500))
        return response
