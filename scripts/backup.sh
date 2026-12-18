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
#        BACKUP_DATABASE overrides the database, default the db container's POSTGRES_DB)
# Exit: 0 ok, 1 failed, 2 bad setting, 75 another backup holds the lock.
# No data, hash or secret is printed (only counts, sizes and catalog names such as a table name);
# the files hold password hashes: keep them private.
# The single-quoted snippets run INSIDE the db container, where $POSTGRES_USER is expanded.
# shellcheck disable=SC2016
set -euo pipefail
cd "$(dirname "$0")/.."
PROG=backup
# shellcheck source=scripts/backup-lib.sh
. scripts/backup-lib.sh

DIR="$(backup_dir)"
KEEP="$(int_setting BACKUP_KEEP_DAYS 14 1)"
KEEP_MIN="$(int_setting BACKUP_KEEP_MIN 3 1)"
ASSISTANT_ROLE="${ASSISTANT_DB_USER:-$(envval ASSISTANT_DB_USER)}"; ASSISTANT_ROLE="${ASSISTANT_ROLE:-aegis_assistant}"
[[ "$ASSISTANT_ROLE" =~ $IDENT_RE ]] || fail "ASSISTANT_DB_USER is not a plain role name" 2
DB="${BACKUP_DATABASE:-$("${COMPOSE[@]}" exec -T db sh -c 'printf %s "$POSTGRES_DB"')}"
[[ "$DB" =~ $IDENT_RE ]] || fail "database name is not a plain identifier" 2

umask 077
mkdir -p "$DIR"; chmod 700 "$DIR"
# One backup at a time per directory (also protects retention). The lock dies with the process.
exec 9>"$DIR/.backup.lock"
flock -n 9 || fail "another backup is running in $DIR (lock held)" 75

# Leftovers of an interrupted run: safe to remove, nobody else can be writing (we hold the lock).
for old in "$DIR"/.tmp-aegis-*; do
  [ -e "$old" ] || continue
  rm -rf -- "$old"
  [[ "$old" == *.pid ]] || echo "backup: removed incomplete leftover ${old##*/}"
done

t0=$(date +%s.%N)
id="$(date -u +%Y%m%dT%H%M%SZ)-$(od -An -N3 -tx1 /dev/urandom | tr -d ' \n')"
tmp="$DIR/.tmp-aegis-$id"
final="$DIR/aegis-$id"
trap 'rm -rf -- "$tmp" "$tmp.pid"' EXIT   # set before the directory exists: no window without cleanup
trap 'exit 130' INT
trap 'exit 143' TERM
# Beside the set, not in it: lets backup-status tell "running" from "interrupted" until the rename.
echo "$$" > "$tmp.pid"
mkdir "$tmp"
work="$tmp/.work"; mkdir "$work"

dump="$tmp/aegis-$id.dump"
globals="$tmp/aegis-globals-$id.sql"
psql_src() { "${COMPOSE[@]}" exec -T db sh -c 'd="$1"; shift; psql -X -q -U "$POSTGRES_USER" -d "$d" -At -v ON_ERROR_STOP=1 "$@"' _ "$DB" "$@"; }
fingerprint() { psql_src -v exclude_role= -f - < scripts/sql/backup-fingerprint.sql | LC_ALL=C sort; }

fingerprint > "$work/fp-before"
"${COMPOSE[@]}" exec -T db sh -c 'pg_dump -Fc -U "$POSTGRES_USER" -d "$1"' _ "$DB" > "$dump"
"${COMPOSE[@]}" exec -T db sh -c 'pg_dumpall --globals-only -U "$POSTGRES_USER"' > "$globals"
fingerprint > "$tmp/privileges.txt"
dump_s=$(awk -v a="$(date +%s.%N)" -v b="$t0" 'BEGIN{printf "%.1f", a-b}')
# The fingerprint is read next to the dump, not in its snapshot: if a privilege, table or partition
# changed meanwhile, the pair would not describe one state. Refuse; the next run will be consistent.
cmp -s "$work/fp-before" "$tmp/privileges.txt" \
  || fail "the schema or privileges changed during the backup (e.g. a migration or partition maintenance); run it again"
[ -s "$dump" ] || fail "empty dump"
[ "$(sed -n 2p "$globals")" = "-- PostgreSQL database cluster dump" ] && grep -qx -- "-- PostgreSQL database cluster dump complete" "$globals" \
  || fail "globals file is not a complete pg_dumpall output"

