#!/usr/bin/env bash
# Demo crisis script (docs/PLAN.md) through OUR admin-only chaos API (never the sim directly).
#   infra/scripts/demo_crisis.sh          run all 4 steps (press Enter between steps)
#   infra/scripts/demo_crisis.sh 2        run one step: 1 spike · 2 disruption · 3 delay · 4 faults · clear
# Env: API (default http://localhost:3000/api), CHAOS_USER (default admin), ADMIN_PASSWORD (default: from .env).
# Ids match the published world; override for another scenario: REGION= ROUTE= DEPOT=
set -euo pipefail
cd "$(dirname "$0")/../.."

API=${API:-http://localhost:3000/api}
REGION=${REGION:-region-dhaka}
ROUTE=${ROUTE:-route-gazipur-mirpur}
DEPOT=${DEPOT:-depot-patiya}
CHAOS_USER=${CHAOS_USER:-admin}
if [[ -z "${ADMIN_PASSWORD:-}" ]]; then
  ADMIN_PASSWORD=$(grep -E '^ADMIN_PASSWORD=' .env 2>/dev/null | cut -d= -f2- || true)
fi
[[ -n "$ADMIN_PASSWORD" ]] || { echo "ADMIN_PASSWORD not set and not found in .env"; exit 1; }

JAR=$(mktemp)
trap 'rm -f "$JAR"' EXIT

# password goes through env + stdin, never on a command line (visible in `ps`)
CHAOS_USER=$CHAOS_USER ADMIN_PASSWORD=$ADMIN_PASSWORD python3 -c \
  'import json, os; print(json.dumps({"username": os.environ["CHAOS_USER"], "password": os.environ["ADMIN_PASSWORD"]}))' |
  curl -sS -f -o /dev/null -c "$JAR" -H 'content-type: application/json' -d @- "$API/auth/login" ||
  { echo "Login failed (is the app up on $API? right password?)"; exit 1; }

tick() { curl -sS -b "$JAR" "$API/state" | python3 -c 'import json, sys; print(json.load(sys.stdin)["tick"])'; }
chaos() {  # chaos <event|fault|clear> [json]
  echo "→ POST /api/chaos/$1 ${2:-}"
  curl -sS -b "$JAR" -H 'content-type: application/json' -X POST "$API/chaos/$1" -d "${2:-{\}}" \
    -w '\n  HTTP %{http_code}\n'
}

step1() {
  local t; t=$(tick)
  echo "## 1. Demand spike: $REGION ×1.8 from tick $((t + 4)) for 24 ticks (watch forecast + alerts react)"
  chaos event "{\"type\":\"demand_spike\",\"start_tick\":$((t + 4)),\"duration_ticks\":24,\"parameters\":{\"multiplier\":1.8,\"region_ids\":[\"$REGION\"]}}"
}
step2() {
  echo "## 2. Route disruption: $ROUTE for 16 ticks (watch the recommendation reroute)"
  chaos event "{\"type\":\"route_disruption\",\"duration_ticks\":16,\"parameters\":{\"route_ids\":[\"$ROUTE\"]}}"
}
step3() {
  echo "## 3. Shipment delay: $DEPOT DIESEL +8 ticks (watch the supply timeline turn DELAYED)"
  chaos event "{\"type\":\"shipment_delay\",\"duration_ticks\":1,\"parameters\":{\"delay_ticks\":8,\"depot_ids\":[\"$DEPOT\"],\"fuel_types\":[\"DIESEL\"]}}"
}
step4() {
  echo "## 4. Faults: error_rate 50% for 60s, then stream_disconnect 60s (watch breaker, degraded banner, recovery)"
  chaos fault '{"type":"error_rate","duration_seconds":60,"parameters":{"rate":0.5}}'
  echo "   waiting 60s…"; sleep 60
  chaos fault '{"type":"stream_disconnect","duration_seconds":60}'
}

case "${1:-all}" in
  1) step1 ;; 2) step2 ;; 3) step3 ;; 4) step4 ;;
  clear) chaos clear ;;
  all)
    for s in 1 2 3 4; do
      "step$s"
      [[ $s == 4 ]] || read -rp "Press Enter for the next step… "
    done ;;
  *) echo "usage: $0 [1|2|3|4|clear|all]"; exit 2 ;;
esac
