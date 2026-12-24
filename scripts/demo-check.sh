#!/usr/bin/env bash
# Is the stack ready for the defence demo (docs/demo.md)? Reads only: starts, stops and changes nothing.
#   scripts/demo-check.sh        (or: make demo-check)
# Prints one line per check. Exit 0: ready (a "note" does not stop the demo), 1: something must be fixed.
set -euo pipefail
cd "$(dirname "$0")/.."

COMPOSE=(docker compose --env-file .env -f deploy/docker-compose.yml)
failed=0
ok() { printf '  ok    %s\n' "$1"; }
note() { printf '  note  %s\n' "$1"; }
bad() {
  printf '  FIX   %s\n        %s\n' "$1" "$2"
  failed=1
}
# shellcheck disable=SC2016  # $POSTGRES_* expand inside the db container, on purpose
db_sql() { "${COMPOSE[@]}" exec -T db sh -c 'psql -X -q -v ON_ERROR_STOP=1 -At -U "$POSTGRES_USER" -d "$POSTGRES_DB"'; }
state() { docker inspect -f '{{.State.Status}}{{if .State.Health}} {{.State.Health.Status}}{{end}}' "$1" 2>/dev/null || echo missing; }

echo "Containers"
for s in db backend proxy analyzer responder; do
  st=$(state "aegisnexus-$s-1")
  if [[ $st == "running healthy" ]]; then ok "$s"; else bad "$s: $st" "make up"; fi
done
for n in web-01 db-01 file-01; do
  st=$(state "aegisnexus-testbed-$n-1")
  if [[ $st == running* ]]; then ok "$n"; else bad "$n: $st" "make testbed-up"; fi
done
for s in assistant-llm assistant-embed; do
  st=$(state "aegisnexus-$s-1")
  if [[ $st == "running healthy" ]]; then ok "$s"; else bad "$s: $st" "make assistant-up"; fi
done
st=$(state aegisnexus-assistant-voice-1)
if [[ $st == "running healthy" ]]; then ok "assistant-voice"; else note "assistant-voice: $st (make voice-up; without it Jarvis is asked by typing)"; fi
setting() { docker exec aegisnexus-backend-1 printenv "$1" 2>/dev/null || true; } # never print a password
if [[ $(setting ASSISTANT_ENABLED) == true && -n $(setting ASSISTANT_DB_PASSWORD) ]]; then
  ok "the assistant is switched on"
else
  bad "the assistant is switched off or has no database password" "ASSISTANT_ENABLED and ASSISTANT_DB_PASSWORD in .env, then make up"
fi
if [[ $(setting ASSISTANT_VOICE_ENABLED) == true ]]; then ok "the conversation is switched on"; else note "ASSISTANT_VOICE_ENABLED is not true in .env: no conversation button"; fi

echo "Dashboard"
if curl -fsS -m 5 --cacert deploy/certs/ca.pem -o /dev/null https://localhost:8443/api/v1/health; then
  ok "https://localhost:8443 answers with the local certificate"
else
  bad "https://localhost:8443 does not answer" "make up; make certs"
fi

