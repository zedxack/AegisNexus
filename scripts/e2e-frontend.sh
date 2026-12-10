#!/usr/bin/env bash
# Stage 10b end-to-end test of the dashboard against the REAL running stack (no mocks):
#   1. two throwaway users (operator + viewer, random password via stdin, never in argv/logs);
#   2. Telegram is switched off for analyzer + responder (deploy/docker-compose.e2e.yml);
#   3. a real `mem` fault on web-01 -> analyzer -> incident -> responder dry-run -> kill_mem_hog L3
#      pending approval -> Playwright (desktop 1440) logs in and approves it in the browser;
#   4. a real `cpu` fault on web-01 -> kill_cpu_hog L3 -> the 390 px phone flow approves it;
#   5. cleanup (always): fault process killed; then, with Telegram STILL off, the run is drained
#      (left-over L3 approvals rejected, post-checks finished, node quiet, the run's queued
#      notifications disabled) so nothing of it reaches the real chat; then the default
#      analyzer/responder are restored and the test users removed (or DISABLED if they approved an
#      action: actions.approved_by keeps the audit link). Draining adds ~5-10 min.
# Screenshots of every screen land in docs/thesis/10-dashboard/ (SHOTS=0 to skip).
# On a Playwright failure its test-results/ (trace.zip, error-context.md) are kept in experiments/logs/e2e-<ts>-<project>/.
# PHASES="desktop phone" (default) or one of them, e.g. PHASES=phone to repeat only the phone flow.
# ASSISTANT=1 (`make e2e-assistant`): the scenario with the REAL local model instead. Needs
# `make assistant-up`; the backend runs with ASSISTANT_ENABLED=true only for the run; screenshots go
# to docs/thesis/11-assistant/. In CI there is no model, so it is skipped with that reason.
# Needs: `make up` (image built with the frontend), `make testbed-up`, `make frontend-install`.
# Takes ~15-25 min (tests ~5 min + draining). The kill_* playbooks allow 2 runs/hour and a 10 min cooldown: wait between runs.
set -euo pipefail
cd "$(dirname "$0")/.."

ASSISTANT=${ASSISTANT:-0}
if [[ $ASSISTANT == 1 && -n ${CI:-} ]]; then
  echo "SKIP e2e-assistant: CI has no local LLM (model files are not in the repository; ~3 GB, CPU only)"
  exit 0
fi
COMPOSE=(docker compose --env-file .env -f deploy/docker-compose.yml)
PW_VERSION=$(sed -n 's/.*"version": "\(.*\)".*/\1/p' frontend/node_modules/@playwright/test/package.json)
PW_IMAGE="mcr.microsoft.com/playwright:v${PW_VERSION}-noble"
SHOTS_DIR=docs/thesis/10-dashboard
[[ $ASSISTANT == 1 ]] && SHOTS_DIR=docs/thesis/11-assistant
suffix=$(head -c 4 /dev/urandom | od -An -tx1 | tr -d ' \n')
export E2E_OPERATOR="e2e-op-$suffix" E2E_VIEWER="e2e-view-$suffix" E2E_ADMIN="e2e-adm-$suffix"
E2E_PASSWORD=$(head -c 24 /dev/urandom | base64 | tr -d '/+=' | cut -c1-24)
export E2E_PASSWORD
fault_pid=""
fault_node=""
NODE=web-01                # every e2e fault goes to this testbed node
DRAIN_TIMEOUT=${DRAIN_TIMEOUT:-900}

log() { echo "[e2e $(date -u +%H:%M:%S)] $*"; }
# shellcheck disable=SC2016  # $POSTGRES_* expand inside the db container, on purpose
db_sql() { "${COMPOSE[@]}" exec -T db sh -c 'psql -v ON_ERROR_STOP=1 -At -U "$POSTGRES_USER" -d "$POSTGRES_DB"'; }
started_db=$(echo "SELECT now();" | db_sql) # DB clock, not the host's: compared with DB timestamps

stop_fault() {
  # fault.sh's TERM trap only runs after its foreground `docker exec` returns (up to the full fault
  # duration), so kill the injected process inside the container first (the same pkill as fault.sh).
  if [[ -n $fault_node ]]; then
    docker exec "aegisnexus-testbed-${fault_node}-1" pkill -f aegis-fault 2>/dev/null || true
  fi
  if [[ -n $fault_pid ]] && kill -0 "$fault_pid" 2>/dev/null; then
    kill "$fault_pid" 2>/dev/null || true
    wait "$fault_pid" 2>/dev/null || true
  fi
  fault_pid=""
  fault_node=""
}

start_fault() { # $1 = kind
  fault_node=$NODE
  scripts/fault.sh "$NODE" "$1" 600 >/dev/null 2>&1 &
  fault_pid=$!
}

