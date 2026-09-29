"""Prometheus metrics (names from docs/ARCHITECTURE.md). Other modules call the small record_* helpers;
observe_tick() refreshes the gauges once per pipeline run. Exposed at /metrics (internal network only:
the frontend proxies /api/* only, and the backend port is not published)."""

import re
from typing import TYPE_CHECKING, Any

from fastapi import FastAPI
from prometheus_client import Counter, Gauge, Histogram
from prometheus_fastapi_instrumentator import Instrumentator

if TYPE_CHECKING:
    from app.intel.forecast import Forecast
    from app.sim.models import Snapshot

# --- simulator link -----------------------------------------------------------------------
SIM_REQUESTS = Counter("sim_requests_total", "Simulator HTTP calls", ["endpoint", "code"])
SIM_LATENCY = Histogram("sim_latency_seconds", "Simulator call latency", ["endpoint"],
                        buckets=(0.005, 0.01, 0.025, 0.05, 0.1, 0.25, 0.5, 1, 2, 5))
SIM_BREAKER = Gauge("sim_breaker_state", "Circuit breaker: 0 closed, 1 half_open, 2 open")
SIM_STALE = Gauge("sim_stale", "1 if the simulator reports stale data")
SIM_STREAM = Gauge("sim_stream_connected", "1 if the SSE stream is connected (else polling)")
SIM_TICK = Gauge("sim_tick", "Current simulator tick")
DEGRADED = Gauge("degraded_mode", "1 while serving last-known-good state")
DB_UP = Gauge("database_up", "1 if the last database write succeeded")

# --- intelligence -------------------------------------------------------------------------
FORECAST_MAE = Gauge("forecast_mae", "Mean absolute error of last tick's 1-step forecast (L/tick)")
FORECAST_MODEL = Gauge("forecast_model_info", "Forecast model in use (value 1)", ["version"])
FORECAST_MAPE = Gauge("forecast_mape", "Mean absolute % error of last tick's 1-step forecast")
REC_CONFIDENCE = Histogram("recommendation_confidence", "Confidence of new/refreshed recommendations",
                           buckets=(0.2, 0.3, 0.4, 0.5, 0.6, 0.7, 0.8, 0.9, 1.0))
RECS_PENDING = Gauge("recommendations_pending", "Recommendations waiting for a decision")
ALERTS = Counter("alerts_total", "Alerts opened", ["type", "severity"])
ALERTS_ACTIVE = Gauge("alerts_active", "Currently active alerts", ["severity"])
DECISIONS = Counter("decisions_total", "Operator/auto decisions", ["mode", "action", "result"])
FALLBACKS = Counter("fallback_activations_total", "Times a fallback path was used", ["component"])
PIPELINE_SECONDS = Histogram("pipeline_duration_seconds", "One pipeline run (snapshot → publish)",
                             buckets=(0.01, 0.025, 0.05, 0.1, 0.25, 0.5, 1, 2, 5))
LLM_REQUESTS = Counter("llm_requests_total", "Claude API calls", ["kind", "result"])
LLM_LATENCY = Histogram("llm_latency_seconds", "Claude API latency", ["kind"], buckets=(0.25, 0.5, 1, 2, 3, 5, 8))

# --- business (ground truth from the simulator) --------------------------------------------
SERVICE_LEVEL = Gauge("service_level", "served / (served + unmet), since sim start")
UNMET = Gauge("unmet_demand_liters", "Unmet demand since sim start (L)")
SERVED = Gauge("served_demand_liters", "Served demand since sim start (L)")
ALLOC_FAILURES = Gauge("allocation_failures", "FAILED allocations (route disrupted at departure)")
IN_TRANSIT = Gauge("allocations_in_transit_liters", "Liters pending or in transit")

BREAKER_VALUE = {"closed": 0, "half_open": 1, "open": 2}
_ID_PATHS = [(re.compile(r"^/v1/(depots|stations)/[^/]+$"), r"/v1/\1/{id}"),
             (re.compile(r"^/v1/allocations/\d+/cancel$"), "/v1/allocations/{id}/cancel")]
