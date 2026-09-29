// k6 load test. TODO SA-07 (Saif). Run: k6 run loadtest/decision.js
import http from "k6/http";
import { check } from "k6";

const BASE = __ENV.BASE || "http://localhost:3000";
export const options = {
  stages: [{ duration: "30s", target: 10 }, { duration: "30s", target: 50 }, { duration: "30s", target: 0 }],
  thresholds: { http_req_failed: ["rate<0.01"], http_req_duration: ["p(95)<300"] },
};

export default function () {
  check(http.get(`${BASE}/api/state`), { "state 200": (r) => r.status === 200 });
}