forget_user() {
  # Remove the account when nothing references it; one that approved a real action stays as
  # history (FK actions.approved_by) but is disabled: sessions gone, it can never log in again.
  local u=$1 gone
  gone=$(printf "DELETE FROM users WHERE username = '%s' AND NOT EXISTS (SELECT 1 FROM actions WHERE approved_by = users.id) RETURNING 1;\n" "$u" | db_sql | head -1)
  if [[ $gone == 1 ]]; then
    log "user $u removed"
  elif "${COMPOSE[@]}" exec -T backend python -m app.cli users disable --username "$u" >/dev/null 2>&1; then
    log "user $u disabled (approved an action; kept for the audit trail)"
  fi
}

run_sql() { printf "%s\n" "$1" | db_sql; }
SRV="(SELECT id FROM servers WHERE hostname = '$NODE')"

wait_steps() {
  # An action approved in the browser must run against the fault the operator saw: stopping the
  # fault first makes the agent refuse it ("target changed", 2026-12-04 08:06). Max 120 s.
  local _
  for _ in $(seq 24); do
    [[ $(run_sql "SELECT count(*) FROM actions WHERE server_id = $SRV AND requested_at >= '$started_db' AND (status = 'approved' OR (status = 'running' AND phase = 'steps'));") == 0 ]] && return 0
    sleep 5
  done
  log "WARNING: an approved action is still executing after 120 s"
}

