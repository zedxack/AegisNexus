#!/usr/bin/env bash
# State of the backups in BACKUP_DIR (Stage 12c, docs/backup.md "Status"). Reads files only: no
# database, no container, nothing is changed. Every entry is classified (scripts/backup-lib.sh):
#   VALID       complete set, manifest + every checksum correct
#   CORRUPTED   proven damage: a listed file is missing, or a size / SHA-256 differs
#   INVALID     manifest malformed / ambiguous / unsupported, or the set contradicts its own manifest
#   UNREADABLE  a file could not be read or measured: nothing is proven either way
#   UNSAFE      a link, a foreign owner, a wrong mode (files 600/400, set directory 700/500), a stray
#               or hidden entry; also an unsafe backup directory
#   INCOMPLETE  a set without manifest, or the leftover of an interrupted backup
#   RUNNING     a backup in progress right now
#   LEGACY      a pre-12c file pair (no manifest): never reported as verified
#   OTHER_DB    a set of another database than the one looked at (listed, not counted)
#   LEFTOVER    a .restore-work.* directory of a restore test (restored data: listed, not counted)
# Several databases in one directory: set BACKUP_DATABASE to choose one (otherwise exit 2).
# The overall status is the newest counted entry's (a VALID one older than BACKUP_MAX_AGE_HOURS is STALE).
# Usage: scripts/backup-status.sh
# Exit: 0 VALID, 2 invalid setting or several databases without BACKUP_DATABASE, 3 NO_BACKUP, 4 STALE,
#       5 CORRUPTED, 6 INCOMPLETE, 7 LEGACY_UNVERIFIED, 8 UNSAFE, 9 INVALID, 10 UNREADABLE. An interrupted
#       backup's leftover is the newest entry until the next make backup removes it, so it makes the
#       overall status INCOMPLETE even when an older VALID set exists (listed too).
#       (These are the script's codes; `make backup-status` turns every non-zero code into 2.)
set -euo pipefail
cd "$(dirname "$0")/.."
PROG=backup-status
# shellcheck source=scripts/backup-lib.sh
. scripts/backup-lib.sh

DIR="$(backup_dir)"
MAX_AGE_H="$(int_setting BACKUP_MAX_AGE_HOURS 26 1 876000)"
[ -z "${BACKUP_DATABASE:-}" ] || [[ "$BACKUP_DATABASE" =~ $IDENT_RE ]] || fail "BACKUP_DATABASE is not a plain identifier" 2
now=$(date -u +%s)
overall=""; newest_valid=""; n=0; leftovers=0; want=""
human_age() {
  local s=$1
  if [ "$s" -lt 0 ]; then echo "future"
  elif [ "$s" -ge 86400 ]; then echo "$((s / 86400))d$(( (s % 86400) / 3600 ))h"
  else echo "$((s / 3600))h$(( (s % 3600) / 60 ))m"; fi
}
line() { printf '  %-10s %-32s age %-7s %s\n' "$1" "$2" "$3" "$4"; }

echo "backup-status: $DIR (stale after ${MAX_AGE_H} h)"
if [ -e "$DIR" ] || [ -L "$DIR" ]; then
  if ! check_root "$DIR"; then echo "status: UNSAFE (backup directory: $CHECK_REASON)"; exit 8; fi
  entries="$(list_entries "$DIR")" || { echo "status: UNREADABLE (cannot list $DIR)"; exit 10; }
  want="$(select_database "$entries")" || exit $?
  [ -z "$want" ] || echo "database: $want"
  while read -r key kind path; do
    [ -n "$kind" ] || continue
    if [ "$kind" = work ]; then
      leftovers=$((leftovers + 1))
      line LEFTOVER "${path##*/}" "-" "restore-test work directory (restored table data incl. password hashes): remove it by hand when no restore test is running"
      continue
    fi
    if epoch="$(stamp_epoch "$key")"; then age=$(( now - epoch )); age_s="$(human_age "$age")"; else age=""; age_s="?"; fi
    detail=""
    case "$kind" in
      set)
        rc=0; check_set "$path" "$key" || rc=$?
        case "$rc" in 0) state=VALID ;; 1) state=CORRUPTED ;; 3) state=INCOMPLETE ;; 4) state=UNSAFE ;;
          5) state=UNREADABLE ;; *) state=INVALID ;; esac
        detail="$CHECK_REASON"
        if [ -n "$want" ] && [ -n "$CHECK_DB" ] && [ "$CHECK_DB" != "$want" ]; then
          line OTHER_DB "${path##*/}" "$age_s" "database $CHECK_DB (not counted)"
          continue
        fi ;;
      tmp)
        if tmp_leftover "$path"; then
          if pid_is_backup "$TMP_PID"; then state=RUNNING
          else state=INCOMPLETE; detail="interrupted backup (removed by the next make backup)"; fi
        elif [ -L "$path" ] || [ "$CHECK_REASON" = "not owned by this user" ]; then state=UNSAFE; detail="$CHECK_REASON"
        else state=INCOMPLETE; detail="unrecognised leftover: $CHECK_REASON (not removed automatically; check it and remove it by hand)"; fi ;;
      legacy)
        if [ -L "$path" ]; then state=UNSAFE; detail="a symbolic link"
        else
          state=LEGACY; detail="no manifest, integrity unknown"
          [ -f "$DIR/aegis-globals-$key.sql" ] || detail="$detail; globals file missing"
        fi ;;
    esac
    n=$((n + 1))
    line "$state" "${path##*/}" "$age_s" "$detail"
    [ "$state" = VALID ] && [ -z "$newest_valid" ] && newest_valid="${path##*/}"
    if [ -z "$overall" ] && [ "$state" != RUNNING ]; then
      case "$state" in
        VALID) if [ "$age" -gt $(( MAX_AGE_H * 3600 )) ]; then overall=STALE; else overall=VALID; fi ;;
        LEGACY) overall=LEGACY_UNVERIFIED ;;
        *) overall="$state" ;;
      esac
    fi
  done <<<"$entries"
fi
[ -n "$overall" ] || overall=NO_BACKUP
echo "status: $overall (newest valid set: ${newest_valid:-none}; $n entries${want:+ of database $want}; $leftovers restore-test leftover(s))"
case "$overall" in
  VALID) exit 0 ;; NO_BACKUP) exit 3 ;; STALE) exit 4 ;; CORRUPTED) exit 5 ;; INCOMPLETE) exit 6 ;;
  LEGACY_UNVERIFIED) exit 7 ;; UNSAFE) exit 8 ;; INVALID) exit 9 ;; UNREADABLE) exit 10 ;;
esac
exit 1
