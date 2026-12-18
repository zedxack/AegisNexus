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
# Usage: scripts/restore-test.sh [<set directory> | <id>]   (default: the newest VALID set of
#        BACKUP_DATABASE, or of the only database in BACKUP_DIR; several databases need BACKUP_DATABASE)
# Env: RESTORE_TEST_MEMORY (default 768m), RESTORE_TEST_CPUS (2), RESTORE_TEST_TIMEOUT (180 s).
# Exit: 0 all checks passed, 1 a check or step failed, 2 usage / invalid setting / several databases
#       without a choice, 3 no backup, 4 legacy or did not verify (nothing created).
#       (These are the script's codes; `make restore-test` turns every non-zero code into 2.)
# shellcheck disable=SC2016
set -euo pipefail
CALLER_PWD="$PWD"
cd "$(dirname "$0")/.."
PROG=restore-test
# shellcheck source=scripts/backup-lib.sh
. scripts/backup-lib.sh

BOOT=aegis_restore_bootstrap
MEM="${RESTORE_TEST_MEMORY:-768m}"; CPUS="${RESTORE_TEST_CPUS:-2}"
TIMEOUT="$(int_setting RESTORE_TEST_TIMEOUT 180 10 86400)"
[[ "$MEM" =~ ^[0-9]+[kmg]$ ]] || fail "RESTORE_TEST_MEMORY must look like 768m" 2
[[ "$CPUS" =~ ^[0-9]+(\.[0-9]+)?$ ]] || fail "RESTORE_TEST_CPUS must be a number" 2
DIR="$(backup_dir)"
[ $# -le 1 ] || fail "usage: scripts/restore-test.sh [<set directory> | <id>]" 2
[ -z "${BACKUP_DATABASE:-}" ] || [[ "$BACKUP_DATABASE" =~ $IDENT_RE ]] || fail "BACKUP_DATABASE is not a plain identifier" 2
# The restored table data is compared inside BACKUP_DIR (.restore-work.*): it must be a safe directory.
[ -e "$DIR" ] || [ -L "$DIR" ] || fail "BACKUP_DIR $DIR does not exist (no backup)" 3
check_root "$DIR" || fail "unsafe backup directory: $CHECK_REASON" 1
arg="$(caller_path "${1:-}")"
if [ -z "$arg" ]; then
  entries="$(list_entries "$DIR")" || fail "cannot list $DIR" 1
  want="$(select_database "$entries")" || exit $?
  set=""
  while read -r key kind path; do
    [ "$kind" = set ] || continue
    rc=0; check_set "$path" "$key" || rc=$?
    if [ "$rc" = 0 ] && { [ -z "$want" ] || [ "$CHECK_DB" = "$want" ]; }; then set="$path"; break; fi
  done <<<"$entries"
  [ -n "$set" ] || fail "no verified backup set${want:+ of database $want} in $DIR (run make backup)" 3
elif [ -L "${arg%/}" ] || [ -d "$arg" ]; then set="${arg%/}"
elif [ -f "$arg" ]; then fail "$arg is a legacy dump (no manifest): restore only verified sets" 4
elif [[ "$arg" =~ $SET_ID_RE ]] && { [ -e "$DIR/aegis-$arg" ] || [ -L "$DIR/aegis-$arg" ]; }; then set="$DIR/aegis-$arg"
else fail "no such backup: $arg" 3
fi
id="${set##*/}"; id="${id#aegis-}"
m="$set/MANIFEST"

t_all=$(date +%s.%N)
elapsed() { awk -v a="$(date +%s.%N)" -v b="$1" 'BEGIN{printf "%.1f", a-b}'; }
# 1. Verify BEFORE anything is created (checksums, manifest, the dump's table of contents).
scripts/backup-verify.sh "$set" || fail "the backup did not verify: nothing restored" 4
db="$(manifest_get "$m" database)" || fail "cannot read the manifest" 1
echo "restore-test: set $set (database $db)"
roles="$(manifest_get "$m" service_roles)" && assistant="$(manifest_get "$m" assistant_role)" || fail "cannot read the manifest" 1
valid_service_roles "$roles" "$assistant" \
  || fail "invalid service_roles in the manifest (must be aegis_backend, aegis_analyzer, aegis_responder and assistant_role, each once)" 1
globals="$set/aegis-globals-$id.sql"
dump="$set/aegis-$id.dump"
[ "$db" != "$BOOT" ] && [ "$db" != postgres ] && [[ "$db" != template* ]] || fail "database name $db clashes with the restore cluster" 1
grep -qE "^CREATE ROLE \"?$BOOT\"?;" "$globals" && fail "the globals file defines $BOOT: bootstrap conflict" 1
image="$(resolve_image "$m")" || fail "no PostgreSQL image" 1
if [ "$image" = "$(manifest_get "$m" postgres_image)" ]; then image_note="image ${image:7:12} = the backup's"
else image_note="image ${image:7:12} DIFFERS from the backup's $(manifest_get "$m" postgres_image | cut -c8-19) (same major version)"; fi
# Leftovers of a run killed with SIGKILL (no trap ran) are reported, never removed here: another
# restore test may be running. Remove them with: docker rm -f -v <name>; docker volume rm <name>.
left="$(docker ps -aq --filter label=aegis.restore-test=1 | wc -l) container(s), $(docker volume ls -q --filter label=aegis.restore-test=1 | wc -l) volume(s)"
[ "$left" = "0 container(s), 0 volume(s)" ] || echo "restore-test: WARNING earlier restore-test resources exist ($left, label aegis.restore-test=1)" >&2

owner="$(od -An -N16 -tx1 /dev/urandom | tr -d ' \n')"
[[ "$owner" =~ ^[0-9a-f]{32}$ ]] || fail "could not allocate a restore resource name" 1
run="aegis-restore-${id}-$owner"
container=""; work=""; volume_owned=0
owns_volume() {
  local label
  label="$(docker volume inspect --format '{{index .Labels "aegis.restore-test.owner"}}' "$run" 2>/dev/null)" &&
    [ "$label" = "$owner" ]
}
cleanup() {
  local rc=$? left="" t_clean
  t_clean=$(date +%s.%N)
  if [ -n "$work" ] && ! rm -rf -- "$work"; then left="work directory "; fi
  if [ -n "$container" ]; then
    docker rm -f -v "$container" >/dev/null 2>&1 || left="${left}container "
  fi
  if owns_volume; then
    docker volume rm "$run" >/dev/null 2>&1 || left="${left}volume"
  elif [ "$volume_owned" = 1 ]; then
    left="${left}volume ownership could not be confirmed"
  fi
  if [ -n "$left" ]; then echo "restore-test: CLEANUP FAILED: $left ($run)" >&2; rc=1
  elif [ "$volume_owned" = 1 ]; then echo "restore-test: removed container and volume $run (cleanup $(elapsed "$t_clean") s)"; fi
  exit "$rc"
}
trap cleanup EXIT
trap 'exit 130' INT
trap 'exit 143' TERM

docker volume create --label aegis.restore-test=1 --label "aegis.restore-test.owner=$owner" "$run" >/dev/null 2>&1 \
  || fail "could not create the restore volume" 1
owns_volume || fail "could not confirm ownership of the restore volume" 1
volume_owned=1
pw="$(od -An -N24 -tx1 /dev/urandom | tr -d ' \n')"   # throwaway, never printed or stored
container="$(POSTGRES_PASSWORD="$pw" docker create --name "$run" --label aegis.restore-test=1 --pull never \
  --network none --read-only --tmpfs /tmp --tmpfs /var/run/postgresql:uid=999,gid=999,mode=1777 \
  --user 999:999 --cap-drop ALL --security-opt no-new-privileges \
  --memory "$MEM" --memory-swap "$MEM" --cpus "$CPUS" --pids-limit 256 \
  -e POSTGRES_USER="$BOOT" -e POSTGRES_DB="$BOOT" -e POSTGRES_PASSWORD \
  -v "$run":/var/lib/postgresql "$image" 2>/dev/null)" || { unset pw; fail "could not create the restore container" 1; }
unset pw
docker start "$container" >/dev/null 2>&1 || fail "could not start the restore container" 1

# Ready = init finished (PID 1 is postgres itself, not the entrypoint's temporary server) + accepting.
deadline=$(( $(date +%s) + TIMEOUT ))
until docker exec "$container" sh -c '[ "$(tr "\0" " " </proc/1/cmdline | cut -d" " -f1)" = postgres ] && pg_isready -q' 2>/dev/null; do
  [ "$(docker inspect -f '{{.State.Running}}' "$container")" = true ] || fail "the restore container stopped during start-up" 1
  [ "$(date +%s)" -lt "$deadline" ] || fail "the restore container was not ready within ${TIMEOUT} s" 1
  sleep 1
done
tz="$(manifest_get "$m" timezone)"
[[ "$tz" =~ ^[A-Za-z0-9_/+-]+$ ]] || fail "invalid timezone in manifest" 1
# x/q never read stdin (they run inside read loops: `docker exec -i` would swallow the loop's input);
# xi/qi feed stdin (SQL scripts, the dump).
PGOPTS="-c timezone=$tz -c datestyle=ISO -c intervalstyle=postgres -c extra_float_digits=3"
x() { docker exec -e PGOPTIONS="$PGOPTS" "$container" "$@" < /dev/null; }
xi() { docker exec -i -e PGOPTIONS="$PGOPTS" "$container" "$@" 2>/dev/null; }
q() { x psql -X -q -U "$BOOT" -d "$db" -At -v ON_ERROR_STOP=1 "$@"; }
qi() { xi psql -X -q -U "$BOOT" -d "$db" -At -v ON_ERROR_STOP=1 "$@"; }
# What the container really got (evidence of the isolation, printed and checked by the tests).
iso="$(docker inspect -f 'network={{.HostConfig.NetworkMode}} ports={{len .HostConfig.PortBindings}} readonly_root={{.HostConfig.ReadonlyRootfs}} memory={{.HostConfig.Memory}} pids={{.HostConfig.PidsLimit}} caps_dropped={{join .HostConfig.CapDrop ","}} mounts={{range .Mounts}}{{.Type}}:{{.Name}} {{end}}' "$container")"
echo "restore-test: isolation $iso"
[[ "$iso" == "network=none ports=0 readonly_root=true "* ]] && [[ "$iso" == *"mounts=volume:$run " ]] \
  || fail "the restore container is not isolated as required" 1

# 2. Restore: roles first (strict), then the database with its own CREATE DATABASE + database ACL.
t_restore=$(date +%s.%N)
xi psql -X -q -U "$BOOT" -d postgres -v ON_ERROR_STOP=1 -f - < "$globals" >/dev/null \
  || fail "restoring the globals (roles) failed" 1
xi pg_restore -U "$BOOT" -d postgres --create --exit-on-error < "$dump" >/dev/null \
  || fail "pg_restore failed" 1
restore_s=$(elapsed "$t_restore")

# 3. Checks. Each failure is collected; the test fails if there is any.
t_checks=$(date +%s.%N)
failures=0
report() { # ok name detail
  if [ "$1" = t ]; then printf '  PASS %s\n' "$2"; else printf '  FAIL %s %s\n' "$2" "${3:+($3)}"; failures=$((failures + 1)); fi
}
echo "restore-test: checks on $db restored from $id"

rev="$(q -c "SELECT string_agg(version_num, ',') FROM alembic_version" 2>/dev/null)" \
  || fail "reading the restored Alembic revision failed" 1
[ "$rev" = "$(manifest_get "$m" alembic_revision)" ] && ok=t || ok=f
report "$ok" "alembic revision = manifest ($rev)"

# Plain table data lands here: inside BACKUP_DIR (700), next to the backups it comes from, not in /tmp.
work="$(mktemp -d "$DIR/.restore-work.XXXXXX")"
# Column lists: never the text of tables.tsv in SQL. The restored catalog gives every table's
# columns as pg_dump writes them (non-dropped, non-generated, attnum order, quote_ident), and
# tables.tsv must say exactly the same; COPY then uses the catalog's quoted names.
SYS="n.nspname NOT IN ('pg_catalog', 'information_schema') AND n.nspname !~ '^pg_toast'"
q -F $'\t' -c "SELECT n.nspname || '.' || c.relname, format('%I.%I', n.nspname, c.relname),
    string_agg(quote_ident(a.attname), ', ' ORDER BY a.attnum)
  FROM pg_class c JOIN pg_namespace n ON n.oid = c.relnamespace
  JOIN pg_attribute a ON a.attrelid = c.oid AND a.attnum > 0 AND NOT a.attisdropped AND a.attgenerated = ''
  WHERE c.relkind = 'r' AND $SYS GROUP BY 1, 2" > "$work/catalog" 2>/dev/null || fail "reading the restored catalog failed" 1
declare -A cat_q=() cat_c=()
while IFS=$'\t' read -r raw quoted cols; do cat_q["$raw"]="$quoted"; cat_c["$raw"]="$cols"; done < "$work/catalog"
mark="@@AEGIS-RESTORE-$(od -An -N8 -tx1 /dev/urandom | tr -d ' \n')"
i=0; bad_cols=""; listed=$'\n'; : > "$work/copy.sql"
while IFS=$'\t' read -r kind name _ _ cols; do
  i=$((i + 1)); [ "$kind" = table ] || continue
  listed="$listed$name"$'\n'
  if [ -z "${cat_q[$name]+x}" ]; then bad_cols="$bad_cols $name(not in the restored catalog)"; continue; fi
  if [ "${cat_c[$name]}" != "$cols" ]; then bad_cols="$bad_cols $name(columns differ)"; continue; fi
  printf '\\echo %s %d\nCOPY %s (%s) TO STDOUT;\n' "$mark" "$i" "${cat_q[$name]}" "${cat_c[$name]}" >> "$work/copy.sql"
done < "$set/tables.tsv"
for raw in "${!cat_q[@]}"; do
  [[ "$listed" == *$'\n'"$raw"$'\n'* ]] || bad_cols="$bad_cols ${raw:0:60}(restored, not in tables.tsv)"
done
[ -z "$bad_cols" ] && ok=t || ok=f
report "$ok" "tables and column lists of tables.tsv = restored catalog (${#cat_q[@]} tables)" "${bad_cols# }"
# Data: one session prints every table's COPY data between unique markers.
printf '\\echo %s END\n' "$mark" >> "$work/copy.sql"
qi -f - < "$work/copy.sql" | awk -v mk="$mark" -v out="$work" '
  index($0, mk " ") == 1 { if (f) close(f); n = substr($0, length(mk) + 2); f = (n == "END") ? "" : out "/" n ".data"; if (f) printf "" > f; next }
  f { print > f }' || fail "reading the restored tables failed" 1
bad_tables=""; i=0
while IFS=$'\t' read -r kind name a b _; do
  i=$((i + 1)); [ "$kind" = table ] || continue
  f="$work/$i.data"
  if [ ! -f "$f" ]; then bad_tables="$bad_tables $name(missing)"; continue; fi
  rows=$(wc -l < "$f"); sum=$(LC_ALL=C sort -T "$work" "$f" | sha256sum | cut -c1-64)
  [ "$rows" = "$a" ] && [ "$sum" = "$b" ] || bad_tables="$bad_tables $name(rows $rows/$a)"
done < "$set/tables.tsv"
[ -z "$bad_tables" ] && ok=t || ok=f
report "$ok" "data of $(manifest_get "$m" table_count) tables ($(manifest_get "$m" row_count) rows) = tables.tsv (rows + SHA-256)" "${bad_tables# }"

# Sequences: the restored catalog's own list (independent of tables.tsv) must be the list of
# tables.tsv, and every value must match. tables.tsv names are plain identifiers (check_set).
q -c "SELECT n.nspname || '.' || c.relname FROM pg_class c JOIN pg_namespace n ON n.oid = c.relnamespace
  WHERE c.relkind = 'S' AND $SYS" 2>/dev/null | LC_ALL=C sort > "$work/catalog-sequences" || fail "reading the restored sequences failed" 1
awk -F'\t' '$1 == "sequence" {print $2}' "$set/tables.tsv" | LC_ALL=C sort > "$work/tsv-sequences"
diff_rc=0
sequence_diff="$(diff "$work/tsv-sequences" "$work/catalog-sequences" 2>/dev/null)" || diff_rc=$?
[ "$diff_rc" -le 1 ] || fail "comparing the restored sequence list failed" 1
bad_seq="$(awk '/^</ {printf " %s(only in tables.tsv)", $2} /^>/ {printf " %s(restored, not in tables.tsv)", $2}' <<<"$sequence_diff")"
while IFS=$'\t' read -r kind name val called; do
  [ "$kind" = sequence ] || continue
  got="$(q -c "SELECT last_value || ' ' || is_called FROM $name" 2>/dev/null)" || got="error"
  [ "$got" = "$val $called" ] || bad_seq="$bad_seq $name"
done < "$set/tables.tsv"
[ -z "$bad_seq" ] && ok=t || ok=f
report "$ok" "$(wc -l < "$work/catalog-sequences") restored sequence(s) = the $(manifest_get "$m" sequence_count) of tables.tsv, every value equal" "${bad_seq# }"

qi -v exclude_role="$BOOT" -f - < scripts/sql/backup-fingerprint.sql | LC_ALL=C sort > "$work/fp"
if cmp -s "$work/fp" "$set/privileges.txt"; then ok=t; detail=""
else
  ok=f; diff "$set/privileges.txt" "$work/fp" | grep -E '^[<>]' > "$work/fp.diff" || true
  detail="$(wc -l < "$work/fp.diff") differing lines (< backup, > restored); first: $(head -3 "$work/fp.diff" | tr '\n' ' ')"
fi
report "$ok" "ownership, table/column/database ACLs, roles (LOGIN/NOLOGIN, attributes), functions, triggers = source fingerprint ($(wc -l < "$set/privileges.txt") facts)" "$detail"

qi -v service_roles="{$roles}" -v assistant_role="$assistant" -f - < scripts/sql/restore-checks.sql > "$work/checks" \
  || fail "the security checks could not run" 1
while IFS='|' read -r name ok detail; do
  report "$ok" "$name" "$detail"
done < "$work/checks"
# A check that printed no row (e.g. a WHERE that matched nothing) or printed twice must not pass.
check_rows_complete "$work/checks" && ok=t || ok=f
report "$ok" "all ${#RESTORE_CHECK_NAMES[@]} mandatory security checks reported exactly once" "$CHECK_REASON"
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
echo "restore-test: database restore ${restore_s} s (globals + pg_restore only, NOT a service RTO), checks ${checks_s} s, whole test ${total_s} s before cleanup; set $(du -sb -- "$set" | cut -f1) bytes; $image_note; limits ${MEM}/${CPUS} CPU"
[ "$failures" = 0 ] || fail "FAILED: $failures check(s)" 1
echo "restore-test: OK"
