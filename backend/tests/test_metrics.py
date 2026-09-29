"""SA-04: every metric the Grafana dashboards query is exposed, and the helpers really move them."""

import json
import re
from pathlib import Path

from fastapi.testclient import TestClient

from app.obs import metrics
from tests.test_api import _running_app

DASHBOARDS = Path(__file__).parents[2] / "infra" / "grafana" / "provisioning" / "dashboards" / "json"
EXTERNAL = {"node_cpu_seconds_total", "node_memory_MemAvailable_bytes", "node_memory_MemTotal_bytes", "up", "ALERTS",
            "process_resident_memory_bytes", "process_cpu_seconds_total", "vector"}  # node-exporter / Prometheus
PROMQL_WORDS = {"sum", "rate", "increase", "by", "histogram_quantile", "clamp_min", "avg", "or", "le", "status",
                "handler", "code", "endpoint", "type", "mode", "action", "result", "component", "kind", "severity",
                "job", "alertstate", "idle", "backend"}


def dashboard_metric_names() -> set[str]:
    names = set()
    for f in DASHBOARDS.glob("*.json"):
        for panel in json.loads(f.read_text())["panels"]:
            for t in panel["targets"]:
                expr = re.sub(r'\{[^}]*\}|"[^"]*"|\[[^\]]*\]', "", t["expr"])
                expr = re.sub(r"\b\d+(\.\d+)?(e-?\d+)?\b", "", expr)
                names |= {n for n in re.findall(r"[a-zA-Z_][a-zA-Z0-9_]*", expr) if n not in PROMQL_WORDS}
    return {re.sub(r"_(bucket|sum|count)$", "", n) for n in names} - EXTERNAL


async def test_dashboards_only_query_exposed_metrics() -> None:
    client: TestClient = await _running_app()
    client.get("/api/state")  # at least one HTTP request so http_* series exist
    body = client.get("/metrics").text
    exposed = {re.sub(r"_(bucket|sum|count|total|created)$", "", line.split("{")[0].split(" ")[0])
               for line in body.splitlines() if line and not line.startswith("#")}
    exposed |= {line.split(" ")[2] for line in body.splitlines() if line.startswith("# TYPE")}
    missing = {n for n in dashboard_metric_names() if n not in exposed and re.sub(r"_total$", "", n) not in exposed}
    assert not missing, f"dashboards query metrics the backend never exposes: {missing}"


async def test_pipeline_run_updates_gauges() -> None:
    client = await _running_app()  # runs one pipeline pass on a starved world
    body = client.get("/metrics").text
    assert "sim_breaker_state 0.0" in body
    assert re.search(r"^service_level 1\.0$", body, re.M)
    assert re.search(r'^alerts_active\{severity="critical"\} [1-9]', body, re.M)
    assert re.search(r"^recommendations_pending [1-9]", body, re.M)


def test_sim_endpoint_labels_do_not_explode() -> None:
    assert metrics.endpoint_label("/v1/stations/station-mirpur") == "/v1/stations/{id}"
    assert metrics.endpoint_label("/v1/allocations/42/cancel") == "/v1/allocations/{id}/cancel"
    assert metrics.endpoint_label("/v1/instance") == "/v1/instance"
