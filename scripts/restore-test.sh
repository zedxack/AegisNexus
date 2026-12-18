#!/usr/bin/env bash
# Isolated restore test (Stage 12a; redesigned Stage 12c, docs/backup.md "Isolated restore test").
# Restores a VERIFIED backup set into a disposable PostgreSQL that shares nothing with the live stack:
#   * the same PostgreSQL image as the backup (exact image id, never pulled), its own new volume,
#     --network none (no published port, no compose network), read-only root, no capabilities,
#     memory/CPU/pid limits; names aegis-restore-<id>-<random>, removed on success AND failure;
#   * the live database is never contacted (only `docker inspect` of the db container's image).
# Steps: backup-verify checks (before anything is created) -> globals (roles) with psql
# ON_ERROR_STOP -> pg_restore --create --exit-on-error (keeps owners, ACLs and the database-level
# ACL, which a restore into an existing database silently drops) -> checks:
#   alembic revision = manifest; every table's rows + data SHA-256 and every sequence = tables.tsv;
#   ownership/ACL/role fingerprint = privileges.txt (byte for byte); scripts/sql/restore-checks.sql;
#   each service role really cannot create a temporary table (0015).
# The bootstrap superuser of the disposable cluster is aegis_restore_bootstrap: the globals file
# creates the source's own superuser, so bootstrapping with that name would conflict.
# Usage: scripts/restore-test.sh [<set directory> | <id>]   (default: the newest VALID set)
# Env: RESTORE_TEST_MEMORY (default 768m), RESTORE_TEST_CPUS (2), RESTORE_TEST_TIMEOUT (180 s).
# Exit: 0 all checks passed, 1 a check or step failed, 2 usage, 3 no backup, 4 legacy/unverified.
# shellcheck disable=SC2016
set -euo pipefail
cd "$(dirname "$0")/.."
PROG=restore-test
# shellcheck source=scripts/backup-lib.sh
. scripts/backup-lib.sh

