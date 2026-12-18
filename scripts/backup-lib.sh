# shellcheck shell=bash
# Shared helpers of scripts/backup.sh, backup-verify.sh, backup-status.sh and restore-test.sh
# (Stage 12c, docs/backup.md "Format"). Sourced from the repository root, never run on its own.
# Nothing here prints database contents, password hashes or secrets.
#
# check_set classifies one set; only codes 0 and 1 may ever be pruned (docs/backup.md "Retention"):
#   0 VALID       every check passed
#   1 CORRUPTED   POSITIVE evidence of damage: a listed file is absent from a directory that was
#                 listed successfully, or a size / SHA-256 that was measured successfully differs
#   3 INCOMPLETE  no MANIFEST
#   4 UNSAFE      a link, a foreign owner, a wrong mode, a stray or hidden entry. Decided before
#                 anything else, so an unsafe set is UNSAFE whatever else is wrong with it
#   5 UNREADABLE  a tool failed (stat, find, cat, sha256sum): nothing is proven either way
#   6 INVALID     manifest malformed, ambiguous or unsupported, or a set inconsistent with its own
#                 (matching) checksums: written that way, not damaged later
# It prints nothing: it sets CHECK_REASON, and CHECK_DB once the fingerprint confirms the manifest's database.

BACKUP_FORMAT="aegis-backup/1"
COMPOSE=(docker compose --env-file .env -f deploy/docker-compose.yml)
SET_ID_RE='^[0-9]{8}T[0-9]{6}Z-[0-9a-f]{6}$'
LEGACY_STAMP_RE='^[0-9]{8}T[0-9]{6}Z$'
IDENT_RE='^[a-z_][a-z0-9_]*$'
QNAME_RE='^[a-z_][a-z0-9_]*[.][a-z_][a-z0-9_]*$'
# One column of "COPY t (a, b) FROM stdin" as pg_dump writes it: a plain or a double-quoted name.
COLUMN_RE='^([a-z_][a-z0-9_$]*|"([^"]|"")+")($|, )'
FIXED_SERVICE_ROLES=(aegis_backend aegis_analyzer aegis_responder)
REQUIRED_KEYS=(format id created_utc database git_commit git_dirty postgres_version postgres_version_num
  postgres_image alembic_revision timezone service_roles assistant_role table_count row_count
  sequence_count dump_seconds)
# Every row scripts/sql/restore-checks.sql must print, exactly once (restore-test.sh checks it).
RESTORE_CHECK_NAMES=(
  "service roles exist"
  "service roles not elevated (superuser/createrole/createdb/replication/bypassrls)"
  "service roles are members of no role"
  "service roles own no object"
  "service roles: no CREATE/TEMPORARY on the database, no CREATE on schema public"
  "0015: PUBLIC has no TEMPORARY on the database (ACL restored)"
  "0014: partition functions exist and are SECURITY DEFINER"
  "0015: every SECURITY DEFINER function pins search_path with pg_temp last"
  "SECURITY DEFINER functions: no EXECUTE for PUBLIC"
  "audit_logs append-only triggers present and enabled"
  "assistant role is read-only by default"
  "assistant role cannot write any table"
  "secret columns hidden from the roles that must not read them"
  "audit_logs refuses TRUNCATE (functional)"
  "audit_logs refuses UPDATE and DELETE (functional)"
)
CHECK_REASON=""; CHECK_DB=""; TMP_PID=""

fail() { echo "${PROG:-backup}: $1" >&2; exit "${2:-1}"; }

# .env is compose dotenv syntax, not shell: read only the key asked for, never `source` it.
envval() { [ -f .env ] && grep -E "^$1=" .env | tail -1 | cut -d= -f2- | sed -e 's/^["\x27]//' -e 's/["\x27]$//' || true; }

