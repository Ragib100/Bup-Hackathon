#!/usr/bin/env bash
# Load test runner (SA-07). Evidence goes to loadtest/results/ (committed).
#   loadtest/run.sh baseline     normal run
#   loadtest/run.sh latency      same run with the sim `latency` fault (delay_ms=500) injected via OUR chaos API
# Needs: the app running, k6 installed. Env: BASE (default http://localhost:3000), DELAY_MS (default 500), STAGE (default 30s).
# K6_ARGS: extra k6 flags, e.g. K6_ARGS="--out csv=/tmp/timeline.csv" for latency over time.
# Docker (`make up`): creates/refreshes a `loadtest` viewer with a fresh random password each run (never stored).
# Local backend without DB (no CLI users): LT_USER=admin BASE=http://localhost:8080 (password from .env).
set -euo pipefail
cd "$(dirname "$0")/.."

RUN=${1:-baseline}
BASE=${BASE:-http://localhost:3000}
DELAY_MS=${DELAY_MS:-500}
OUT=loadtest/results
COMPOSE="docker compose --env-file .env -f infra/docker-compose.yml"
mkdir -p "$OUT"

# 1. viewer user (getpass falls back to stdin without a tty)
LT_USER=${LT_USER:-loadtest}
admin_password() { echo "${ADMIN_PASSWORD:-$(grep -E '^ADMIN_PASSWORD=' .env | cut -d= -f2-)}"; }
[[ "$LT_USER" == "admin" && -z "${LT_PASSWORD:-}" ]] && LT_PASSWORD=$(admin_password)
if [[ -z "${LT_PASSWORD:-}" ]]; then
  LT_PASSWORD=$(python3 -c 'import secrets; print(secrets.token_urlsafe(18))')
  printf '%s\n%s\n' "$LT_PASSWORD" "$LT_PASSWORD" |
    $COMPOSE exec -T backend python -m app.api.users add "$LT_USER" viewer 2>/dev/null | tail -1
fi

# 2. optional fault, through the admin-only chaos API (never the sim directly)
JAR=$(mktemp)
STATS_PID=""
cleanup() {
  [[ -n "$STATS_PID" ]] && kill "$STATS_PID" 2>/dev/null || true
  if [[ "$RUN" == "latency" ]]; then
    curl -sS -b "$JAR" -X POST "$BASE/api/chaos/clear" -H 'content-type: application/json' -d '{}' -o /dev/null || true
    echo "fault cleared"
  fi
  rm -f "$JAR"
}
trap cleanup EXIT

if [[ "$RUN" == "latency" ]]; then
  ADMIN_PASSWORD=$(admin_password)
  ADMIN_PASSWORD=$ADMIN_PASSWORD python3 -c \
    'import json, os; print(json.dumps({"username": "admin", "password": os.environ["ADMIN_PASSWORD"]}))' |
    curl -sS -f -o /dev/null -c "$JAR" -H 'content-type: application/json' -d @- "$BASE/api/auth/login"
  curl -sS -f -b "$JAR" -H 'content-type: application/json' -X POST "$BASE/api/chaos/fault" \
    -d "{\"type\":\"latency\",\"duration_seconds\":300,\"parameters\":{\"delay_ms\":$DELAY_MS}}" -o /dev/null
  echo "latency fault active: every sim call +${DELAY_MS} ms for 300 s"
  sleep 5  # let the tick loop feel it
fi

# 3. CPU/mem every 5 s while k6 runs: containers + a locally run uvicorn backend (if any)
{
  echo "time,process,cpu_pct,mem_usage"
  while true; do
    now=$(date +%H:%M:%S)
    docker stats --no-stream --format '{{.Name}},{{.CPUPerc}},{{.MemUsage}}' | sed "s/^/$now,/"
    for pid in $(pgrep -f 'bin/uvicorn app.main:app .*--port 8080' || true); do
      [[ $(ps -o comm= -p "$pid") == uvicorn ]] || continue
      top -b -d 1 -n 2 -p "$pid" | tail -1 | awk '{print $9, $6}' | awk -v t="$now" -v p="$pid" '{printf "%s,local-backend-%s,%s%%,%.0fMiB\n", t, p, $1, $2/1024}'
    done
    sleep 5
  done
} > "$OUT/$RUN-resources.csv" &
STATS_PID=$!

# 4. the test (thresholds failing makes k6 exit 99; keep going so evidence is saved)
set +e
STAGE=${STAGE:-30s} BASE=$BASE RUN=$RUN LT_USER=$LT_USER LT_PASSWORD=$LT_PASSWORD k6 run ${K6_ARGS:-} loadtest/decision.js
K6_EXIT=$?
set -e
echo "k6 exit $K6_EXIT · evidence: $OUT/$RUN-summary.{txt,json}, $OUT/$RUN-resources.csv"
