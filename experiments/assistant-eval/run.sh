#!/usr/bin/env bash
# Assistant evaluation (docs/assistant/eval/README.md s.6; Stage 11a-3). Started by
# `make assistant-eval SPLIT=dev|test [OUT=experiments/results/assistant-eval-...]` in the
# background (systemd-inhibit, log in experiments/logs/). OUT = resume that run: answered items
# are skipped.
#
# Conditions it enforces: AC power; no experiment run in progress; the testbed nodes run; the
# assistant containers are healthy; Telegram OFF for the duration (analyzer + responder recreated
# with the e2e override, defaults restored on exit, also on failure). Temporary users (viewer/operator/admin) are created
# with random passwords that are never printed, and disabled on exit. ASSISTANT_ENABLED is
# switched on inside the harness process only: the stack's API stays off.
set -euo pipefail
cd "$(dirname "$0")/../.."

split="${1:?usage: run.sh dev|test|dev2|test2|learning[-dev|-v2]-off|learning[-dev|-v2]-on [OUT]}"
out="${2:-}"
if [ -n "$out" ]; then  # a resume: absolute (the harness runs in backend/), and it must exist
  out=$(realpath -m -- "$out")
  [ -f "$out/meta.json" ] || { echo "OUT=$out: no earlier run there: refused" >&2; exit 1; }
fi
compose=(docker compose --env-file .env -f deploy/docker-compose.yml)
uvb=(uv run --directory backend)
ts=$(date -u +%Y%m%dT%H%M%SZ)
log() { echo "[$(date -u +%H:%M:%S)] $*"; }

on_ac=0
for f in /sys/class/power_supply/*/online; do
  [ -r "$f" ] && [ "$(cat "$f")" = "1" ] && on_ac=1
done
[ "$on_ac" = 1 ] || { log "not on AC power: refused"; exit 1; }

running=$("${compose[@]}" exec -T db sh -c \
  'psql -U "$POSTGRES_USER" -d "$POSTGRES_DB" -At -c "SELECT count(*) FROM experiment_runs WHERE status = '"'running'"'"')
[ "$running" = 0 ] || { log "an experiment run is in progress: refused"; exit 1; }

for c in aegisnexus-assistant-llm-1 aegisnexus-assistant-embed-1; do
  h=$(docker inspect -f '{{.State.Health.Status}}' "$c" 2>/dev/null || echo missing)
  [ "$h" = healthy ] || { log "$c is $h (make assistant-up): refused"; exit 1; }
done
for c in aegisnexus-testbed-web-01-1 aegisnexus-testbed-db-01-1 aegisnexus-testbed-file-01-1; do
  s=$(docker inspect -f '{{.State.Status}}' "$c" 2>/dev/null || echo missing)
  [ "$s" = running ] || { log "$c is $s (README s.6.1: stack + testbed running): refused"; exit 1; }
done
ip() { docker inspect -f '{{range .NetworkSettings.Networks}}{{.IPAddress}}{{end}}' "$1"; }
export ASSISTANT_LLM_URL="http://$(ip aegisnexus-assistant-llm-1):8080"
export ASSISTANT_EMBED_URL="http://$(ip aegisnexus-assistant-embed-1):8080"

users=()
restore() {
  set +e
  for u in "${users[@]}"; do
    "${uvb[@]}" python -m app.cli users disable --username "$u" >/dev/null
  done
  log "temporary users disabled: ${users[*]:-none}"
  "${compose[@]}" up -d analyzer responder >/dev/null 2>&1
  log "analyzer + responder restored to the default configuration (Telegram as configured)"
}
trap restore EXIT

log "Telegram OFF for the evaluation (analyzer + responder with deploy/docker-compose.e2e.yml)"
"${compose[@]}" -f deploy/docker-compose.e2e.yml up -d analyzer responder >/dev/null 2>&1

spec=""
for role in viewer operator admin; do
  u="eval-${split}-${ts,,}-${role}"
  users+=("$u")  # before `add`: a half-created user is disabled by the trap too
  openssl rand -hex 24 | "${uvb[@]}" python -m app.cli users add --username "$u" --role "$role" \
    --password-stdin >/dev/null
  spec+="${spec:+,}${role}=${u}"
done
log "temporary users: ${users[*]}"

log "incident embeddings index (find_similar_incidents)"
"${uvb[@]}" python -m app.assistant index

case "$split" in
  learning-off|learning-on)  # Stage 11c: docs/assistant/eval/learning (one run per arm, no resume)
    args=(eval-learning --arm "${split#learning-}" --users "$spec") ;;
  learning-dev-off|learning-dev-on|learning-v2-off|learning-v2-on)  # Stage 12b: dev set / closed v2
    rest=${split#learning-}
    args=(eval-learning --set "${rest%-*}" --arm "${rest##*-}" --users "$spec") ;;
  *)
    args=(eval run --split "$split" --users "$spec")
    [ -n "$out" ] && args+=(--out "$out") ;;
esac
log "harness: ${args[*]}"
"${uvb[@]}" python -m app.assistant "${args[@]}"
log "done"