drain() {
  # Nothing the run caused may reach the real Telegram chat. So while analyzer + responder still run
  # WITHOUT Telegram: reject every L3 action of the run that is still waiting (normal CLI path,
  # decide(), audited), and wait until each action of the run is terminal (post-checks take up to
  # 4 min) and the node has no firing alert and no open incident (incident_resolve_after 300 s).
  local deadline=$((SECONDS + DRAIN_TIMEOUT)) id busy
  log "draining the run with Telegram still off (max ${DRAIN_TIMEOUT}s)"
  while :; do
    for id in $(run_sql "SELECT id FROM actions WHERE server_id = $SRV AND requested_at >= '$started_db' AND status = 'pending_approval' AND phase = 'approval';"); do
      "${COMPOSE[@]}" exec -T backend python -m app.cli actions reject "$id" >/dev/null 2>&1 \
        && log "left-over pending action $id rejected (e2e cleanup)"
    done
    busy=$(run_sql "SELECT (SELECT count(*) FROM actions WHERE server_id = $SRV AND requested_at >= '$started_db' AND status IN ('pending_approval', 'approved', 'running'))
      + (SELECT count(*) FROM alerts WHERE server_id = $SRV AND state = 'firing')
      + (SELECT count(*) FROM incidents WHERE server_id = $SRV AND status IN ('open', 'acknowledged', 'mitigating'));")
    [[ $busy == 0 ]] && break
    if ((SECONDS >= deadline)); then
      log "WARNING: $NODE not quiet after ${DRAIN_TIMEOUT}s ($busy open items); a later notice may reach Telegram"
      break
    fi
    sleep 10
  done
  sleep 15 # one more analyzer notifier pass (it marks outbox rows 'disabled' while Telegram is off)
  "${COMPOSE[@]}" stop analyzer responder >/dev/null 2>&1
  local n
  n=$(run_sql "WITH d AS (UPDATE notifications SET status = 'disabled', last_error = 'e2e run (telegram off)' WHERE status = 'pending' AND created_at >= '$started_db' RETURNING 1) SELECT count(*) FROM d;")
  [[ $n == 0 ]] || log "$n queued notification(s) of the run disabled"
}

cleanup() {
  local rc=$?
  set +e
  stop_fault
  [[ ${telegram_off:-0} == 1 ]] && drain
  log "restoring the default analyzer/responder (Telegram back on)"
  "${COMPOSE[@]}" up -d analyzer responder >/dev/null 2>&1
  forget_user "$E2E_OPERATOR"
  forget_user "$E2E_VIEWER"
  forget_user "$E2E_ADMIN"
  if [[ $ASSISTANT == 1 ]]; then
    log "restoring the backend (assistant back to its .env setting)"
    "${COMPOSE[@]}" up -d --wait backend >/dev/null 2>&1
  fi
  exit $rc
}
trap cleanup EXIT
trap 'exit 130' INT TERM

[[ -n $PW_VERSION ]] || { echo "frontend/node_modules missing: run 'make frontend-install'" >&2; exit 1; }
# Stage 12a: the dashboard is reached over HTTPS through the proxy. The certificate chain is verified HERE
# (curl --cacert against the local CA); only then is the browser told to accept the same certificate.
E2E_BASE_URL=${E2E_BASE_URL:-https://localhost:8443}
CA=deploy/certs/ca.pem
[[ -f $CA ]] || { echo "no $CA: run 'make certs' and 'make up'" >&2; exit 1; }
grep -q '<div id="root">' <<<"$(curl -fsS --cacert "$CA" --retry 10 --retry-all-errors --retry-delay 1 "$E2E_BASE_URL/" 2>/dev/null)" || { echo "the dashboard is not served over verified HTTPS at $E2E_BASE_URL: run 'make certs && make up'" >&2; exit 1; }
hsts=$(curl -sSI --cacert "$CA" "$E2E_BASE_URL/" | grep -ci '^strict-transport-security:' || true)
[[ $hsts == 1 ]] || { echo "HSTS header missing on HTTPS" >&2; exit 1; }
plain=$(curl -sSI "http://localhost:${PROXY_HTTP_PORT:-8080}/" | tr -d '\r' | awk 'tolower($1)=="location:" {print $2}')
[[ $plain == https://* ]] || { echo "plain HTTP is not redirected to HTTPS (got '$plain')" >&2; exit 1; }
[[ $(docker inspect -f '{{.State.Running}}' aegisnexus-testbed-web-01-1 2>/dev/null) == true ]] || { echo "testbed not running: make testbed-up" >&2; exit 1; }

if [[ $ASSISTANT == 1 ]]; then
  [[ $(docker inspect -f '{{.State.Running}}' aegisnexus-assistant-llm-1 2>/dev/null) == true ]] || { echo "model not running: make assistant-up" >&2; exit 1; }
  log "backend with ASSISTANT_ENABLED=true for this run"
  ASSISTANT_ENABLED=true "${COMPOSE[@]}" up -d --wait backend >/dev/null 2>&1
  "${COMPOSE[@]}" exec -T backend python -m app.cli assistant warmup >/dev/null
fi

log "users $E2E_OPERATOR (operator), $E2E_VIEWER (viewer), $E2E_ADMIN (admin)"
for pair in "$E2E_OPERATOR:operator" "$E2E_VIEWER:viewer" "$E2E_ADMIN:admin"; do
  printf '%s\n' "$E2E_PASSWORD" | "${COMPOSE[@]}" exec -T backend python -m app.cli users add \
    --username "${pair%%:*}" --role "${pair##*:}" --password-stdin >/dev/null
done

log "Telegram off for analyzer/responder (e2e profile)"
telegram_off=1
"${COMPOSE[@]}" -f deploy/docker-compose.e2e.yml up -d analyzer responder >/dev/null 2>&1

run_pw() { # $1 = Playwright project
  local shots=()
  if [[ ${SHOTS:-1} == 1 ]]; then
    mkdir -p "$SHOTS_DIR"
    shots=(-e E2E_SHOTS=/shots -v "$PWD/$SHOTS_DIR:/shots")
  fi
  local rc=0
  docker run --rm --network host --ipc host -u "$(id -u):$(id -g)" -e HOME=/tmp -e CI=1 \
    -e E2E_OPERATOR -e E2E_VIEWER -e E2E_ADMIN -e E2E_PASSWORD -e E2E_ASSISTANT="$ASSISTANT" -e E2E_BASE_URL="$E2E_BASE_URL" -e E2E_IGNORE_TLS=1 "${shots[@]}" \
    -v "$PWD/frontend:/work" -w /work "$PW_IMAGE" npx playwright test --project="$1" || rc=$?
  if ((rc != 0)); then
    # Playwright wipes frontend/test-results/ on its next start: keep this failure's evidence
    # (trace.zip, error-context.md, failure screenshot) in experiments/logs/ (gitignored). A trace records
    # the login form, so it may hold this run's throwaway password: owner-only, never commit or share it.
    local keep
    keep="experiments/logs/e2e-$(date -u +%Y%m%dT%H%M%S)-$1"
    mkdir -p "$keep"
    cp -a frontend/test-results/. "$keep/" 2>/dev/null || true
    chmod -R go-rwx "$keep"
    log "playwright ($1) failed (exit $rc); test-results kept in $keep/ (npx playwright show-trace <trace.zip>)"
  fi
  return "$rc"
}

PHASES=${PHASES:-desktop phone}
if [[ $ASSISTANT == 1 ]]; then
  PHASES=assistant
  # mem, not cpu: the testbed shares the host CPU with the model, and a cpu fault pushes answers
  # past the 180 s limit
  log "fault: web-01 mem (a firing alert the assistant can talk about and propose for)"
  start_fault mem
  run_pw assistant
  wait_steps
  stop_fault
fi
if [[ " $PHASES " == *" desktop "* ]]; then
  log "fault 1: web-01 mem (-> mem_high -> kill_mem_hog L3)"
  start_fault mem
  run_pw desktop
  wait_steps
  stop_fault
fi
if [[ " $PHASES " == *" phone "* ]]; then
  log "fault 2: web-01 cpu (-> cpu_high -> kill_cpu_hog L3)"
  start_fault cpu
  run_pw phone
  wait_steps
  stop_fault
fi
if [[ ${SHOTS:-1} == 1 ]]; then
  log "screenshots over the 500 KiB pre-commit limit -> 256-colour palette"
  (cd backend && uv run python -I ../scripts/shrink-screenshots.py "../$SHOTS_DIR")
fi
log "e2e passed"
