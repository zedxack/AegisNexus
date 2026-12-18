#!/usr/bin/env bash
# State of the backups in BACKUP_DIR (Stage 12c, docs/backup.md "Status"). Reads files only: no
# database, no container. Every entry is classified:
#   VALID       complete set, manifest + every checksum correct
#   CORRUPTED   complete set whose files no longer match its manifest (or an invalid manifest)
#   UNSAFE      contents intact (checksums match) but loose permissions or a stray file
#   INCOMPLETE  a set without manifest, or the leftover of an interrupted backup
#   RUNNING     a backup in progress right now
#   LEGACY      a pre-12c file pair (no manifest): never reported as verified
# The overall status is the newest entry's (a VALID one older than BACKUP_MAX_AGE_HOURS is STALE).
# Usage: scripts/backup-status.sh
# Exit: 0 VALID, 2 bad setting, 3 NO_BACKUP, 4 STALE, 5 CORRUPTED, 6 INCOMPLETE, 7 LEGACY_UNVERIFIED,
#       8 UNSAFE. An interrupted backup's leftover is the newest entry until the next make backup removes
#       it, so it makes the overall status INCOMPLETE even when an older VALID set exists (listed too).
set -euo pipefail
cd "$(dirname "$0")/.."
PROG=backup-status
# shellcheck source=scripts/backup-lib.sh
. scripts/backup-lib.sh

DIR="$(backup_dir)"
MAX_AGE_H="$(int_setting BACKUP_MAX_AGE_HOURS 26 1)"
now=$(date -u +%s)
overall=""; newest_valid=""; n=0
human_age() { local s=$1; if [ "$s" -ge 86400 ]; then echo "$((s / 86400))d$(( (s % 86400) / 3600 ))h"; else echo "$((s / 3600))h$(( (s % 3600) / 60 ))m"; fi; }

echo "backup-status: $DIR (stale after ${MAX_AGE_H} h)"
if [ -d "$DIR" ]; then
  while read -r key kind path; do
    age=$(( now - $(stamp_epoch "$key") ))
    detail=""
    case "$kind" in
      set)
        if reason="$(check_set "$path" "$key" 2>&1)"; then state=VALID
        else rc=$?; case "$rc" in 3) state=INCOMPLETE ;; 4) state=UNSAFE ;; *) state=CORRUPTED ;; esac; detail="$reason"; fi ;;
      tmp)
        pid="$(cat "$path.pid" 2>/dev/null || true)"
        if [[ "$pid" =~ ^[0-9]+$ ]] && { tr '\0' ' ' < "/proc/$pid/cmdline"; } 2>/dev/null | grep -q 'backup\.sh'; then
          state=RUNNING
        else state=INCOMPLETE; detail="interrupted backup (removed by the next make backup)"; fi ;;
      legacy)
        state=LEGACY; g="$DIR/aegis-globals-$key.sql"
        detail="no manifest, integrity unknown"; [ -f "$g" ] || detail="$detail; globals file missing" ;;
    esac
    n=$((n + 1))
    printf '  %-10s %-26s age %-7s %s\n' "$state" "${path##*/}" "$(human_age "$age")" "$detail"
    [ "$state" = VALID ] && [ -z "$newest_valid" ] && newest_valid="${path##*/}"
    if [ -z "$overall" ] && [ "$state" != RUNNING ]; then
      case "$state" in
        VALID) if [ "$age" -gt $(( MAX_AGE_H * 3600 )) ]; then overall=STALE; else overall=VALID; fi ;;
        LEGACY) overall=LEGACY_UNVERIFIED ;;
        *) overall="$state" ;;
      esac
    fi
  done < <(list_entries "$DIR")
fi
[ -n "$overall" ] || overall=NO_BACKUP
echo "status: $overall (newest valid set: ${newest_valid:-none}; $n entries)"
case "$overall" in
  VALID) exit 0 ;; NO_BACKUP) exit 3 ;; STALE) exit 4 ;; CORRUPTED) exit 5 ;; INCOMPLETE) exit 6 ;;
  LEGACY_UNVERIFIED) exit 7 ;; UNSAFE) exit 8 ;;
esac