echo "Monitoring"
if ! facts=$(db_sql <<'SQL'
SELECT 'stale', coalesce(string_agg(h, ' ' ORDER BY h), '')
  FROM unnest(ARRAY['web-01', 'db-01', 'file-01']) h
 WHERE NOT EXISTS (SELECT FROM servers s WHERE s.hostname = h AND s.is_active
   AND s.status <> 'maintenance' AND s.last_seen_at > now() - interval '60 seconds');
SELECT 'users', count(*) FROM users WHERE is_active AND role IN ('operator', 'admin');
SELECT 'paused', coalesce(string_agg(hostname, ' ' ORDER BY hostname), '') FROM servers
 WHERE is_active AND auto_remediation_paused;
SELECT 'firing', count(*) FROM alerts WHERE state = 'firing';
SELECT 'open', count(*) FROM incidents WHERE status IN ('open', 'acknowledged', 'mitigating');
SELECT 'busy', count(*) FROM actions WHERE status IN ('pending_approval', 'queued', 'running');
SELECT 'switch', count(*) FROM runtime_settings
 WHERE key = 'autoremediation_enabled' AND value = 'false'::jsonb;
SELECT 'off:' || key, 1 FROM playbooks
 WHERE key IN ('restart_failed_service', 'kill_cpu_hog') AND NOT enabled;
SELECT 'wait:' || p.key, ceil(extract(epoch FROM max(x.requested_at) - now()) / 60
         + (p.definition->>'cooldown_seconds')::int / 60.0)
  FROM actions x JOIN playbooks p ON p.id = x.playbook_id JOIN servers s ON s.id = x.server_id
 WHERE p.key IN ('restart_failed_service', 'kill_cpu_hog') AND s.hostname = 'web-01'
   AND x.status NOT IN ('skipped', 'rejected', 'expired')
 GROUP BY p.key, p.definition
HAVING max(x.requested_at) > now() - make_interval(secs => (p.definition->>'cooldown_seconds')::int);
SELECT 'diag', count(*)
  FROM actions x JOIN playbooks p ON p.id = x.playbook_id JOIN servers s ON s.id = x.server_id
 WHERE p.key = 'collect_diagnostics' AND s.hostname = 'web-01'
   AND x.status NOT IN ('skipped', 'rejected', 'expired') AND x.requested_at > now() - interval '1 hour';
SELECT 'full:' || p.key, count(*)
  FROM actions x JOIN playbooks p ON p.id = x.playbook_id JOIN servers s ON s.id = x.server_id
 WHERE p.key IN ('restart_failed_service', 'kill_cpu_hog') AND s.hostname = 'web-01'
   AND x.status NOT IN ('skipped', 'rejected', 'expired') AND x.requested_at > now() - interval '1 hour'
 GROUP BY p.key, p.definition HAVING count(*) >= (p.definition->>'max_runs_per_hour')::int;
SQL
); then
  bad "the database does not answer" "make up"
  facts=""
fi
fact() { sed -n "s/^$1|//p" <<<"$facts"; }
if [[ -n $facts ]]; then
  if [[ -z $(fact stale) ]]; then ok "the three agents reported within the last minute"; else bad "no fresh data from (or not enrolled, inactive, in maintenance): $(fact stale)" "make testbed-up"; fi
  if [[ $(fact users) != 0 ]]; then ok "a user who may approve exists"; else bad "no active operator or admin" 'make cli ARGS="users add --username demo --role operator"'; fi
  if [[ -z $(fact paused) ]]; then ok "no circuit breaker is open"; else bad "automatic actions are paused on: $(fact paused)" 'make cli ARGS="servers resume-auto --hostname H"'; fi
  if [[ $(fact firing) == 0 && $(fact open) == 0 ]]; then
    ok "no alert is firing, no incident is open"
  else
    bad "alerts firing: $(fact firing), incidents open: $(fact open)" "wait for them to resolve; a clean start makes the demo readable"
  fi
  if [[ $(fact busy) == 0 ]]; then ok "no action is waiting or running"; else bad "actions waiting or running: $(fact busy)" "decide them on the page Amallar"; fi
  if (($(fact diag) > 2)); then note "a rehearsal within the last hour ($(fact diag) snapshots of web-01): the hourly limit may skip the next ones"; fi
  env_switch=$(docker exec aegisnexus-responder-1 printenv AUTOREMEDIATION_ENABLED 2>/dev/null || true)
  if [[ ${env_switch,,} != false && $(fact switch) == 0 ]]; then ok "automatic response is switched on"; else bad "automatic response is switched off" "page Himoyalar, or AUTOREMEDIATION_ENABLED in .env"; fi
  while IFS='|' read -r what n; do
    case $what in
      off:*) bad "playbook ${what#off:} is disabled" "make cli ARGS=\"playbooks enable ${what#off:}\"" ;;
      wait:*) bad "playbook ${what#wait:} ran a moment ago (cooldown)" "wait $n min" ;;
      full:*) bad "playbook ${what#full:} used up its hourly limit ($n runs)" "wait until the oldest run is an hour old" ;;
    esac
  done <<<"$facts"
fi

if ((failed)); then echo "NOT READY"; else echo "READY"; fi
exit "$failed"
