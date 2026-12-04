#!/usr/bin/env bash
# Stage 10b end-to-end test of the dashboard against the REAL running stack (no mocks):
#   1. two throwaway users (operator + viewer, random password via stdin, never in argv/logs);
#   2. Telegram is switched off for analyzer + responder (deploy/docker-compose.e2e.yml);
#   3. a real `mem` fault on web-01 -> analyzer -> incident -> responder dry-run -> kill_mem_hog L3
#      pending approval -> Playwright (desktop 1440) logs in and approves it in the browser;
#   4. a real `cpu` fault on web-01 -> kill_cpu_hog L3 -> the 390 px phone flow approves it;
#   5. cleanup (always): faults stopped, default analyzer/responder restored, test users removed
#      (or DISABLED if they approved an action: actions.approved_by keeps the audit link).
# Screenshots of every screen land in docs/thesis/10-dashboard/ (SHOTS=0 to skip).
# PHASES="desktop phone" (default) or one of them, e.g. PHASES=phone to repeat only the phone flow.
# Needs: `make up` (image built with the frontend), `make testbed-up`, `make frontend-install`.
# Takes ~10-15 min. The kill_* playbooks allow 2 runs/hour and a 10 min cooldown: wait between runs.
set -euo pipefail
cd "$(dirname "$0")/.."

COMPOSE=(docker compose --env-file .env -f deploy/docker-compose.yml)
PW_VERSION=$(sed -n 's/.*"version": "\(.*\)".*/\1/p' frontend/node_modules/@playwright/test/package.json)
PW_IMAGE="mcr.microsoft.com/playwright:v${PW_VERSION}-noble"
SHOTS_DIR=docs/thesis/10-dashboard
suffix=$(head -c 4 /dev/urandom | od -An -tx1 | tr -d ' \n')
export E2E_OPERATOR="e2e-op-$suffix" E2E_VIEWER="e2e-view-$suffix"
E2E_PASSWORD=$(head -c 24 /dev/urandom | base64 | tr -d '/+=' | cut -c1-24)
export E2E_PASSWORD
fault_pid=""
started_utc=$(date -u +%Y-%m-%dT%H:%M:%SZ)

log() { echo "[e2e $(date -u +%H:%M:%S)] $*"; }
# shellcheck disable=SC2016  # $POSTGRES_* expand inside the db container, on purpose
db_sql() { "${COMPOSE[@]}" exec -T db sh -c 'psql -v ON_ERROR_STOP=1 -At -U "$POSTGRES_USER" -d "$POSTGRES_DB"'; }

stop_fault() {
  if [[ -n $fault_pid ]] && kill -0 "$fault_pid" 2>/dev/null; then
    kill "$fault_pid" 2>/dev/null || true # fault.sh's own trap cleans up inside the container
    wait "$fault_pid" 2>/dev/null || true
  fi
  fault_pid=""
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

reject_leftovers() {
  # An L3 action the run created but did not decide (e.g. a failed test) must NOT reach the real
  # Telegram chat when Telegram is switched back on (send_approval_messages posts every pending
  # action without a message). Reject it through the normal CLI path (decide(), audited).
  local id
  for id in $(printf "SELECT id FROM actions WHERE status = 'pending_approval' AND requested_at >= '%s';\n" "$started_utc" | db_sql); do
    "${COMPOSE[@]}" exec -T backend python -m app.cli actions reject "$id" >/dev/null 2>&1 \
      && log "left-over pending action $id rejected (e2e cleanup)"
  done
}

cleanup() {
  local rc=$?
  set +e
  stop_fault
  reject_leftovers
  log "restoring the default analyzer/responder (Telegram back on)"
  "${COMPOSE[@]}" up -d analyzer responder >/dev/null 2>&1
  forget_user "$E2E_OPERATOR"
  forget_user "$E2E_VIEWER"
  exit $rc
}
trap cleanup EXIT
trap 'exit 130' INT TERM

[[ -n $PW_VERSION ]] || { echo "frontend/node_modules missing: run 'make frontend-install'" >&2; exit 1; }
curl -fsS http://127.0.0.1:8000/ | grep -q '<div id="root">' || { echo "backend does not serve the dashboard: run 'make up'" >&2; exit 1; }
[[ $(docker inspect -f '{{.State.Running}}' aegisnexus-testbed-web-01-1 2>/dev/null) == true ]] || { echo "testbed not running: make testbed-up" >&2; exit 1; }

log "users $E2E_OPERATOR (operator), $E2E_VIEWER (viewer)"
for pair in "$E2E_OPERATOR:operator" "$E2E_VIEWER:viewer"; do
  printf '%s\n' "$E2E_PASSWORD" | "${COMPOSE[@]}" exec -T backend python -m app.cli users add \
    --username "${pair%%:*}" --role "${pair##*:}" --password-stdin >/dev/null
done

log "Telegram off for analyzer/responder (e2e profile)"
"${COMPOSE[@]}" -f deploy/docker-compose.e2e.yml up -d analyzer responder >/dev/null 2>&1

run_pw() { # $1 = Playwright project
  local shots=()
  if [[ ${SHOTS:-1} == 1 ]]; then
    mkdir -p "$SHOTS_DIR"
    shots=(-e E2E_SHOTS=/shots -v "$PWD/$SHOTS_DIR:/shots")
  fi
  docker run --rm --network host --ipc host -u "$(id -u):$(id -g)" -e HOME=/tmp -e CI=1 \
    -e E2E_OPERATOR -e E2E_VIEWER -e E2E_PASSWORD "${shots[@]}" \
    -v "$PWD/frontend:/work" -w /work "$PW_IMAGE" npx playwright test --project="$1"
}

PHASES=${PHASES:-desktop phone}
if [[ " $PHASES " == *" desktop "* ]]; then
  log "fault 1: web-01 mem (-> mem_high -> kill_mem_hog L3)"
  scripts/fault.sh web-01 mem 600 >/dev/null 2>&1 &
  fault_pid=$!
  run_pw desktop
  stop_fault
fi
if [[ " $PHASES " == *" phone "* ]]; then
  log "fault 2: web-01 cpu (-> cpu_high -> kill_cpu_hog L3)"
  scripts/fault.sh web-01 cpu 600 >/dev/null 2>&1 &
  fault_pid=$!
  run_pw phone
  stop_fault
fi
log "e2e passed"