_predictions: dict[tuple[str, str, int], float] = {}  # (station, fuel, tick) → predicted L for that tick
last_mae: float | None = None  # latest 1-step MAE (L/tick), also shown on the station page


def setup_metrics(app: FastAPI) -> None:
    """HTTP metrics (http_requests_total, http_request_duration[_highr]_seconds) + /metrics."""
    Instrumentator(excluded_handlers=["/metrics", "/api/stream"]).instrument(app).expose(
        app, endpoint="/metrics", include_in_schema=False)


def endpoint_label(path: str) -> str:
    for pattern, repl in _ID_PATHS:
        path = pattern.sub(repl, path)
    return path


def record_sim_request(path: str, code: str, seconds: float) -> None:
    ep = endpoint_label(path)
    SIM_REQUESTS.labels(ep, code).inc()
    SIM_LATENCY.labels(ep).observe(seconds)


def record_fallback(component: str) -> None:
    FALLBACKS.labels(component).inc()


def record_alert(type_: str, severity: str) -> None:
    ALERTS.labels(type_, severity).inc()


def record_decision(mode: str, action: str, result: str) -> None:
    DECISIONS.labels(mode, action, result).inc()


def record_llm(kind: str, result: str, seconds: float | None = None) -> None:
    LLM_REQUESTS.labels(kind, result).inc()
    if seconds is not None:
        LLM_LATENCY.labels(kind).observe(seconds)


def observe_forecast(snap: "Snapshot", fcs: "dict[tuple[str, str], Forecast]") -> None:
    """Score last run's 1-step predictions against the demand the sim actually recorded, then store
    this run's predictions for the next tick."""
    errors, pct = [], []
    for row in snap.demand_history:
        pred = _predictions.pop((row.station_id, row.fuel_type, row.tick), None)
        if pred is not None:
            errors.append(abs(row.demand_liters - pred))
            if row.demand_liters > 0:
                pct.append(abs(row.demand_liters - pred) / row.demand_liters)
    global last_mae
    if errors:
        last_mae = round(sum(errors) / len(errors), 1)
        FORECAST_MAE.set(last_mae)
    if pct:
        FORECAST_MAPE.set(100 * sum(pct) / len(pct))
    if len(_predictions) > 5000:  # ticks we never saw (e.g. after a reset)
        _predictions.clear()
    versions = {fc.model for fc in fcs.values()}
    for v in versions:
        FORECAST_MODEL.labels(v).set(1)
    for (sid, fuel), fc in fcs.items():
        if fc.mean:
            _predictions[(sid, fuel, snap.tick)] = fc.mean[0]  # mean[0] is demand row T (RS-02)


def observe_tick(store: Any, client: Any, repo: Any, stream_connected: bool, seconds: float | None) -> None:
    """Refresh every gauge from current state (cheap; called once per pipeline run)."""
    SIM_BREAKER.set(BREAKER_VALUE.get(client.breaker.state, 2))
    SIM_STALE.set(1 if client.stale else 0)
    SIM_STREAM.set(1 if stream_connected else 0)
    DEGRADED.set(1 if store.degraded else 0)
    DB_UP.set(1 if repo is not None and repo.ok else 0)
    if seconds is not None:
        PIPELINE_SECONDS.observe(seconds)
    RECS_PENDING.set(sum(r.status == "pending" for r in store.recommendations.values()))
    active = [store.alerts[i] for i in store.active_alert_keys.values() if i in store.alerts]
    for sev in ("info", "warning", "critical"):
        ALERTS_ACTIVE.labels(sev).set(sum(a.severity == sev for a in active))
    snap = store.snapshot
    if snap is not None:
        SIM_TICK.set(snap.tick)
        m = snap.metrics
        SERVICE_LEVEL.set(m.service_level)
        UNMET.set(m.unmet_demand_liters)
        SERVED.set(m.served_demand_liters)
        ALLOC_FAILURES.set(m.allocation_failures)
        IN_TRANSIT.set(sum(a.quantity for a in snap.allocations if a.status in ("PENDING", "IN_TRANSIT")))
