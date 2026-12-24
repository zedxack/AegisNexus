#!/usr/bin/env bash
# Backup of the compose PostgreSQL (Stage 12a; integrity, manifest and retention safety Stage 12c).
# One backup = one directory BACKUP_DIR/aegis-<id>/ (docs/backup.md "Format"):
#   aegis-<id>.dump          pg_dump -Fc of the database (same format as before)
#   aegis-globals-<id>.sql   pg_dumpall --globals-only (roles, with password hashes)
#   tables.tsv               per table: rows + SHA-256 of its sorted COPY data, read back from the dump;
#                            per sequence: last value
#   privileges.txt           ownership / ACL / role fingerprint (scripts/sql/backup-fingerprint.sql)
#   MANIFEST                 id, time, git commit, PostgreSQL + alembic versions, sizes, SHA-256
# The set is built in BACKUP_DIR/.tmp-aegis-<id>/, verified, and only then renamed into place
# (one atomic rename): a failed or interrupted backup never looks like a backup.
# Usage: scripts/backup.sh   (BACKUP_DIR, BACKUP_KEEP_DAYS, BACKUP_KEEP_MIN from env/.env;
#        BACKUP_DATABASE overrides the database, default the db container's POSTGRES_DB; another
#        database than that needs its own BACKUP_DIR)
# Exit (the script itself; `make backup` turns every failure into 2, docs/backup.md):
#   0 published and retention done; 1 failed, nothing published; 2 invalid setting or unsafe
#   destination, nothing done; 4 PUBLISHED, but retention was aborted or incomplete; 75 another
#   backup holds the lock; 130 / 143 interrupted (SIGINT / SIGTERM), nothing published.
# No data, hash, SQL or raw tool error is printed (only counts, sizes, steps and catalog names such
# as a table name); the files hold password hashes: keep them private.
# The single-quoted snippets run INSIDE the db container, where $POSTGRES_USER is expanded.
# shellcheck disable=SC2016
set -euo pipefail
cd "$(dirname "$0")/.."
PROG=backup
# shellcheck source=scripts/backup-lib.sh
. scripts/backup-lib.sh

DIR="$(backup_dir)"
KEEP="$(int_setting BACKUP_KEEP_DAYS 14 1 36500)"
KEEP_MIN="$(int_setting BACKUP_KEEP_MIN 3 1 1000)"
ASSISTANT_ROLE="${ASSISTANT_DB_USER:-$(envval ASSISTANT_DB_USER)}"; ASSISTANT_ROLE="${ASSISTANT_ROLE:-aegis_assistant}"
[[ "$ASSISTANT_ROLE" =~ $IDENT_RE ]] || fail "ASSISTANT_DB_USER is not a plain role name" 2
valid_service_roles "aegis_backend,aegis_analyzer,aegis_responder,$ASSISTANT_ROLE" "$ASSISTANT_ROLE" \
  || fail "ASSISTANT_DB_USER must differ from the three fixed service roles" 2
[ -z "${BACKUP_DATABASE:-}" ] || [[ "$BACKUP_DATABASE" =~ $IDENT_RE ]] || fail "BACKUP_DATABASE is not a plain identifier" 2
check_root "$DIR" || fail "unsafe backup directory: $CHECK_REASON" 2

# Each step's raw error output is discarded: it can quote SQL or values. Only the step is named.
step_fail() { fail "$1 failed (exit $2); nothing was published (the tool's own error output is not shown: it can contain SQL or data)" 1; }
default_db="$("${COMPOSE[@]}" exec -T db sh -c 'printf %s "$POSTGRES_DB"' 2>/dev/null </dev/null)" \
  || step_fail "database lookup (is the db container running?)" "$?"
[[ "$default_db" =~ $IDENT_RE ]] || fail "database lookup failed: POSTGRES_DB is not a plain identifier" 1
DB="${BACKUP_DATABASE:-$default_db}"
# Another database's sets must not land in (and be retained with) the stack's backup directory.
if [ "$DB" != "$default_db" ] && same_path "$DIR" "$(operational_dir)"; then
  fail "BACKUP_DATABASE=$DB is not the stack's database: give it its own BACKUP_DIR (refusing to write into $(operational_dir))" 2
fi

umask 077
if [ ! -e "$DIR" ]; then mkdir -p -- "$DIR" || fail "cannot create $DIR" 2; fi
check_root "$DIR" || fail "unsafe backup directory: $CHECK_REASON" 2
# One backup at a time per directory (also protects retention). The lock dies with the process. The
# lock file is opened for append: an existing file is never truncated, and a link is refused.
lock="$DIR/.backup.lock"
if [ -L "$lock" ] || { [ -e "$lock" ] && [ ! -f "$lock" ]; }; then fail "unsafe lock file $lock (a link or not a regular file)" 2; fi
exec 9>>"$lock"
rc=0; flock -n -E 75 9 || rc=$?
[ "$rc" = 0 ] || { [ "$rc" = 75 ] && fail "another backup is running in $DIR (lock held)" 75; fail "cannot lock $lock (flock exit $rc)" 1; }

