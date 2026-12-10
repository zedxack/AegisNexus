#!/usr/bin/env bash
# Backup of the compose PostgreSQL (Stage 12a): custom-format dump + globals (roles), mode 600,
# dated, retention in days. Usage: scripts/backup.sh   (BACKUP_DIR, BACKUP_KEEP_DAYS from env/.env)
# Nothing is printed that comes from the database; the files hold password hashes: keep them private.
# The single-quoted snippets run INSIDE the db container, where $POSTGRES_USER etc. are expanded.
# shellcheck disable=SC2016,SC1091,SC2012
set -euo pipefail
cd "$(dirname "$0")/.."
# .env is compose dotenv syntax, not shell: read only the two keys we need, never `source` it.
envval() { [ -f .env ] && grep -E "^$1=" .env | tail -1 | cut -d= -f2- | sed -e 's/^["\x27]//' -e 's/["\x27]$//' || true; }
DIR="${BACKUP_DIR:-$(envval BACKUP_DIR)}"; DIR="${DIR:-backups}"
KEEP="${BACKUP_KEEP_DAYS:-$(envval BACKUP_KEEP_DAYS)}"; KEEP="${KEEP:-14}"
case "$KEEP" in ''|*[!0-9]*|0) echo "BACKUP_KEEP_DAYS must be a whole number >= 1" >&2; exit 2;; esac
COMPOSE=(docker compose --env-file .env -f deploy/docker-compose.yml)

umask 077
mkdir -p "$DIR"; chmod 700 "$DIR"
stamp="$(date -u +%Y%m%dT%H%M%SZ)"
dump="$DIR/aegis-$stamp.dump"
globals="$DIR/aegis-globals-$stamp.sql"
start=$(date +%s)

# Written to a temp name first: a failed dump must never look like a backup.
trap 'rm -f "$dump.part" "$globals.part"' EXIT
"${COMPOSE[@]}" exec -T db sh -c 'pg_dump -Fc -U "$POSTGRES_USER" -d "$POSTGRES_DB"' > "$dump.part"
"${COMPOSE[@]}" exec -T db sh -c 'pg_dumpall --globals-only -U "$POSTGRES_USER"' > "$globals.part"
[ -s "$dump.part" ] || { echo "backup: empty dump" >&2; exit 1; }
# The dump must be readable by pg_restore (catches truncation) before it is kept.
n=$("${COMPOSE[@]}" exec -T db pg_restore --list < "$dump.part" | grep -c 'TABLE ' || true)
[ "$n" -gt 0 ] || { echo "backup: the dump lists no tables" >&2; exit 1; }
mv "$dump.part" "$dump"; mv "$globals.part" "$globals"
chmod 600 "$dump" "$globals"

# Retention: only our own files, by age.
find "$DIR" -maxdepth 1 -type f \( -name 'aegis-*.dump' -o -name 'aegis-globals-*.sql' \) \
  -mtime "+$KEEP" -delete

echo "backup: $dump ($(stat -c %s "$dump") bytes, $n table entries, $(( $(date +%s) - start )) s), keep ${KEEP} days"