BOOT=aegis_restore_bootstrap
MEM="${RESTORE_TEST_MEMORY:-768m}"; CPUS="${RESTORE_TEST_CPUS:-2}"
TIMEOUT="$(int_setting RESTORE_TEST_TIMEOUT 180 10)"
[[ "$MEM" =~ ^[0-9]+[kmg]$ ]] || fail "RESTORE_TEST_MEMORY must look like 768m" 2
[[ "$CPUS" =~ ^[0-9]+(\.[0-9]+)?$ ]] || fail "RESTORE_TEST_CPUS must be a number" 2
DIR="$(backup_dir)"
[ $# -le 1 ] || fail "usage: scripts/restore-test.sh [<set directory> | <id>]" 2
arg="${1:-}"
if [ -z "$arg" ]; then
  set=""
  while read -r key kind path; do
    [ "$kind" = set ] && check_set "$path" "$key" 2>/dev/null && { set="$path"; break; }
  done < <(list_entries "$DIR" 2>/dev/null)
  [ -n "$set" ] || fail "no verified backup set in $DIR (run make backup)" 3
elif [ -d "$arg" ]; then set="${arg%/}"
elif [ -f "$arg" ]; then fail "$arg is a legacy dump (no manifest): restore only verified sets" 4
elif [ -d "$DIR/aegis-$arg" ]; then set="$DIR/aegis-$arg"
else fail "no such backup: $arg" 3
fi
id="${set##*/}"; id="${id#aegis-}"
m="$set/MANIFEST"

t_all=$(date +%s.%N)
elapsed() { awk -v a="$(date +%s.%N)" -v b="$1" 'BEGIN{printf "%.1f", a-b}'; }
# 1. Verify BEFORE anything is created (checksums, manifest, the dump's table of contents).
scripts/backup-verify.sh "$set" || fail "the backup did not verify: nothing restored" 4
db="$(manifest_get "$m" database)"
globals="$set/aegis-globals-$id.sql"
dump="$set/aegis-$id.dump"
[ "$db" != "$BOOT" ] && [ "$db" != postgres ] && [[ "$db" != template* ]] || fail "database name $db clashes with the restore cluster" 1
grep -qE "^CREATE ROLE \"?$BOOT\"?;" "$globals" && fail "the globals file defines $BOOT: bootstrap conflict" 1
image="$(resolve_image "$m")" || fail "no PostgreSQL image" 1

run="aegis-restore-${id}-$(od -An -N3 -tx1 /dev/urandom | tr -d ' \n')"
created_volume=0; created_container=0; work=""
cleanup() {
  local rc=$? left=""
  [ -z "$work" ] || rm -rf -- "$work"
  [ "$created_container" = 1 ] && docker rm -f -v "$run" >/dev/null 2>&1 || true
  [ "$created_volume" = 1 ] && docker volume rm "$run" >/dev/null 2>&1 || true
  docker container inspect "$run" >/dev/null 2>&1 && left="container "
  docker volume inspect "$run" >/dev/null 2>&1 && left="${left}volume"
  if [ -n "$left" ]; then echo "restore-test: CLEANUP FAILED, still present: $left $run" >&2; rc=1
  elif [ "$created_volume" = 1 ]; then echo "restore-test: removed container and volume $run"; fi
  exit "$rc"
}
trap cleanup EXIT
trap 'exit 130' INT
trap 'exit 143' TERM

docker volume create --label aegis.restore-test=1 "$run" >/dev/null; created_volume=1
pw="$(od -An -N24 -tx1 /dev/urandom | tr -d ' \n')"   # throwaway, never printed or stored
created_container=1
POSTGRES_PASSWORD="$pw" docker run -d --name "$run" --label aegis.restore-test=1 --pull never \
  --network none --read-only --tmpfs /tmp --tmpfs /var/run/postgresql:uid=999,gid=999,mode=1777 \
  --user 999:999 --cap-drop ALL --security-opt no-new-privileges \
  --memory "$MEM" --memory-swap "$MEM" --cpus "$CPUS" --pids-limit 256 \
  -e POSTGRES_USER="$BOOT" -e POSTGRES_DB="$BOOT" -e POSTGRES_PASSWORD \
  -v "$run":/var/lib/postgresql "$image" >/dev/null
unset pw

# Ready = init finished (PID 1 is postgres itself, not the entrypoint's temporary server) + accepting.
deadline=$(( $(date +%s) + TIMEOUT ))
until docker exec "$run" sh -c '[ "$(tr "\0" " " </proc/1/cmdline | cut -d" " -f1)" = postgres ] && pg_isready -q' 2>/dev/null; do
  [ "$(docker inspect -f '{{.State.Running}}' "$run")" = true ] || fail "the restore container stopped during start-up" 1
  [ "$(date +%s)" -lt "$deadline" ] || fail "the restore container was not ready within ${TIMEOUT} s" 1
  sleep 1
done
tz="$(manifest_get "$m" timezone)"
[[ "$tz" =~ ^[A-Za-z0-9_/+-]+$ ]] || fail "invalid timezone in manifest" 1
x() { docker exec -i -e PGOPTIONS="-c timezone=$tz -c datestyle=ISO -c intervalstyle=postgres -c extra_float_digits=3" "$run" "$@"; }
q() { x psql -X -q -U "$BOOT" -d "$db" -At -v ON_ERROR_STOP=1 "$@"; }

# 2. Restore: roles first (strict), then the database with its own CREATE DATABASE + database ACL.
t_restore=$(date +%s.%N)
x psql -X -q -U "$BOOT" -d postgres -v ON_ERROR_STOP=1 -f - < "$globals" >/dev/null \
  || fail "restoring the globals (roles) failed" 1
x pg_restore -U "$BOOT" -d postgres --create --exit-on-error < "$dump" \
  || fail "pg_restore failed" 1
restore_s=$(elapsed "$t_restore")

# 3. Checks. Each failure is collected; the test fails if there is any.
t_checks=$(date +%s.%N)
failures=0
report() { # ok name detail
  if [ "$1" = t ]; then printf '  PASS %s\n' "$2"; else printf '  FAIL %s %s\n' "$2" "${3:+($3)}"; failures=$((failures + 1)); fi
}
echo "restore-test: checks on $db restored from $id"

rev="$(q -c "SELECT string_agg(version_num, ',') FROM alembic_version")"
[ "$rev" = "$(manifest_get "$m" alembic_revision)" ] && ok=t || ok=f
report "$ok" "alembic revision = manifest ($rev)"

work="$(mktemp -d)"
# Data: one session prints every table's COPY data between unique markers.
mark="@@AEGIS-RESTORE-$(od -An -N8 -tx1 /dev/urandom | tr -d ' \n')"
awk -F'\t' -v mk="$mark" '$1 == "table" { printf "\\echo %s %d\nCOPY %s (%s) TO STDOUT;\n", mk, NR, $2, $5 }
  END { printf "\\echo %s END\n", mk }' "$set/tables.tsv" > "$work/copy.sql"
q -f - < "$work/copy.sql" | awk -v mk="$mark" -v out="$work" '
  index($0, mk " ") == 1 { if (f) close(f); n = substr($0, length(mk) + 2); f = (n == "END") ? "" : out "/" n ".data"; if (f) printf "" > f; next }
  f { print > f }' || fail "reading the restored tables failed" 1
bad_tables=""
while IFS=$'\t' read -r kind name a b _; do
  [ "$kind" = table ] || continue
  nr=$(awk -F'\t' -v t="$name" '$1 == "table" && $2 == t {print NR}' "$set/tables.tsv")
  f="$work/$nr.data"
  if [ ! -f "$f" ]; then bad_tables="$bad_tables $name(missing)"; continue; fi
  rows=$(wc -l < "$f"); sum=$(LC_ALL=C sort "$f" | sha256sum | cut -c1-64)
  [ "$rows" = "$a" ] && [ "$sum" = "$b" ] || bad_tables="$bad_tables $name(rows $rows/$a)"
done < "$set/tables.tsv"
[ -z "$bad_tables" ] && ok=t || ok=f
report "$ok" "data of $(manifest_get "$m" table_count) tables ($(manifest_get "$m" row_count) rows) = tables.tsv (rows + SHA-256)" "${bad_tables# }"

bad_seq=""
while IFS=$'\t' read -r kind name val called; do
  [ "$kind" = sequence ] || continue
  got="$(q -c "SELECT last_value || ' ' || is_called FROM $name")"
  [ "$got" = "$val $called" ] || bad_seq="$bad_seq $name"
done < "$set/tables.tsv"
[ -z "$bad_seq" ] && ok=t || ok=f
report "$ok" "$(manifest_get "$m" sequence_count) sequence value(s) = tables.tsv" "${bad_seq# }"

q -v exclude_role="$BOOT" -f - < scripts/sql/backup-fingerprint.sql | LC_ALL=C sort > "$work/fp"
if cmp -s "$work/fp" "$set/privileges.txt"; then ok=t; detail=""
else
  ok=f; diff "$set/privileges.txt" "$work/fp" | grep -E '^[<>]' > "$work/fp.diff" || true
  detail="$(wc -l < "$work/fp.diff") differing lines (< backup, > restored); first: $(head -3 "$work/fp.diff" | tr '\n' ' ')"
fi
report "$ok" "ownership, table/column/database ACLs, roles (LOGIN/NOLOGIN, attributes), functions, triggers = source fingerprint ($(wc -l < "$set/privileges.txt") facts)" "$detail"

roles="$(manifest_get "$m" service_roles)"; assistant="$(manifest_get "$m" assistant_role)"
[[ "$roles" =~ ^[a-z_0-9]+(,[a-z_0-9]+){3}$ ]] && [[ "$assistant" =~ $IDENT_RE ]] || fail "invalid service_roles in manifest" 1
q -v service_roles="{$roles}" -v assistant_role="$assistant" -f - < scripts/sql/restore-checks.sql > "$work/checks" \
  || fail "the security checks could not run" 1
while IFS='|' read -r name ok detail; do
  report "$ok" "$name" "$detail"
done < "$work/checks"
# 0015, functionally: a fresh session per role (the temp-namespace check runs once per session).
bad_temp=""
for r in ${roles//,/ }; do
  if out="$(q -c "SET ROLE $r; CREATE TEMP TABLE restore_probe (i int);" 2>&1)"; then bad_temp="$bad_temp $r"
  elif ! grep -q "permission denied to create temporary tables" <<<"$out"; then bad_temp="$bad_temp $r(unexpected error)"; fi
done
[ -z "$bad_temp" ] && ok=t || ok=f
report "$ok" "0015: no service role can create a temporary table (functional)" "${bad_temp# }"
checks_s=$(elapsed "$t_checks")

total_s=$(elapsed "$t_all")
echo "restore-test: database restore ${restore_s} s (globals + pg_restore only, NOT a service RTO), checks ${checks_s} s, whole test ${total_s} s; set $(du -sb -- "$set" | cut -f1) bytes; image ${image:7:12}; limits ${MEM}/${CPUS} CPU"
[ "$failures" = 0 ] || fail "FAILED: $failures check(s)" 1
echo "restore-test: OK"
