"""Generates the Grafana dashboards (provisioned from JSON, never clicked together).
Run after editing:  python3 infra/grafana/make_dashboards.py   → writes provisioning/dashboards/json/*.json"""

import json
from pathlib import Path

OUT = Path(__file__).parent / "provisioning" / "dashboards" / "json"
DS = {"type": "prometheus", "uid": "prometheus"}
ERR_PCT = ('(100 * sum(rate(http_requests_total{status=~"5.."}[1m]))'
           " / clamp_min(sum(rate(http_requests_total[1m])), 1e-9)) or vector(0)")
P = "histogram_quantile({q}, sum(rate(http_request_duration_highr_seconds_bucket[1m])) by (le))"


class Board:
    def __init__(self, uid: str, title: str, description: str) -> None:
        self.uid, self.title, self.description = uid, title, description
        self.panels: list[dict] = []
        self.x = self.y = self.row_h = 0

    def _place(self, w: int, h: int) -> dict:
        if self.x + w > 24:
            self.x, self.y, self.row_h = 0, self.y + self.row_h, 0
        pos = {"x": self.x, "y": self.y, "w": w, "h": h}
        self.x += w
        self.row_h = max(self.row_h, h)
        return pos

    def _panel(self, kind: str, title: str, exprs: list[tuple[str, str]], unit: str, w: int, h: int,
               extra: dict | None = None, instant: bool = False) -> None:
        self.panels.append({
            "id": len(self.panels) + 1, "type": kind, "title": title, "datasource": DS,
            "gridPos": self._place(w, h),
            "targets": [{"refId": chr(65 + i), "datasource": DS, "expr": e, "legendFormat": leg,
                         "instant": instant, "range": not instant} for i, (e, leg) in enumerate(exprs)],
            "fieldConfig": {"defaults": {"unit": unit, **(extra or {})}, "overrides": []},
            "options": {"legend": {"displayMode": "list", "placement": "bottom"}, "reduceOptions":
                        {"calcs": ["lastNotNull"]}, "colorMode": "background", "graphMode": "area"},
        })

    def stat(self, title: str, expr: str, unit: str = "none", steps: list | None = None,
             mappings: list | None = None, w: int = 4) -> None:
        th = {"mode": "absolute", "steps": steps or [{"color": "blue", "value": None}]}
        self._panel("stat", title, [(expr, "")], unit, w, 4, {"thresholds": th, "mappings": mappings or []})

    def ts(self, title: str, exprs: list[tuple[str, str]], unit: str = "none", w: int = 12) -> None:
        self._panel("timeseries", title, exprs, unit, w, 8, {"custom": {"lineWidth": 2, "fillOpacity": 10}})

    def table(self, title: str, expr: str, w: int = 24) -> None:
        self._panel("table", title, [(expr, "")], "none", w, 6, instant=True)

    def json(self) -> dict:
        return {"uid": self.uid, "title": self.title, "description": self.description, "tags": ["fuelops"],
                "timezone": "browser", "schemaVersion": 39, "refresh": "5s", "editable": True,
                "time": {"from": "now-15m", "to": "now"}, "panels": self.panels}


def green_below(red_from: float) -> list:
    return [{"color": "green", "value": None}, {"color": "red", "value": red_from}]


def red_below(green_from: float, amber_from: float | None = None) -> list:
    steps = [{"color": "red", "value": None}]
    if amber_from is not None:
        steps.append({"color": "orange", "value": amber_from})
    return steps + [{"color": "green", "value": green_from}]


BREAKER = [{"type": "value", "options": {"0": {"text": "CLOSED", "color": "green"},
                                          "1": {"text": "HALF OPEN", "color": "orange"},
                                          "2": {"text": "OPEN", "color": "red"}}}]
YES_NO_BAD = [{"type": "value", "options": {"0": {"text": "no", "color": "green"}, "1": {"text": "YES", "color": "red"}}}]
UP = [{"type": "value", "options": {"0": {"text": "DOWN", "color": "red"}, "1": {"text": "UP", "color": "green"}}}]
LIVE = [{"type": "value", "options": {"0": {"text": "polling", "color": "orange"},
                                       "1": {"text": "live", "color": "green"}}}]

# --- App: HTTP + system ---------------------------------------------------------------------
app = Board("fuelops-app", "FuelOps · App & System", "API traffic, latency, errors, host + backend resources")
app.stat("Backend", 'up{job="backend"}', mappings=UP)
app.stat("Requests / s", "sum(rate(http_requests_total[1m]))", "reqps")
app.stat("Error rate", ERR_PCT, "percent", green_below(5))
app.stat("p95 latency", P.format(q=0.95), "s", [{"color": "green", "value": None}, {"color": "orange", "value": 0.3},
                                                 {"color": "red", "value": 1}])
app.stat("Host CPU", '100 * (1 - avg(rate(node_cpu_seconds_total{mode="idle"}[1m])))', "percent", green_below(85))
app.stat("Host memory", "100 * (1 - node_memory_MemAvailable_bytes / node_memory_MemTotal_bytes)", "percent",
         green_below(90))
app.ts("Latency p50 / p95 / p99", [(P.format(q=q), f"p{int(q * 100)}") for q in (0.5, 0.95, 0.99)], "s")
app.ts("Requests / s by endpoint", [("sum by (handler) (rate(http_requests_total[1m]))", "{{handler}}")], "reqps")
app.ts("Responses by status", [("sum by (status) (rate(http_requests_total[1m]))", "{{status}}")], "reqps")
app.ts("Backend process", [('process_resident_memory_bytes{job="backend"}', "memory (RSS)")], "bytes")
app.ts("Host CPU / memory %", [('100 * (1 - avg(rate(node_cpu_seconds_total{mode="idle"}[1m])))', "CPU"),
                               ("100 * (1 - node_memory_MemAvailable_bytes / node_memory_MemTotal_bytes)", "memory")],
       "percent")