# Leftovers of an interrupted run of ours (we hold the lock: nobody is writing them): exactly
# .tmp-aegis-<id>/ as a real directory of this user beside a .pid file with a process id. Anything
# else with a similar name is kept and reported (make backup-status lists it).
entries="$(list_entries "$DIR")" || fail "cannot list $DIR" 1
while read -r key kind path; do
  [ "$kind" = tmp ] || continue
  if tmp_leftover "$path"; then
    rm -rf -- "$path" && rm -f -- "$path.pid" || fail "cannot remove the leftover ${path##*/}" 1
    echo "backup: removed incomplete leftover ${path##*/}"
  else
    echo "backup: kept ${path##*/}: $CHECK_REASON (not removed automatically; check it and remove it by hand)" >&2
  fi
done <<<"$entries"

t0=$(date +%s.%N)
id="$(date -u +%Y%m%dT%H%M%SZ)-$(od -An -N3 -tx1 /dev/urandom | tr -d ' \n')"
tmp="$DIR/.tmp-aegis-$id"
final="$DIR/aegis-$id"
made_pid=0; made_tmp=0
for f in "$tmp" "$tmp.pid"; do
  if [ -e "$f" ] || [ -L "$f" ]; then fail "$f exists already" 1; fi
done
# Removes only what this run created. Each flag is raised BEFORE its path is created, because a signal
# can arrive between the creation and the next line; a refused creation lowers it again, so a path
# that is not ours stays. The names are free (checked above) and random, and we hold the lock.
cleanup_tmp() {
  if [ "$made_tmp" = 1 ]; then rm -rf -- "$tmp"; fi
  if [ "$made_pid" = 1 ]; then rm -f -- "$tmp.pid"; fi
}
trap cleanup_tmp EXIT
trap 'exit 130' INT
trap 'exit 143' TERM
# Beside the set, not in it: lets backup-status tell "running" from "interrupted" until the rename.
made_pid=1
(set -C; echo "$$" > "$tmp.pid") 2>/dev/null || { made_pid=0; fail "cannot create $tmp.pid" 1; }
made_tmp=1
mkdir -- "$tmp" || { made_tmp=0; fail "cannot create $tmp" 1; }
work="$tmp/.work"; mkdir -- "$work"

dump="$tmp/aegis-$id.dump"
globals="$tmp/aegis-globals-$id.sql"
psql_src() { "${COMPOSE[@]}" exec -T db sh -c 'd="$1"; shift; psql -X -q -U "$POSTGRES_USER" -d "$d" -At -v ON_ERROR_STOP=1 "$@"' _ "$DB" "$@"; }
fingerprint() { psql_src -v exclude_role= -f - < scripts/sql/backup-fingerprint.sql | LC_ALL=C sort; }
step() { # name command... (stdout is the caller's)
  local name="$1" rc=0; shift
  "$@" 2>/dev/null || rc=$?
  [ "$rc" = 0 ] || step_fail "$name" "$rc"
}

psql_src -c 'SELECT 1' >/dev/null 2>&1 </dev/null \
  || fail "cannot connect to database $DB (it does not exist, or the db container is not ready); nothing was published" 1
step "privilege fingerprint" fingerprint > "$work/fp-before"
step "pg_dump" "${COMPOSE[@]}" exec -T db sh -c 'pg_dump -Fc -U "$POSTGRES_USER" -d "$1"' _ "$DB" > "$dump" </dev/null
step "pg_dumpall --globals-only" "${COMPOSE[@]}" exec -T db sh -c 'pg_dumpall --globals-only -U "$POSTGRES_USER"' > "$globals" </dev/null
step "privilege fingerprint (after the dump)" fingerprint > "$tmp/privileges.txt"
dump_s=$(awk -v a="$(date +%s.%N)" -v b="$t0" 'BEGIN{printf "%.1f", a-b}')
# The fingerprint is read next to the dump, not in its snapshot: if a privilege, table or partition
# changed meanwhile, the pair would not describe one state. Refuse; the next run will be consistent.
cmp -s "$work/fp-before" "$tmp/privileges.txt" \
  || fail "the schema or privileges changed during the backup (e.g. a migration or partition maintenance); run it again"
[ -s "$dump" ] || fail "empty dump"
[ -s "$tmp/privileges.txt" ] || fail "empty privilege fingerprint"
[ "$(sed -n 2p "$globals")" = "-- PostgreSQL database cluster dump" ] && grep -qx -- "-- PostgreSQL database cluster dump complete" "$globals" \
  || fail "globals file is not a complete pg_dumpall output"

