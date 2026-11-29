#!/usr/bin/env bash
# Enroll the 3 testbed servers via the backend CLI and write their tokens to testbed/.env.
# Re-running rotates the tokens (the old ones stop working), so restart the testbed afterwards.
set -euo pipefail
cd "$(dirname "$0")/.."

COMPOSE=(docker compose --env-file .env -f deploy/docker-compose.yml)
OUT=testbed/.env
: > "$OUT"
chmod 600 "$OUT"

enroll() {  # hostname role VAR
  local host=$1 role=$2 var=$3 token
  if "${COMPOSE[@]}" exec -T backend python -m app.cli servers list | awk 'NR>1{print $1}' | grep -qx "$host"; then
    token=$("${COMPOSE[@]}" exec -T backend python -m app.cli servers rotate-token --hostname "$host" --quiet)
    echo "rotated token: $host" >&2
  else
    token=$("${COMPOSE[@]}" exec -T backend python -m app.cli servers add --hostname "$host" --role "$role" --quiet)
    echo "enrolled: $host" >&2
  fi
  [ -n "$token" ] || { echo "empty token for $host" >&2; exit 1; }
  echo "$var=$token" >> "$OUT"
}

enroll web-01 web WEB_01_TOKEN
enroll db-01 db DB_01_TOKEN
enroll file-01 file FILE_01_TOKEN
echo "tokens written to $OUT (gitignored)" >&2