meta="$(psql_src -F '|' -c "SELECT current_setting('server_version'), current_setting('server_version_num'), current_setting('TimeZone'), (SELECT string_agg(version_num, ',') FROM alembic_version)")"
IFS='|' read -r pg_version pg_version_num pg_tz alembic <<<"$meta"
[[ "$alembic" =~ ^[0-9a-z_]+$ ]] || fail "no single alembic revision in $DB"
image="$(docker inspect --format '{{.Image}}' "$("${COMPOSE[@]}" ps -q db | head -1)")"

# Read the WHOLE dump back (catches truncation anywhere, not only in the table of contents) and
# fingerprint every table's data: rows + SHA-256 of the sorted COPY lines; sequences: setval.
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
  END { if (incopy) exit 3 }' || fail "the dump could not be read back completely"
[ -s "$work/index" ] || fail "the dump holds no table data"
: > "$tmp/tables.tsv"
while IFS=$'\t' read -r n name cols; do
  [[ "$name" =~ ^[a-z_][a-z0-9_]*\.[a-z_][a-z0-9_]*$ ]] || fail "table name needs quoting, not supported: $name"
  rows=$(wc -l < "$work/$n.data")
  sum=$(LC_ALL=C sort -T "$work" "$work/$n.data" | sha256sum | cut -c1-64)
  printf 'table\t%s\t%s\t%s\t%s\n' "$name" "$rows" "$sum" "$cols" >> "$tmp/tables.tsv"
  rm -f -- "$work/$n.data"
done < "$work/index"
[ ! -f "$work/sequences" ] || cat "$work/sequences" >> "$tmp/tables.tsv"
# Every TABLE DATA entry of the archive's table of contents must have been read.
"${COMPOSE[@]}" exec -T db pg_restore --list < "$dump" | awk '$4 == "TABLE" && $5 == "DATA" {print $6 "." $7}' | LC_ALL=C sort > "$work/toc"
awk -F'\t' '$1 == "table" {print $2}' "$tmp/tables.tsv" | LC_ALL=C sort > "$work/read"
cmp -s "$work/toc" "$work/read" || fail "the table of contents and the data read back differ"
table_count=$(wc -l < "$work/read")
row_count=$(awk -F'\t' '$1 == "table" {s += $3} END {print s + 0}' "$tmp/tables.tsv")
sequence_count=$(awk -F'\t' '$1 == "sequence"' "$tmp/tables.tsv" | wc -l)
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
    echo "file=$f $(stat -c %s -- "$tmp/$f") $(sha256_of "$tmp/$f")"
  done
} > "$tmp/MANIFEST"
chmod 600 "$tmp/MANIFEST"
sync -- "$tmp"/*
check_set "$tmp" "$id" || fail "the new backup set failed its own verification; nothing was published"

mv -T -- "$tmp" "$final"   # atomic publication (same directory = same filesystem)
sync -- "$DIR"
rm -f -- "$tmp.pid"
trap - EXIT
total_s=$(awk -v a="$(date +%s.%N)" -v b="$t0" 'BEGIN{printf "%.1f", a-b}')
size=$(du -sb -- "$final" | cut -f1)
echo "backup: OK $final (dump $(stat -c %s -- "$final/aegis-$id.dump") bytes, set $size bytes, $table_count tables, $row_count rows; dump ${dump_s} s, total ${total_s} s)"

# Retention over complete sets only, newest first: the newest KEEP_MIN VALID sets are always kept,
# whatever their age; older sets go after KEEP days if they are valid or their CONTENTS are broken
# (missing file, size, checksum, manifest). A set whose contents are intact but whose permissions or
# extra files are wrong is kept and reported (a chmod or a copy must not cost a backup). Sets without
# a manifest, legacy files and anything else in the directory are never touched.
now=$(date -u +%s); valid=0; removed=0
while read -r key kind path; do
  [ "$kind" = set ] || continue
  if check_set "$path" "$key" 2>/dev/null; then state=valid; valid=$((valid + 1)); else
    rc=$?; [ "$rc" = 3 ] && continue
    if [ "$rc" = 4 ]; then echo "backup: retention keeps ${path##*/}: contents intact but unsafe (run make backup-status)"; continue; fi
    state=corrupted; fi
  if [ "$state" = valid ] && [ "$valid" -le "$KEEP_MIN" ]; then continue; fi
  if [ $(( now - $(stamp_epoch "$key") )) -gt $(( KEEP * 86400 )) ]; then
    rm -rf -- "$path"; removed=$((removed + 1)); echo "backup: retention removed $state set ${path##*/}"
  fi
done < <(list_entries "$DIR")
echo "backup: retention keep ${KEEP} days, newest ${KEEP_MIN} valid sets always kept; removed $removed"