meta="$(step "metadata query" psql_src -F '|' -c "SELECT current_setting('server_version'), current_setting('server_version_num'), current_setting('TimeZone'), (SELECT string_agg(version_num, ',') FROM alembic_version)" </dev/null)" || exit 1
IFS='|' read -r pg_version pg_version_num pg_tz alembic <<<"$meta"
[[ "$alembic" =~ ^[0-9a-z_]+$ ]] || fail "no single alembic revision in $DB"
[[ "$pg_version_num" =~ ^[1-9][0-9]{5}$ ]] || fail "unexpected server_version_num"
db_image() { local c; c="$("${COMPOSE[@]}" ps -q db | head -1)" && [ -n "$c" ] && docker inspect --format '{{.Image}}' "$c"; }
image="$(step "db image lookup" db_image </dev/null)" || exit 1
[[ "$image" =~ ^sha256:[0-9a-f]{64}$ ]] || fail "db image lookup returned no image id"

# Read the WHOLE dump back (catches truncation anywhere, not only in the table of contents) and
# fingerprint every table's data: rows + SHA-256 of the sorted COPY lines; sequences: setval.
readback() {
  "${COMPOSE[@]}" exec -T db pg_restore --data-only -f - < "$dump" | awk -v out="$work" '
  incopy && $0 == "\\." { close(f); incopy = 0; next }
  incopy { print > f; next }
  /^COPY [^ ]+ \(.*\) FROM stdin;$/ {
    n++; name = $2; cols = $0
    sub(/^COPY [^ ]+ \(/, "", cols); sub(/\) FROM stdin;$/, "", cols)
    f = out "/" n ".data"; printf "" > f
    print n "\t" name "\t" cols > (out "/index"); incopy = 1; next
  }
  /^SELECT pg_catalog\.setval\(\047[^\047]+\047, -?[0-9]+, (true|false)\);$/ {
    s = $0; sub(/^SELECT pg_catalog\.setval\(\047/, "", s); sub(/\);$/, "", s)
    split(s, p, "\047, "); split(p[2], q, ", ")
    print "sequence\t" p[1] "\t" q[1] "\t" q[2] > (out "/sequences")
  }
  END { if (incopy) exit 3 }'
}
step "reading the dump back" readback
[ -s "$work/index" ] || fail "the dump holds no table data"
: > "$tmp/tables.tsv"
while IFS=$'\t' read -r n name cols; do
  [[ "$name" =~ $QNAME_RE ]] || fail "table name needs quoting, not supported: $name"
  valid_columns "$cols" || fail "column list of $name is not supported"
  rows=$(wc -l < "$work/$n.data") || fail "counting rows failed"
  sum="$(LC_ALL=C sort -T "$work" "$work/$n.data" | sha256sum)" || fail "hashing table data failed"
  printf 'table\t%s\t%s\t%s\t%s\n' "$name" "$rows" "${sum:0:64}" "$cols" >> "$tmp/tables.tsv"
  rm -f -- "$work/$n.data"
done < "$work/index"
[ ! -f "$work/sequences" ] || cat "$work/sequences" >> "$tmp/tables.tsv"
# Every TABLE DATA and SEQUENCE SET entry of the archive's table of contents must have been read.
toc() { "${COMPOSE[@]}" exec -T db pg_restore --list < "$dump"; }
step "reading the table of contents" toc > "$work/toc"
awk '$4 == "TABLE" && $5 == "DATA" {print $6 "." $7}' "$work/toc" | LC_ALL=C sort > "$work/toc-tables"
awk '$4 == "SEQUENCE" && $5 == "SET" {print $6 "." $7}' "$work/toc" | LC_ALL=C sort > "$work/toc-sequences"
awk -F'\t' '$1 == "table" {print $2}' "$tmp/tables.tsv" | LC_ALL=C sort > "$work/read"
awk -F'\t' '$1 == "sequence" {print $2}' "$tmp/tables.tsv" | LC_ALL=C sort > "$work/read-sequences"
cmp -s "$work/toc-tables" "$work/read" || fail "the table of contents and the data read back differ"
cmp -s "$work/toc-sequences" "$work/read-sequences" || fail "the table of contents and the sequences read back differ"
table_count=$(wc -l < "$work/read")
row_count=$(awk -F'\t' '$1 == "table" {s += $3} END {print s + 0}' "$tmp/tables.tsv")
sequence_count=$(wc -l < "$work/read-sequences")
rm -rf -- "$work"

git_commit="$(git rev-parse HEAD 2>/dev/null || echo unknown)"
git_dirty=unknown
if [ "$git_commit" != unknown ]; then
  if [ -z "$(git status --porcelain --untracked-files=no 2>/dev/null)" ]; then git_dirty=false; else git_dirty=true; fi
