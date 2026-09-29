import asyncio
from collections.abc import AsyncIterator, Mapping
from contextlib import asynccontextmanager
from typing import Any

from fastapi import FastAPI, Request
from fastapi.exceptions import RequestValidationError
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import JSONResponse
from starlette.exceptions import HTTPException as StarletteHTTPException

from app.api.routes import router
from app.api.routes_auth import router as auth_router
from app.api.users import Users
from app.chaos.routes import router as chaos_router
from app.config import settings
from app.decisions.service import DecisionService
from app.intel.explain import LLMExplainer, configure
from app.intel.llm_gemini import GeminiAsync, GeminiSync
from app.obs.logging import log, setup_logging
from app.obs.metrics import setup_metrics
from app.obs.requests import RequestStats
from app.pipeline import Engine
from app.sim.client import SimClient
from app.sim.stream import StreamListener
from app.state.repo import Repo
from app.state.store import Store


def make_explainer(store: Store) -> LLMExplainer:
    """Claude or Gemini (free tier), chosen by LLM_PROVIDER + which key is set; no key → templates."""
    llm = settings.llm
    if llm is not None and llm[0] == "gemini":
        _, key, model = llm
        return LLMExplainer("", model, per_minute=settings.gemini_max_per_minute, on_fallback=store.record_fallback,
                            async_client=GeminiAsync(key, settings.gemini_timeout_s),
                            sync_client=GeminiSync(key, settings.gemini_timeout_s))
    key, model = (llm[1], llm[2]) if llm else ("", settings.llm_model)
    return LLMExplainer(key, model, settings.llm_timeout_s, settings.llm_max_per_minute,
                        on_fallback=store.record_fallback)


@asynccontextmanager
async def lifespan(app: FastAPI) -> AsyncIterator[None]:
    setup_logging(settings.log_level)
    store = Store()
    client = SimClient(settings.sim_base_url, settings.sim_timeout_s)
    repo: Repo | None = None
    if settings.db_enabled:
        repo = Repo(settings.database_url, settings.db_timeout_s, settings.snapshot_keep)
        await repo.restore(store)  # DB down → logs a warning, backend continues in-memory
    configure(make_explainer(store))
    users = Users(repo)
    await users.load()
    await users.seed_admin()
    app.state.users = users
    decisions = DecisionService(store, client, repo)
    engine = Engine(store, client, decisions, repo)
    listener = StreamListener(settings.sim_base_url, engine.wake)
    engine.stream_connected = lambda: listener.connected
    app.state.store, app.state.client, app.state.engine, app.state.repo = store, client, engine, repo
    app.state.decisions, app.state.listener = decisions, listener
    tasks = [asyncio.create_task(engine.run_forever()), asyncio.create_task(listener.run_forever())]
    log.info("startup", sim_base_url=settings.sim_base_url, mode=settings.decision_mode,
             database="enabled" if repo else "disabled (no POSTGRES_PASSWORD)",
             llm="/".join(settings.llm[::2]) if settings.llm else "disabled (no API key): templates")
    engine.wake()
    yield
    for t in tasks:
        t.cancel()
    await asyncio.gather(*tasks, return_exceptions=True)
    await client.close()
    if repo is not None:
        await repo.close()


def _error(status: int, code: str, message: str, headers: Mapping[str, str] | None = None) -> JSONResponse:
    return JSONResponse({"error": {"code": code, "message": message}}, status_code=status, headers=headers)


def add_error_handlers(app: FastAPI) -> None:
    """Every error uses the CONTRACTS §1 shape; FastAPI's default {"detail": …} never reaches the UI."""

    @app.exception_handler(RequestValidationError)
    async def validation(_: Request, exc: RequestValidationError) -> JSONResponse:
        first = exc.errors()[0] if exc.errors() else {}
        where = ".".join(str(p) for p in first.get("loc", ()) if p != "body")
        return _error(422, "VALIDATION_ERROR", f"{where}: {first.get('msg', 'invalid input')}".strip(": "))

    @app.exception_handler(StarletteHTTPException)
    async def http(_: Request, exc: StarletteHTTPException) -> JSONResponse:
        if isinstance(exc.detail, dict) and "code" in exc.detail:  # raise HTTPException(401, {"code": …})
            return _error(exc.status_code, str(exc.detail["code"]), str(exc.detail.get("message", "")), exc.headers)
        return _error(exc.status_code, f"HTTP_{exc.status_code}", str(exc.detail), exc.headers)

    @app.exception_handler(Exception)
    async def crash(_: Request, exc: Exception) -> JSONResponse:
        log.exception("unhandled_error", error=type(exc).__name__)
        return _error(500, "INTERNAL_ERROR", "Unexpected server error")  # no stack traces to clients


def create_app() -> FastAPI:
    app = FastAPI(title="FuelOps API", version="0.1.0", lifespan=lifespan)
    stats = RequestStats()
    app.state.stats = stats
    app.middleware("http")(stats.middleware)
    app.add_middleware(CORSMiddleware, allow_origins=[settings.cors_origin], allow_credentials=True,
                       allow_methods=["GET", "POST", "PUT"], allow_headers=["Content-Type"])
    add_error_handlers(app)

    @app.middleware("http")
    async def security_headers(request: Request, call_next: Any) -> Any:
        response = await call_next(request)
        response.headers.setdefault("X-Content-Type-Options", "nosniff")
        response.headers.setdefault("X-Frame-Options", "DENY")
        response.headers.setdefault("Referrer-Policy", "same-origin")
        if request.url.path.startswith("/api/auth"):
            response.headers["Cache-Control"] = "no-store"
        return response

    app.include_router(router)
    app.include_router(auth_router)
    app.include_router(chaos_router)
    setup_metrics(app)
    return app


app = create_app()
