#!/usr/bin/env bash
# Verifies one backup set (Stage 12c, docs/backup.md "Verification") WITHOUT touching any database:
#  1. hygiene (no links, owner, modes, no stray entries), manifest syntax + required keys, the exact
#     file list, sizes, SHA-256, and that tables.tsv / the globals file agree with the manifest
#     (scripts/backup-lib.sh check_set);
#  2. the dump's table of contents is read by pg_restore in a throwaway container (no network, no
#     volumes, read-only): its DATABASE entry must be the manifest's database, its TABLE DATA and
#     SEQUENCE SET entries exactly the tables and sequences of tables.tsv.
# SHA-256 detects corruption and truncation; it does not authenticate: whoever can write the
# directory can also rewrite the manifest (docs/backup.md "Limitations").
# Usage: scripts/backup-verify.sh [<set directory> | <id>]   (default: the newest backup in BACKUP_DIR
#        of BACKUP_DATABASE, or of the only database there; several databases need BACKUP_DATABASE)
# Exit: 0 verified, 1 failed (corrupted / truncated / missing / inconsistent / unsafe / unreadable /
#       another database than BACKUP_DATABASE), 2 usage or several databases without a choice,
#       3 no backup found, 4 legacy backup (no manifest: cannot be verified).
#       (These are the script's codes; `make backup-verify` turns every non-zero code into 2.)
set -euo pipefail
CALLER_PWD="$PWD"
cd "$(dirname "$0")/.."
PROG=backup-verify
# shellcheck source=scripts/backup-lib.sh
. scripts/backup-lib.sh

DIR="$(backup_dir)"
# Internal B2 selection. Each candidate still goes through full pg_restore verification after
# copying it to a private snapshot. The ordinary verify command keeps its existing exit behavior.
if [ "${1:-}" = --candidates ] && [ "$#" = 1 ]; then
  [ -e "$DIR" ] || [ -L "$DIR" ] || fail "no backup in $DIR" 3
  check_root "$DIR" || fail "FAILED: unsafe backup directory: $CHECK_REASON" 1
  entries="$(list_entries "$DIR")" || fail "FAILED: cannot list $DIR" 1
  want="$(select_database "$entries")" || exit $?
  while read -r key kind path; do
    [ "$kind" = set ] || continue
    if check_set "$path" "$key" && { [ -z "$want" ] || [ "$CHECK_DB" = "$want" ]; }; then
      printf '%s\n' "$path"
    fi
  done <<<"$entries"
  exit 0
fi
[ $# -le 1 ] || fail "usage: scripts/backup-verify.sh [<set directory> | <id>]" 2
[ -z "${BACKUP_DATABASE:-}" ] || [[ "$BACKUP_DATABASE" =~ $IDENT_RE ]] || fail "BACKUP_DATABASE is not a plain identifier" 2
arg="$(caller_path "${1:-}")"
if [ -z "$arg" ]; then
  [ -e "$DIR" ] || [ -L "$DIR" ] || fail "no backup in $DIR" 3
  check_root "$DIR" || fail "FAILED: unsafe backup directory: $CHECK_REASON" 1
  entries="$(list_entries "$DIR")" || fail "FAILED: cannot list $DIR" 1
  want="$(select_database "$entries")" || exit $?
  set=""; kind=""
  # The newest entry of that database; entries whose database is unknown (no trusted manifest) and
  # legacy files are candidates too: they must fail here rather than be skipped silently.
  while read -r key k path; do
    case "$k" in
      legacy) set="$path"; kind=legacy; break ;;
      set) rc=0; check_set "$path" "$key" || rc=$?
           if [ -n "$want" ] && [ -n "$CHECK_DB" ] && [ "$CHECK_DB" != "$want" ]; then continue; fi
           set="$path"; kind=set; break ;;
    esac
  done <<<"$entries"
  [ -n "$set" ] || fail "no backup${want:+ of database $want} in $DIR" 3
elif [ -L "${arg%/}" ] || [ -d "$arg" ]; then set="${arg%/}"; kind=set
elif [ -f "$arg" ]; then set="$arg"; kind=legacy
elif [[ "$arg" =~ $SET_ID_RE ]] && { [ -e "$DIR/aegis-$arg" ] || [ -L "$DIR/aegis-$arg" ]; }; then set="$DIR/aegis-$arg"; kind=set
else fail "no such backup: $arg" 3
fi
[ "$kind" = set ] || fail "$set is a legacy backup (no manifest): its integrity cannot be verified" 4
id="${set##*/}"; id="${id#aegis-}"

t0=$(date +%s.%N)
rc=0; check_set "$set" "$id" || rc=$?
case "$rc" in
  0) ;;
  1) fail "FAILED: $set is CORRUPTED: $CHECK_REASON" 1 ;;
  3) fail "FAILED: $set is incomplete (no MANIFEST)" 1 ;;
  4) fail "FAILED: $set is UNSAFE: $CHECK_REASON (fix it, then verify again)" 1 ;;
  5) fail "FAILED: $set is UNREADABLE: $CHECK_REASON" 1 ;;
  *) fail "FAILED: $set is INVALID: $CHECK_REASON" 1 ;;
esac
db="$CHECK_DB"
if [ -n "${BACKUP_DATABASE:-}" ] && [ "$db" != "$BACKUP_DATABASE" ]; then
  fail "FAILED: $set is a backup of database $db, not of BACKUP_DATABASE=$BACKUP_DATABASE" 1
fi
m="$set/MANIFEST"
image="$(resolve_image "$m")" || fail "FAILED: no PostgreSQL image to read the dump with" 1
# --create lists the DATABASE entry too; nothing connects anywhere.
toc="$(docker run --rm -i --pull never --network none --read-only --cap-drop ALL \
  --security-opt no-new-privileges --user 999:999 --memory 256m --pids-limit 64 \
  --label aegis.backup-verify=1 "$image" pg_restore --list --create < "$set/aegis-$id.dump" 2>/dev/null)" \
  || fail "FAILED: pg_restore cannot read the dump's table of contents" 1
grep -qE "^[0-9]+; [0-9]+ [0-9]+ DATABASE - $db [a-z_0-9]+$" <<<"$toc" \
  || fail "FAILED: the dump is not of database $db (manifest)" 1
[ "$(awk '$4 == "TABLE" && $5 == "DATA" {print $6 "." $7}' <<<"$toc" | LC_ALL=C sort)" \
  = "$(awk -F'\t' '$1 == "table" {print $2}' "$set/tables.tsv" | LC_ALL=C sort)" ] \
  || fail "FAILED: the dump's tables differ from tables.tsv" 1
# The sequences of the archive itself, not only the lines tables.tsv happens to hold.
[ "$(awk '$4 == "SEQUENCE" && $5 == "SET" {print $6 "." $7}' <<<"$toc" | LC_ALL=C sort)" \
  = "$(awk -F'\t' '$1 == "sequence" {print $2}' "$set/tables.tsv" | LC_ALL=C sort)" ] \
  || fail "FAILED: the dump's sequences differ from tables.tsv" 1
verify_s=$(awk -v a="$(date +%s.%N)" -v b="$t0" 'BEGIN{printf "%.1f", a-b}')
echo "backup-verify: OK $set (database $db, alembic $(manifest_get "$m" alembic_revision), $(manifest_get "$m" table_count) tables, $(manifest_get "$m" row_count) rows, $(manifest_get "$m" sequence_count) sequences, ${verify_s} s)"
