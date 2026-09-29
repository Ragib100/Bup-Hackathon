import asyncio
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager

from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware

from app.api.routes import router
from app.api.routes_auth import router as auth_router
from app.chaos.routes import router as chaos_router
from app.config import settings
from app.decisions.service import DecisionService
from app.obs.logging import log, setup_logging
from app.obs.metrics import setup_metrics
from app.obs.requests import RequestStats
from app.pipeline import Engine
from app.sim.client import SimClient
from app.sim.stream import StreamListener
from app.state.store import Store


@asynccontextmanager
async def lifespan(app: FastAPI) -> AsyncIterator[None]:
    setup_logging(settings.log_level)
    store = Store()
    client = SimClient(settings.sim_base_url, settings.sim_timeout_s)
    decisions = DecisionService(store, client)
    engine = Engine(store, client, decisions)
    listener = StreamListener(settings.sim_base_url, engine.wake)
    app.state.store, app.state.client, app.state.engine = store, client, engine
    app.state.decisions, app.state.listener = decisions, listener
    tasks = [asyncio.create_task(engine.run_forever()), asyncio.create_task(listener.run_forever())]
    log.info("startup", sim_base_url=settings.sim_base_url, mode=settings.decision_mode)
    engine.wake()
    yield
    for t in tasks:
        t.cancel()
    await asyncio.gather(*tasks, return_exceptions=True)
    await client.close()


def create_app() -> FastAPI:
    app = FastAPI(title="FuelOps API", version="0.1.0", lifespan=lifespan)
    stats = RequestStats()
    app.state.stats = stats
    app.middleware("http")(stats.middleware)
    app.add_middleware(CORSMiddleware, allow_origins=[settings.cors_origin], allow_credentials=True,
                       allow_methods=["GET", "POST", "PUT"], allow_headers=["Content-Type"])
    app.include_router(router)
    app.include_router(auth_router)
    app.include_router(chaos_router)
    setup_metrics(app)
    return app


app = create_app()
