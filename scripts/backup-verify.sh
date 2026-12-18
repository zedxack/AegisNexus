#!/usr/bin/env bash
# Verifies one backup set (Stage 12c, docs/backup.md "Verification") WITHOUT touching any database:
#  1. manifest syntax + required keys, the exact file list, sizes, SHA-256, permissions, and that
#     tables.tsv / the globals file agree with the manifest (scripts/backup-lib.sh check_set);
#  2. the dump's table of contents is read by pg_restore in a throwaway container (no network, no
#     volumes, read-only) and its DATABASE and TABLE DATA entries must match the manifest.
# SHA-256 detects corruption and truncation; it does not authenticate: whoever can write the
# directory can also rewrite the manifest (docs/backup.md "Limitations").
# Usage: scripts/backup-verify.sh [<set directory> | <id>]   (default: the newest set in BACKUP_DIR)
# Exit: 0 verified, 1 failed (corrupted / truncated / missing / inconsistent), 2 usage,
#       3 no backup found, 4 legacy backup (no manifest: cannot be verified).
set -euo pipefail
CALLER_PWD="$PWD"
cd "$(dirname "$0")/.."
PROG=backup-verify
# shellcheck source=scripts/backup-lib.sh
. scripts/backup-lib.sh

DIR="$(backup_dir)"
arg="$(caller_path "${1:-}")"
[ $# -le 1 ] || fail "usage: scripts/backup-verify.sh [<set directory> | <id>]" 2
if [ -z "$arg" ]; then
  entry="$(list_entries "$DIR" 2>/dev/null | awk '$2 != "tmp"' | head -1)"
  [ -n "$entry" ] || fail "no backup in $DIR" 3
  read -r _ kind set <<<"$entry"
elif [ -d "$arg" ]; then set="${arg%/}"; kind=set
elif [ -f "$arg" ]; then set="$arg"; kind=legacy
elif [ -d "$DIR/aegis-$arg" ]; then set="$DIR/aegis-$arg"; kind=set
else fail "no such backup: $arg" 3
fi
[ "$kind" = set ] || fail "$set is a legacy backup (no manifest): its integrity cannot be verified" 4
id="${set##*/}"; id="${id#aegis-}"

t0=$(date +%s.%N)
if check_set "$set" "$id"; then :; else rc=$?
  [ "$rc" = 3 ] && fail "FAILED: $set is incomplete (no MANIFEST)" 1
  [ "$rc" = 4 ] && fail "FAILED: $set has intact contents but is unsafe (see above): fix it, then verify again" 1
  fail "FAILED: $set" 1
fi
m="$set/MANIFEST"
image="$(resolve_image "$m")" || fail "FAILED: no PostgreSQL image to read the dump with" 1
# --create lists the DATABASE entry too; nothing connects anywhere.
toc="$(docker run --rm -i --pull never --network none --read-only --cap-drop ALL \
  --security-opt no-new-privileges --user 999:999 --memory 256m --pids-limit 64 \
  --label aegis.backup-verify=1 "$image" pg_restore --list --create < "$set/aegis-$id.dump")" \
  || fail "FAILED: pg_restore cannot read the dump's table of contents" 1
db="$(manifest_get "$m" database)"
grep -qE "^[0-9]+; [0-9]+ [0-9]+ DATABASE - $db [a-z_0-9]+$" <<<"$toc" \
  || fail "FAILED: the dump is not of database $db (manifest)" 1
diff -q <(awk '$4 == "TABLE" && $5 == "DATA" {print $6 "." $7}' <<<"$toc" | LC_ALL=C sort) \
        <(awk -F'\t' '$1 == "table" {print $2}' "$set/tables.tsv" | LC_ALL=C sort) >/dev/null \
  || fail "FAILED: the dump's tables differ from tables.tsv" 1
verify_s=$(awk -v a="$(date +%s.%N)" -v b="$t0" 'BEGIN{printf "%.1f", a-b}')
echo "backup-verify: OK $set (alembic $(manifest_get "$m" alembic_revision), $(manifest_get "$m" table_count) tables, $(manifest_get "$m" row_count) rows, ${verify_s} s)"