app.ts("Backend CPU (cores)", [('rate(process_cpu_seconds_total{job="backend"}[1m])', "backend")], "none")
app.table("Firing alerts (Prometheus rules)", 'ALERTS{alertstate="firing"}')

# --- Simulator link -------------------------------------------------------------------------
sim = Board("fuelops-sim", "FuelOps · Simulator link", "Resilience of the simulator integration")
sim.stat("Circuit breaker", "sim_breaker_state", mappings=BREAKER)
sim.stat("Degraded mode", "degraded_mode", mappings=YES_NO_BAD)
sim.stat("Stale data", "sim_stale", mappings=YES_NO_BAD)
sim.stat("Tick trigger", "sim_stream_connected", mappings=LIVE)
sim.stat("Sim tick", "sim_tick")
sim.stat("Database", "database_up", mappings=UP)
sim.ts("Sim latency p95 by endpoint",
       [("histogram_quantile(0.95, sum by (le, endpoint) (rate(sim_latency_seconds_bucket[1m])))", "{{endpoint}}")],
       "s")
sim.ts("Sim calls / s by result", [("sum by (code) (rate(sim_requests_total[1m]))", "{{code}}")], "reqps")
sim.ts("Failures: 503 / timeout / connection / breaker",
       [('sum by (code) (rate(sim_requests_total{code=~"503|timeout|conn_error|circuit_open"}[1m]))', "{{code}}"),
        ('sum(rate(sim_requests_total{code=~"503|timeout|conn_error|circuit_open"}[1m])) or vector(0)', "total")],
       "reqps")
sim.ts("Breaker & degraded over time", [("sim_breaker_state", "breaker (2=open)"), ("degraded_mode", "degraded"),
                                        ("sim_stale", "stale"), ("sim_stream_connected", "stream live")])

# --- Intelligence ---------------------------------------------------------------------------
intel = Board("fuelops-intel", "FuelOps · Intelligence", "Forecast quality, decisions, alerts, fallbacks")
intel.stat("Forecast MAE (L/tick)", "forecast_mae", "none", w=4)
intel.stat("Forecast MAPE", "forecast_mape", "percent", green_below(25), w=4)
intel.stat("Pending recommendations", "recommendations_pending", w=4)
intel.stat("Critical alerts", 'alerts_active{severity="critical"}', steps=green_below(1), w=4)
intel.stat("Fallbacks (15m)", "sum(increase(fallback_activations_total[15m])) or vector(0)",
           steps=[{"color": "green", "value": None}, {"color": "orange", "value": 1}], w=4)
intel.stat("Pipeline p95", "histogram_quantile(0.95, sum(rate(pipeline_duration_seconds_bucket[5m])) by (le))",
           "s", w=4)
intel.ts("Forecast error", [("forecast_mae", "MAE (L/tick)"), ("forecast_mape", "MAPE %")])
intel.ts("Recommendation confidence (median, p10)",
         [(f"histogram_quantile({q}, sum(rate(recommendation_confidence_bucket[5m])) by (le))", lbl)
          for q, lbl in ((0.5, "median"), (0.1, "p10"))], "percentunit")
intel.ts("Alerts opened (5m) by type", [("sum by (type) (increase(alerts_total[5m]))", "{{type}}")])
intel.ts("Decisions (5m) by mode / result",
         [("sum by (mode, action, result) (increase(decisions_total[5m]))", "{{mode}} {{action}} {{result}}"),
          ("sum(increase(decisions_total[5m])) or vector(0)", "total")])
intel.ts("Fallback activations (5m) by component",
         [("sum by (component) (increase(fallback_activations_total[5m]))", "{{component}}")])
intel.ts("LLM calls (5m) by result", [("sum by (kind, result) (increase(llm_requests_total[5m]))",
                                       "{{kind}} {{result}}")])

# --- Business ---------------------------------------------------------------------------------
biz = Board("fuelops-business", "FuelOps · Business (simulated)", "Ground truth from the simulator's /v1/metrics")
biz.stat("Service level", "service_level", "percentunit", red_below(0.98, 0.95), w=5)
biz.stat("Unmet demand", "unmet_demand_liters", "litre", green_below(1), w=5)
biz.stat("Served demand", "served_demand_liters", "litre", w=5)
biz.stat("In transit", "allocations_in_transit_liters", "litre", w=5)
biz.stat("Allocation failures", "allocation_failures", steps=green_below(1), w=4)
biz.ts("Service level", [("service_level", "service level")], "percentunit")
biz.ts("Unmet vs served demand", [("unmet_demand_liters", "unmet"), ("served_demand_liters", "served")], "litre")
biz.ts("Liters in transit", [("allocations_in_transit_liters", "pending + in transit")], "litre")
biz.ts("Approved shipments (5m)", [('sum(increase(decisions_total{action="approve",result="ok"}[5m])) or vector(0)', "approved")])

if __name__ == "__main__":
    OUT.mkdir(parents=True, exist_ok=True)
    for board in (app, sim, intel, biz):
        (OUT / f"{board.uid}.json").write_text(json.dumps(board.json(), indent=1) + "\n")
        print(f"wrote {board.uid}.json ({len(board.panels)} panels)")
