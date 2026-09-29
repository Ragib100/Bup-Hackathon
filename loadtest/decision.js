// k6 load test for the read API the dashboard polls (SA-07).
// Run:  loadtest/run.sh baseline    (or: loadtest/run.sh latency  → with the sim latency fault)
// Direct: BASE=http://localhost:3000 LT_USER=loadtest LT_PASSWORD=... RUN=baseline k6 run loadtest/decision.js
// Login is rate-limited (5/min), so we log in ONCE in setup() and share the cookie with every VU.
import http from "k6/http";
import { check, fail, sleep } from "k6";
import { textSummary } from "https://jslib.k6.io/k6-summary/0.1.0/index.js";

const BASE = __ENV.BASE || "http://localhost:3000";
const RUN = __ENV.RUN || "baseline";
const STAGE = __ENV.STAGE || "30s"; // STAGE=10s for a quick run
const ENDPOINTS = ["/api/state", "/api/recommendations", "/api/health"];

export const options = {
  scenarios: {
    dashboard: {
      executor: "ramping-vus",
      startVUs: 1,
      stages: [
        { duration: STAGE, target: 10 },
        { duration: STAGE, target: 50 },
        { duration: STAGE, target: 100 },
        { duration: STAGE, target: 100 },
        { duration: "5s", target: 0 },
      ],
      gracefulRampDown: "10s",
    },
  },
  thresholds: {
    http_req_failed: ["rate<0.01"],
    http_req_duration: ["p(95)<300"],
    "http_req_duration{endpoint:/api/state}": ["p(95)<300"],
    "http_req_duration{endpoint:/api/recommendations}": ["p(95)<300"],
    "http_req_duration{endpoint:/api/health}": ["p(95)<300"],
  },
  summaryTrendStats: ["avg", "min", "med", "p(90)", "p(95)", "p(99)", "max"],
};

export function setup() {
  const user = __ENV.LT_USER || "loadtest";
  const password = __ENV.LT_PASSWORD;
  if (!password) fail("LT_PASSWORD is not set (see loadtest/run.sh)");
  const res = http.post(`${BASE}/api/auth/login`, JSON.stringify({ username: user, password }), {
    headers: { "content-type": "application/json" },
    tags: { endpoint: "login" },
  });
  if (res.status !== 200) fail(`login failed: HTTP ${res.status} ${res.body}`);
  const cookies = res.cookies;
  const name = Object.keys(cookies)[0];
  return { cookie: `${name}=${cookies[name][0].value}` };
}

export default function (data) {
  const params = { headers: { cookie: data.cookie } };
  // One "dashboard refresh": the three reads the UI polls, then think time.
  for (const path of ENDPOINTS) {
    const res = http.get(`${BASE}${path}`, { ...params, tags: { endpoint: path } });
    check(res, { [`${path} 200`]: (r) => r.status === 200 });
  }
  sleep(1);
}

export function handleSummary(data) {
  delete data.setup_data; // holds the session cookie; never write it to disk
  return {
    stdout: textSummary(data, { indent: " ", enableColors: true }),
    [`loadtest/results/${RUN}-summary.json`]: JSON.stringify(data, null, 2),
    [`loadtest/results/${RUN}-summary.txt`]: textSummary(data, { indent: " ", enableColors: false }),
  };
}