# A path argument as the caller meant it (scripts cd to the repository root first): relative paths
# are taken from the caller's directory when they exist there. Ids and empty values pass unchanged.
caller_path() {
  case "$1" in ''|/*) printf '%s' "$1" ;; *) if [ -e "${CALLER_PWD:-.}/$1" ] || [ -L "${CALLER_PWD:-.}/$1" ]; then printf '%s' "${CALLER_PWD:-.}/$1"; else printf '%s' "$1"; fi ;; esac
}

backup_dir() { local d="${BACKUP_DIR:-$(envval BACKUP_DIR)}"; printf '%s' "${d:-backups}"; }
# The operational backup directory (.env or the default), whatever BACKUP_DIR says in the environment.
operational_dir() { local d; d="$(envval BACKUP_DIR)"; printf '%s' "${d:-backups}"; }
same_path() { [ "$(realpath -m -- "$1")" = "$(realpath -m -- "$2")" ]; }

# A whole decimal number min..max from the environment, then .env, then the default. No sign and no
# leading zero (08 and 010 are refused, never read as octal), at most 9 digits. Invalid = exit 2.
int_setting() { # name default min max
  local v="${!1:-$(envval "$1")}"; v="${v:-$2}"
  [[ "$v" =~ ^[1-9][0-9]{0,8}$ ]] || fail "$1 must be a whole number $3..$4 without leading zeros" 2
  [ "$v" -ge "$3" ] && [ "$v" -le "$4" ] || fail "$1 must be a whole number $3..$4" 2
  printf '%s' "$v"
}

# 20261218T134940Z(-abcdef) -> seconds since the epoch (UTC). Fails unless the stamp is a real time:
# date(1) normalises 20201399 silently, so the value must survive the round trip unchanged.
stamp_epoch() {
  local s="${1%%-*}" e
  [[ "$s" =~ ^[0-9]{8}T[0-9]{6}Z$ ]] || return 1
  e="$(date -u -d "${s:0:4}-${s:4:2}-${s:6:2} ${s:9:2}:${s:11:2}:${s:13:2}" +%s 2>/dev/null)" || return 1
  [[ "$e" =~ ^-?[0-9]+$ ]] && [ "$(date -u -d "@$e" +%Y%m%dT%H%M%SZ 2>/dev/null)" = "$s" ] || return 1
  printf '%s' "$e"
}

# SHA-256 of a file; fails (rather than printing a wrong value) when the tool fails.
file_sha() { local o; o="$(sha256sum -- "$1" 2>/dev/null)" || return 1; [[ "$o" =~ ^[0-9a-f]{64}\  ]] || return 1; printf '%s' "${o:0:64}"; }

# Entries of a directory, one per line "<fields> <name>", never following links. find's NUL
# separators become newlines and a newline inside a name becomes '?' (such a name matches nothing).
list_dir() { find "$1" -mindepth 1 -maxdepth 1 -printf "$2 %f\\0" 2>/dev/null | tr '\n\0' '?\n'; }

# The backup root: missing is fine (backup.sh creates it); otherwise a real directory (not a link),
# ours, without group/other access. Nothing is changed (no chmod). Sets CHECK_REASON.
check_root() {
  local d="$1" st
  CHECK_REASON=""
  if [ -L "$d" ]; then CHECK_REASON="$d is a symbolic link (use the real path)"; return 1; fi
  [ -e "$d" ] || return 0
  [ -d "$d" ] || { CHECK_REASON="$d is not a directory"; return 1; }
  st="$(stat -c '%u %a' -- "$d" 2>/dev/null)" || { CHECK_REASON="cannot stat $d"; return 1; }
  [ "${st%% *}" = "$(id -u)" ] || { CHECK_REASON="$d is not owned by this user"; return 1; }
  [[ "${st##* }" =~ ^[0-7]+$ ]] && [ $(( 8#${st##* } & 8#077 )) = 0 ] \
    || { CHECK_REASON="$d has mode ${st##* }: group/other access (chmod 700 it after checking)"; return 1; }
  return 0
}

# The one value of a key in manifest TEXT (fails unless it occurs exactly once).
mget() { # text key
  awk -v k="$2" 'index($0, k "=") == 1 { n++; v = substr($0, length(k) + 2) }
    END { if (n != 1) exit 1; print v }' <<<"$1"
}
manifest_get() { local t; t="$(cat -- "$1" 2>/dev/null)" || return 1; mget "$t" "$2"; }

# The pinned PostgreSQL image for a backup: the exact image id recorded in the manifest, else the
# image the live db container runs, else the local postgres:<major> tag; it must be present locally
# (nothing is pulled) and its PG_MAJOR must be the backup's major version.
resolve_image() { # manifest
  local want num major cand id
  want="$(manifest_get "$1" postgres_image)" && num="$(manifest_get "$1" postgres_version_num)" || return 1
  [[ "$num" =~ ^[1-9][0-9]{5}$ ]] || return 1
  major=$(( 10#$num / 10000 ))
  for cand in "$want" "$(docker inspect --format '{{.Image}}' "$("${COMPOSE[@]}" ps -q db 2>/dev/null | head -1)" 2>/dev/null || true)" "postgres:$major"; do
    [ -n "$cand" ] || continue
    id="$(docker image inspect --format '{{.Id}}' "$cand" 2>/dev/null)" || continue
    if docker image inspect --format '{{range .Config.Env}}{{println .}}{{end}}' "$id" 2>/dev/null | grep -qx "PG_MAJOR=$major"; then
      printf '%s' "$id"; return 0
    fi
  done
  echo "${PROG:-backup}: no local PostgreSQL $major image (nothing is pulled)" >&2
  return 1
}

# "a, b, \"c d\"" as pg_dump prints a COPY column list: every item well-formed, no duplicates.
valid_columns() {
  local c matched rest="$1" seen=$'\n'
  while [[ "$rest" =~ $COLUMN_RE ]]; do
    c="${BASH_REMATCH[1]}"; matched="${BASH_REMATCH[0]}"
    [[ "$seen" == *$'\n'"$c"$'\n'* ]] && return 1
    [ "$rest" != "$c" ] || return 0
    seen="$seen$c"$'\n'
    rest="${rest#"$matched"}"
  done
  return 1
}

# service_roles of a manifest: exactly the three fixed roles and the assistant role, all distinct.
valid_service_roles() { # roles assistant
  local r seen=","
  [[ "$2" =~ $IDENT_RE ]] && [[ "$1" =~ ^[a-z_][a-z0-9_]*(,[a-z_][a-z0-9_]*){3}$ ]] || return 1
  for r in "${FIXED_SERVICE_ROLES[@]}"; do [ "$r" != "$2" ] || return 1; done
  for r in ${1//,/ }; do [[ "$seen" == *",$r,"* ]] && return 1; seen="$seen$r,"; done
  for r in "${FIXED_SERVICE_ROLES[@]}" "$2"; do [[ "$seen" == *",$r,"* ]] || return 1; done
  return 0
}

# The rows of restore-checks.sql ("name|t or f|detail"): every mandatory check exactly once, no
# other row, a t/f result each. Sets CHECK_REASON.
check_rows_complete() { # file
  local name ok n problems="" known
  known="$(printf '%s\n' "${RESTORE_CHECK_NAMES[@]}")"
  for name in "${RESTORE_CHECK_NAMES[@]}"; do
    n=$(awk -F'|' -v k="$name" '$1 == k {c++} END {print c + 0}' "$1") || { CHECK_REASON="cannot read the check rows"; return 1; }
    [ "$n" = 1 ] || problems="$problems; \"$name\" ran $n times"
  done
  while IFS='|' read -r name ok _; do
    grep -qxF -- "$name" <<<"$known" || problems="$problems; unexpected row \"${name:0:60}\""
    [ "$ok" = t ] || [ "$ok" = f ] || problems="$problems; no t/f result for \"${name:0:60}\""
  done < "$1"
  CHECK_REASON="${problems#; }"
  [ -z "$problems" ]
}

# A leftover .tmp-aegis-<id> of an interrupted backup of OURS: a real directory owned by this user,
# beside a regular .pid file of ours that holds a process id. Anything else is ambiguous and must be
# kept. Sets TMP_PID or CHECK_REASON.
tmp_leftover() { # path
  local p="$1" me st
  CHECK_REASON=""; TMP_PID=""; me="$(id -u)"
  if [ -L "$p" ] || [ ! -d "$p" ]; then CHECK_REASON="not a real directory"; return 1; fi
  st="$(stat -c %u -- "$p" 2>/dev/null)" && [ "$st" = "$me" ] || { CHECK_REASON="not owned by this user"; return 1; }
  if [ -L "$p.pid" ] || [ ! -f "$p.pid" ]; then CHECK_REASON="no process id file beside it"; return 1; fi
  st="$(stat -c %u -- "$p.pid" 2>/dev/null)" && [ "$st" = "$me" ] || { CHECK_REASON="process id file not owned by this user"; return 1; }
  TMP_PID="$(head -c 32 -- "$p.pid" 2>/dev/null)" || { CHECK_REASON="cannot read the process id file"; return 1; }
  [[ "$TMP_PID" =~ ^[1-9][0-9]{0,9}$ ]] || { TMP_PID=""; CHECK_REASON="malformed process id file"; return 1; }
  return 0
}
pid_is_backup() { [[ "$1" =~ ^[1-9][0-9]{0,9}$ ]] && { tr '\0' ' ' < "/proc/$1/cmdline"; } 2>/dev/null | grep -q 'backup\.sh'; }

# Classifies one set without any database (codes at the top of this file). Never follows a link.
check_set() { # dir id
  local dir="$1" id="$2" me out t u mode name hygiene="" have=" " mtext fl line size sum extra n got s tsv l2 rc db
  local dump="aegis-$2.dump" globals="aegis-globals-$2.sql"
  CHECK_REASON=""; CHECK_DB=""; me="$(id -u)"
  # 1. Hygiene.
  if [ -L "$dir" ]; then CHECK_REASON="the set directory is a symbolic link"; return 4; fi
  [ -d "$dir" ] || { CHECK_REASON="cannot access the set directory"; return 5; }
  out="$(stat -c '%u %a' -- "$dir" 2>/dev/null)" || { CHECK_REASON="cannot stat the set directory"; return 5; }
  [ "${out%% *}" = "$me" ] || hygiene="the set directory is owned by another user"
  case "${out##* }" in 700|500) ;; *) hygiene="${hygiene:-the set directory has mode ${out##* } (expected 700 or 500)}" ;; esac
  if ! out="$(list_dir "$dir" '%y %U %m')"; then
    CHECK_REASON="${hygiene:-cannot list the set directory}"; [ -n "$hygiene" ] && return 4; return 5
  fi
  while IFS=' ' read -r t u mode name; do
    [ -n "$t" ] || continue
    case "$name" in
      MANIFEST|"$dump"|"$globals"|tables.tsv|privileges.txt) ;;
      *) hygiene="${hygiene:-unexpected file in the set: ${name:0:60}}"; continue ;;
    esac
    [ "$t" = f ] || { hygiene="${hygiene:-$name is not a regular file (find type $t)}"; continue; }
    [ "$u" = "$me" ] || hygiene="${hygiene:-$name is owned by another user}"
    case "$mode" in 600|400) ;; *) hygiene="${hygiene:-unsafe permissions $mode on $name (expected 600 or 400)}" ;; esac
    have="$have$name "
  done <<<"$out"
  [ -z "$hygiene" ] || { CHECK_REASON="$hygiene"; return 4; }
  [[ "$id" =~ $SET_ID_RE ]] && stamp_epoch "$id" >/dev/null || { CHECK_REASON="invalid backup id $id (not a real UTC time)"; return 6; }
  # 2. Manifest.
  [[ "$have" == *" MANIFEST "* ]] || { CHECK_REASON="incomplete: no MANIFEST"; return 3; }
  mtext="$(cat -- "$dir/MANIFEST" 2>/dev/null)" || { CHECK_REASON="cannot read MANIFEST"; return 5; }
  [ "$(head -1 <<<"$mtext")" = "format=$BACKUP_FORMAT" ] || { CHECK_REASON="invalid manifest: first line is not format=$BACKUP_FORMAT"; return 6; }
  if grep -vqE '^[a-z_]+=[^[:cntrl:]]*$' <<<"$mtext"; then CHECK_REASON="invalid manifest: malformed line"; return 6; fi
  for n in "${REQUIRED_KEYS[@]}"; do
    mget "$mtext" "$n" >/dev/null || { CHECK_REASON="invalid manifest: key $n missing or repeated"; return 6; }
  done
  [ "$(mget "$mtext" id)" = "$id" ] || { CHECK_REASON="invalid manifest: manifest id differs from the directory name"; return 6; }
  s="${id%%-*}"
  [ "$(mget "$mtext" created_utc)" = "${s:0:4}-${s:4:2}-${s:6:2}T${s:9:2}:${s:11:2}:${s:13:2}Z" ] \
    || { CHECK_REASON="invalid manifest: created_utc differs from the id"; return 6; }
  db="$(mget "$mtext" database)"
  [[ "$db" =~ $IDENT_RE ]] || { CHECK_REASON="invalid manifest: database"; return 6; }
  valid_service_roles "$(mget "$mtext" service_roles)" "$(mget "$mtext" assistant_role)" \
    || { CHECK_REASON="invalid manifest: service_roles or assistant_role"; return 6; }
  [[ "$(mget "$mtext" alembic_revision)" =~ ^[0-9a-z_]+$ ]] || { CHECK_REASON="invalid manifest: alembic_revision"; return 6; }
  [[ "$(mget "$mtext" postgres_version_num)" =~ ^[1-9][0-9]{5}$ ]] || { CHECK_REASON="invalid manifest: postgres_version_num"; return 6; }
  [[ "$(mget "$mtext" postgres_image)" =~ ^sha256:[0-9a-f]{64}$ ]] || { CHECK_REASON="invalid manifest: postgres_image"; return 6; }
  for n in table_count row_count sequence_count; do
    [[ "$(mget "$mtext" "$n")" =~ ^(0|[1-9][0-9]{0,15})$ ]] || { CHECK_REASON="invalid manifest: $n"; return 6; }
  done
  fl="$(grep '^file=' <<<"$mtext" || true)"
  n=$(grep -c . <<<"$fl" || true)
  [ "$n" = 4 ] || { CHECK_REASON="invalid manifest: expected 4 file entries, found $n"; return 6; }
  while IFS= read -r line; do
    extra=""; read -r name size sum extra <<<"${line#file=}"
    [ -z "$extra" ] && [[ "$size" =~ ^(0|[1-9][0-9]{0,15})$ ]] && [[ "$sum" =~ ^[0-9a-f]{64}$ ]] \
      || { CHECK_REASON="invalid manifest: bad file entry"; return 6; }
    case "$name" in "$dump"|"$globals"|tables.tsv|privileges.txt) ;;
      *) CHECK_REASON="invalid manifest: unexpected file entry ${name:0:60}"; return 6 ;; esac
  done <<<"$fl"
  for name in "$dump" "$globals" tables.tsv privileges.txt; do
    [ "$(awk -v k="file=$name" '$1 == k {c++} END {print c + 0}' <<<"$fl")" = 1 ] \
      || { CHECK_REASON="invalid manifest: no single entry for $name"; return 6; }
  done
  # Establish the database from the checksummed fingerprint before classifying other damage.
  for name in privileges.txt "$dump" "$globals" tables.tsv; do
    line="$(awk -v k="file=$name" '$1 == k {print}' <<<"$fl")"
    extra=""; read -r name size sum extra <<<"${line#file=}"
    [[ "$have" == *" $name "* ]] || { CHECK_REASON="missing component: $name"; return 1; }
    got="$(stat -c %s -- "$dir/$name" 2>/dev/null)" || { CHECK_REASON="cannot stat $name"; return 5; }
    [ "$got" = "$size" ] || { CHECK_REASON="size mismatch (truncated or altered): $name"; return 1; }
    got="$(file_sha "$dir/$name")" || { CHECK_REASON="cannot read $name: the checksum tool failed (no evidence of damage)"; return 5; }
    [ "$got" = "$sum" ] || { CHECK_REASON="checksum mismatch (corrupted): $name"; return 1; }
    if [ "$name" = privileges.txt ]; then
      out="$(awk '$1 == "database" && $3 ~ /^owner=/ {print $2}' "$dir/$name" 2>/dev/null)" \
        || { CHECK_REASON="cannot read $name"; return 5; }
      [ "$out" = "$db" ] || { CHECK_REASON="inconsistent: privileges.txt does not identify the manifest database"; return 6; }
      CHECK_DB="$db"
    fi
  done
  # 4. Internal consistency: the bytes are exactly what the manifest lists from here on.
  l2="$(sed -n 2p -- "$dir/$globals" 2>/dev/null)" || { CHECK_REASON="cannot read $globals"; return 5; }
  rc=0; grep -qx -- "-- PostgreSQL database cluster dump complete" "$dir/$globals" 2>/dev/null || rc=$?
  [ "$rc" -le 1 ] || { CHECK_REASON="cannot read $globals"; return 5; }
  [ "$l2" = "-- PostgreSQL database cluster dump" ] && [ "$rc" = 0 ] \
    || { CHECK_REASON="inconsistent: the globals file is not a complete pg_dumpall output"; return 6; }
  tsv="$(cat -- "$dir/tables.tsv" 2>/dev/null)" || { CHECK_REASON="cannot read tables.tsv"; return 5; }
  # tables.tsv: table<TAB>name<TAB>rows<TAB>sha256<TAB>columns | sequence<TAB>name<TAB>last_value<TAB>is_called
  awk -F'\t' -v tc="$(mget "$mtext" table_count)" -v rc="$(mget "$mtext" row_count)" \
      -v sc="$(mget "$mtext" sequence_count)" -v q="$QNAME_RE" '
    ($1 == "table" || $1 == "sequence") { if (seen[$2]++) bad = 1 }
    $1 == "table" && NF == 5 && $2 ~ q && $3 ~ /^(0|[1-9][0-9]*)$/ && $4 ~ /^[0-9a-f]{64}$/ { t++; r += $3; next }
    $1 == "sequence" && NF == 4 && $2 ~ q && $3 ~ /^-?[0-9]+$/ && ($4 == "true" || $4 == "false") { s++; next }
    { bad = 1 }
    END { exit (bad || t == 0 || t != tc || r != rc || s != sc) ? 1 : 0 }' <<<"$tsv" \
    || { CHECK_REASON="inconsistent: tables.tsv does not match the manifest"; return 6; }
  while IFS=$'\t' read -r t name _ _ line; do
    [ "$t" = table ] || continue
    valid_columns "$line" || { CHECK_REASON="inconsistent: invalid column list for $name in tables.tsv"; return 6; }
  done <<<"$tsv"
  return 0
}

# Entries of a backup directory, newest first, as "<sortkey> <kind> <path>"; kind = set | tmp |
# legacy | work (.restore-work.* of a restore test). A link is listed under what its NAME says, so
# that check_set reports it UNSAFE. Fails when the directory cannot be listed.
list_entries() { # dir
  local d="$1" out t name
  out="$(list_dir "$d" '%y')" || return 1
  while IFS=' ' read -r t name; do
    [ -n "$t" ] || continue
    case "$t" in d|l|f) ;; *) continue ;; esac
    if [[ "$name" == aegis-* ]] && [[ "${name#aegis-}" =~ $SET_ID_RE ]] && [ "$t" != f ]; then
      echo "${name#aegis-} set $d/$name"
    elif [[ "$name" == .tmp-aegis-* ]] && [[ "${name#.tmp-aegis-}" =~ $SET_ID_RE ]] && [ "$t" != f ]; then
      echo "${name#.tmp-aegis-} tmp $d/$name"
    elif [[ "$name" == aegis-*.dump ]] && [ "${#name}" = 27 ] && [[ "${name:6:16}" =~ $LEGACY_STAMP_RE ]] && [ "$t" != d ]; then
      echo "${name:6:16} legacy $d/$name"
    elif [[ "$name" == .restore-work.* ]]; then
      echo "0 work $d/$name"
    fi
  done <<<"$out" | LC_ALL=C sort -r
}

# The databases named by the sets of a directory whose manifest could be trusted (codes 0 and 1),
# one per line, sorted, unique.
set_databases() { # entries-text
  local key kind path rc
  while read -r key kind path; do
    [ "$kind" = set ] || continue
    rc=0; check_set "$path" "$key" || rc=$?
    if [ "$rc" = 0 ] || [ "$rc" = 1 ]; then printf '%s\n' "$CHECK_DB"; fi
  done <<<"$1" | LC_ALL=C sort -u
}

# The database status / verify / restore-test look at: BACKUP_DATABASE if set, otherwise the only
# database the directory holds (empty if none). Exit 2 on several databases without a choice.
select_database() { # entries-text
  local dbs n
  if [ -n "${BACKUP_DATABASE:-}" ]; then
    [[ "$BACKUP_DATABASE" =~ $IDENT_RE ]] || fail "BACKUP_DATABASE is not a plain identifier" 2
    printf '%s' "$BACKUP_DATABASE"; return 0
  fi
  dbs="$(set_databases "$1")" || fail "cannot classify the sets" 1
  n=$(grep -c . <<<"$dbs" || true)
  [ "$n" -le 1 ] || fail "the directory holds backups of several databases ($(tr '\n' ' ' <<<"$dbs")): set BACKUP_DATABASE to choose one" 2
  printf '%s' "$dbs"
}