fi
chmod 600 "$dump" "$globals" "$tmp/tables.tsv" "$tmp/privileges.txt"
s="${id%%-*}"
{
  echo "format=$BACKUP_FORMAT"
  echo "id=$id"
  echo "created_utc=${s:0:4}-${s:4:2}-${s:6:2}T${s:9:2}:${s:11:2}:${s:13:2}Z"
  echo "database=$DB"
  echo "git_commit=$git_commit"
  echo "git_dirty=$git_dirty"
  echo "postgres_version=$pg_version"
  echo "postgres_version_num=$pg_version_num"
  echo "postgres_image=$image"
  echo "alembic_revision=$alembic"
  echo "timezone=$pg_tz"
  echo "service_roles=aegis_backend,aegis_analyzer,aegis_responder,$ASSISTANT_ROLE"
  echo "assistant_role=$ASSISTANT_ROLE"
  echo "table_count=$table_count"
  echo "row_count=$row_count"
  echo "sequence_count=$sequence_count"
  echo "dump_seconds=$dump_s"
  for f in "aegis-$id.dump" "aegis-globals-$id.sql" tables.tsv privileges.txt; do
    size="$(stat -c %s -- "$tmp/$f")" && sum="$(file_sha "$tmp/$f")" || fail "measuring $f failed"
    echo "file=$f $size $sum"
  done
} > "$tmp/MANIFEST"
chmod 600 "$tmp/MANIFEST"
sync -- "$tmp"/*
check_set "$tmp" "$id" || fail "the new backup set failed its own verification ($CHECK_REASON); nothing was published"

mv -T -- "$tmp" "$final"   # atomic publication (same directory = same filesystem)
made_tmp=0
sync -- "$DIR"
rm -f -- "$tmp.pid"; made_pid=0
trap - EXIT
total_s=$(awk -v a="$(date +%s.%N)" -v b="$t0" 'BEGIN{printf "%.1f", a-b}')
size=$(du -sb -- "$final" | cut -f1)
echo "backup: OK $final published (database $DB; dump $(stat -c %s -- "$final/aegis-$id.dump") bytes, set $size bytes, $table_count tables, $row_count rows; dump ${dump_s} s, total ${total_s} s)"

# Retention (docs/backup.md "Retention"), only over sets whose manifest and fingerprint identify THIS database.
# The whole plan is made before anything is
# deleted. Per set: VALID counts towards the newest KEEP_MIN (always kept); VALID beyond them and
# CORRUPTED (proven damage) go once older than KEEP days; INCOMPLETE, UNSAFE and INVALID sets, legacy
# files and anything else are never touched. A set that could not be checked (UNREADABLE) or a
# directory that cannot be listed aborts retention: nothing is deleted, exit 4.
retention_abort() {
  echo "backup: retention ABORTED: $1. Nothing was removed; the new set $final IS published (exit 4)" >&2
  exit 4
}
now=$(date -u +%s); valid=0; plan=()
entries="$(list_entries "$DIR")" || retention_abort "cannot list $DIR"
while read -r key kind path; do
  [ "$kind" = set ] || continue
  rc=0; check_set "$path" "$key" || rc=$?
  case "$rc" in
    0|1) [ "$CHECK_DB" = "$DB" ] || continue ;;
    3) continue ;;
    4|6) echo "backup: retention keeps ${path##*/}: $CHECK_REASON (run make backup-status)"; continue ;;
    *) retention_abort "${path##*/} could not be checked ($CHECK_REASON)" ;;
  esac
  if [ "$rc" = 0 ]; then
    valid=$((valid + 1)); [ "$valid" -gt "$KEEP_MIN" ] || continue; state=valid
  else state=corrupted; fi
  epoch="$(stamp_epoch "$key")" || retention_abort "${path##*/} has no valid time"
  if [ $(( now - epoch )) -gt $(( KEEP * 86400 )) ]; then plan+=("$state $path"); fi
done <<<"$entries"
removed=0; failed=0
for item in "${plan[@]}"; do
  state="${item%% *}"; path="${item#* }"
  if [ ! -L "$path" ] && [ -d "$path" ] && rm -rf -- "$path"; then
    removed=$((removed + 1)); echo "backup: retention removed $state set ${path##*/}"
  else failed=$((failed + 1)); echo "backup: retention could not remove ${path##*/}" >&2; fi
done
echo "backup: retention for database $DB: keep ${KEEP} days, newest ${KEEP_MIN} valid sets always kept; removed $removed"
[ "$failed" = 0 ] || { echo "backup: retention INCOMPLETE: $failed set(s) not removed; the new set $final IS published (exit 4)" >&2; exit 4; }
