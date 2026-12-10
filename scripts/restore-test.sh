#!/usr/bin/env bash
# Restore test (Stage 12a): restores a dump into a THROWAWAY database on the same server (never over
# the live one), compares it with the live database, measures the restore time (RTO) and drops the
# temporary database. Usage: scripts/restore-test.sh [dump-file]   (default: newest in BACKUP_DIR)
# The single-quoted snippets run INSIDE the db container, where $POSTGRES_USER etc. are expanded.
# shellcheck disable=SC2016,SC1091,SC2012
set -euo pipefail
cd "$(dirname "$0")/.."
envval() { [ -f .env ] && grep -E "^$1=" .env | tail -1 | cut -d= -f2- | sed -e 's/^["\x27]//' -e 's/["\x27]$//' || true; }
DIR="${BACKUP_DIR:-$(envval BACKUP_DIR)}"; DIR="${DIR:-backups}"
dump="${1:-$(ls -1t "$DIR"/aegis-2*.dump 2>/dev/null | head -1 || true)}"
[ -n "$dump" ] && [ -f "$dump" ] || { echo "restore-test: no dump found (run make backup)" >&2; exit 1; }
COMPOSE=(docker compose --env-file .env -f deploy/docker-compose.yml)
tmpdb="aegis_restore_test_$(date -u +%Y%m%d%H%M%S)"
psql_db() { local d="$1"; shift; "${COMPOSE[@]}" exec -T db sh -c 'd="$1"; shift; psql -U "$POSTGRES_USER" -d "$d" -At -v ON_ERROR_STOP=1 "$@"' _ "$d" "$@"; }
live="$("${COMPOSE[@]}" exec -T db sh -c 'printf %s "$POSTGRES_DB"')"
cleanup() { "${COMPOSE[@]}" exec -T db sh -c 'dropdb -U "$POSTGRES_USER" --if-exists "$1"' _ "$tmpdb" >/dev/null 2>&1 || true; }
work="$(mktemp -d)"
trap 'rm -rf "$work"; cleanup' EXIT

"${COMPOSE[@]}" exec -T db sh -c 'createdb -U "$POSTGRES_USER" "$1"' _ "$tmpdb"
t0=$(date +%s.%N)
# Roles are global: on this server aegis_assistant already exists, so the grants in the dump apply.
"${COMPOSE[@]}" exec -T db sh -c 'pg_restore -U "$POSTGRES_USER" -d "$1" --no-owner --exit-on-error' _ "$tmpdb" < "$dump"
rto=$(awk -v a="$(date +%s.%N)" -v b="$t0" 'BEGIN{printf "%.1f", a-b}')

counts() { # name<TAB>rows for every ordinary/partitioned parent table in public, sorted
  psql_db "$1" <<'SQL' | sort
SELECT format('%I', c.relname) || E'\t' || (xpath('/row/c/text()', query_to_xml(format('SELECT count(*) AS c FROM public.%I', c.relname), false, true, '')))[1]::text
FROM pg_class c JOIN pg_namespace n ON n.oid = c.relnamespace
WHERE n.nspname = 'public' AND c.relkind IN ('r','p') AND NOT c.relispartition;
SQL
}
counts "$tmpdb" > "$work/r"; counts "$live" > "$work/l"
tables_r=$(wc -l < "$work/r"); tables_l=$(wc -l < "$work/l")
rows_r=$(awk -F'\t' '{s+=$2} END{print s+0}' "$work/r")
rows_l=$(awk -F'\t' '{s+=$2} END{print s+0}' "$work/l")
# A table missing on either side is a failure. A different row count is only a note: live tables grow after
# the dump, and retention/partition maintenance may have removed rows from live since.
bad=$(join -t $'\t' -a1 -a2 -e MISSING -o 0,1.2,2.2 "$work/r" "$work/l" \
  | awk -F'\t' '$2=="MISSING" || $3=="MISSING" {print $1": restored="$2" live="$3}')
shrunk=$(join -t $'\t' -o 0,1.2,2.2 "$work/r" "$work/l" | awk -F'\t' '$2+0>$3+0 {printf "%s(%s>%s) ", $1,$2,$3}')
last_r=$(psql_db "$tmpdb" -c "SELECT to_char(max(ts) AT TIME ZONE 'UTC','YYYY-MM-DD HH24:MI:SS') FROM metric_samples")
last_l=$(psql_db "$live" -c "SELECT to_char(max(ts) AT TIME ZONE 'UTC','YYYY-MM-DD HH24:MI:SS') FROM metric_samples")
ver=$(psql_db "$tmpdb" -c "SELECT version_num FROM alembic_version")
ver_l=$(psql_db "$live" -c "SELECT version_num FROM alembic_version")

echo "dump:            $dump ($(stat -c %s "$dump") bytes)"
echo "restore time:    ${rto} s (RTO of this machine for this size)"
echo "tables:          restored=$tables_r live=$tables_l"
echo "rows (sum):      restored=$rows_r live=$rows_l (live may differ: it kept collecting / retention ran)"
[ -z "$shrunk" ] || echo "note:            live has FEWER rows than the dump in: $shrunk"
echo "alembic:         restored=$ver live=$ver_l"
echo "last metric ts:  restored=$last_r live=$last_l (UTC)"
if [ -n "$bad" ] || [ "$tables_r" != "$tables_l" ] || [ "$ver" != "$ver_l" ] || { [ -z "$last_r" ] && [ -n "$last_l" ]; }; then
  echo "restore-test: FAILED"; [ -z "$bad" ] || echo "$bad"; exit 1
fi
echo "restore-test: OK (temporary database $tmpdb dropped)"
