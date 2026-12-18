# shellcheck shell=bash
# Shared helpers of scripts/backup.sh, backup-verify.sh, backup-status.sh and restore-test.sh
# (Stage 12c, docs/backup.md "Format"). Sourced from the repository root, never run on its own.
# Nothing here prints database contents, password hashes or secrets.

BACKUP_FORMAT="aegis-backup/1"
COMPOSE=(docker compose --env-file .env -f deploy/docker-compose.yml)
SET_ID_RE='^[0-9]{8}T[0-9]{6}Z-[0-9a-f]{6}$'
LEGACY_STAMP_RE='^[0-9]{8}T[0-9]{6}Z$'
IDENT_RE='^[a-z_][a-z0-9_]*$'
REQUIRED_KEYS=(format id created_utc database git_commit git_dirty postgres_version postgres_version_num
  postgres_image alembic_revision timezone service_roles assistant_role table_count row_count
  sequence_count dump_seconds)

fail() { echo "${PROG:-backup}: $1" >&2; exit "${2:-1}"; }

# .env is compose dotenv syntax, not shell: read only the key asked for, never `source` it.
envval() { [ -f .env ] && grep -E "^$1=" .env | tail -1 | cut -d= -f2- | sed -e 's/^["\x27]//' -e 's/["\x27]$//' || true; }

# A path argument as the caller meant it (scripts cd to the repository root first): relative paths
# are taken from the caller's directory when they exist there. Ids and empty values pass unchanged.
caller_path() {
  case "$1" in ''|/*) printf '%s' "$1" ;; *) if [ -e "${CALLER_PWD:-.}/$1" ]; then printf '%s' "${CALLER_PWD:-.}/$1"; else printf '%s' "$1"; fi ;; esac
}

backup_dir() { local d="${BACKUP_DIR:-$(envval BACKUP_DIR)}"; printf '%s' "${d:-backups}"; }

# A whole number >= min, from the environment, then .env, then the default.
int_setting() { # name default min
  local v="${!1:-$(envval "$1")}"; v="${v:-$2}"
  case "$v" in ''|*[!0-9]*) fail "$1 must be a whole number >= $3" 2;; esac
  [ "$v" -ge "$3" ] || fail "$1 must be a whole number >= $3" 2
  printf '%s' "$v"
}

# 20261218T134940Z(-abcdef) -> seconds since the epoch (UTC).
stamp_epoch() {
  local s="${1%%-*}"
  date -u -d "${s:0:4}-${s:4:2}-${s:6:2} ${s:9:2}:${s:11:2}:${s:13:2}" +%s
}

sha256_of() { sha256sum -- "$1" | cut -c1-64; }

# The one value of a key in a manifest (fails unless it occurs exactly once).
manifest_get() { # manifest key
  awk -v k="$2" 'index($0, k "=") == 1 { n++; v = substr($0, length(k) + 2) }
    END { if (n != 1) exit 1; print v }' "$1"
}

# The pinned PostgreSQL image for a backup: the exact image id recorded in the manifest, else the
# image the live db container runs, else the local postgres:<major> tag; it must be present locally
# (nothing is pulled) and its PG_MAJOR must be the backup's major version.
resolve_image() { # manifest
  local want major cand id
  want="$(manifest_get "$1" postgres_image)"
  major=$(( $(manifest_get "$1" postgres_version_num) / 10000 ))
  for cand in "$want" "$(docker inspect --format '{{.Image}}' "$("${COMPOSE[@]}" ps -q db 2>/dev/null | head -1)" 2>/dev/null || true)" "postgres:$major"; do
    [ -n "$cand" ] || continue
    id="$(docker image inspect --format '{{.Id}}' "$cand" 2>/dev/null)" || continue
    if docker image inspect --format '{{range .Config.Env}}{{println .}}{{end}}' "$id" | grep -qx "PG_MAJOR=$major"; then
      printf '%s' "$id"; return 0
    fi
  done
  echo "${PROG:-backup}: no local PostgreSQL $major image (nothing is pulled)" >&2
  return 1
}

# Checks one backup set (a directory BACKUP_DIR/aegis-<id> or its temporary twin) without any database:
# manifest syntax, required keys, the exact file list, sizes, SHA-256, permissions and internal
# consistency. Prints the first problem to stderr. Returns 0 valid, 1 corrupted/inconsistent,
# 3 incomplete (no manifest), 4 contents intact but unsafe (loose permissions or a stray file): not
# valid either, but retention keeps such a set (a chmod or a copy must not cost a backup).
check_set() { # dir id
  local dir="$1" id="$2" m="$1/MANIFEST" key line name size sum n expected f mode hygiene=""
  [ -d "$dir" ] || { echo "not a directory: $dir" >&2; return 1; }
  [[ "$id" =~ $SET_ID_RE ]] || { echo "bad backup id: $id" >&2; return 1; }
  [ -e "$m" ] || { echo "incomplete: no MANIFEST in $dir" >&2; return 3; }
  [ -f "$m" ] && [ ! -L "$m" ] || { echo "MANIFEST is not a regular file" >&2; return 1; }
  [ "$(head -1 "$m")" = "format=$BACKUP_FORMAT" ] || { echo "invalid manifest: first line is not format=$BACKUP_FORMAT" >&2; return 1; }
  if grep -vqE '^[a-z_]+=[^[:cntrl:]]*$' "$m"; then echo "invalid manifest: malformed line" >&2; return 1; fi
  for key in "${REQUIRED_KEYS[@]}"; do
    manifest_get "$m" "$key" >/dev/null || { echo "invalid manifest: key $key missing or repeated" >&2; return 1; }
  done
  [ "$(manifest_get "$m" id)" = "$id" ] || { echo "inconsistent: manifest id differs from the directory name" >&2; return 1; }
  local s="${id%%-*}"
  [ "$(manifest_get "$m" created_utc)" = "${s:0:4}-${s:4:2}-${s:6:2}T${s:9:2}:${s:11:2}:${s:13:2}Z" ] \
    || { echo "inconsistent: created_utc differs from the id" >&2; return 1; }
  [[ "$(manifest_get "$m" database)" =~ $IDENT_RE ]] || { echo "invalid manifest: database" >&2; return 1; }
  [[ "$(manifest_get "$m" alembic_revision)" =~ ^[0-9a-z_]+$ ]] || { echo "invalid manifest: alembic_revision" >&2; return 1; }
  [[ "$(manifest_get "$m" postgres_version_num)" =~ ^[0-9]{6}$ ]] || { echo "invalid manifest: postgres_version_num" >&2; return 1; }
  [[ "$(manifest_get "$m" postgres_image)" =~ ^sha256:[0-9a-f]{64}$ ]] || { echo "invalid manifest: postgres_image" >&2; return 1; }

  expected="aegis-$id.dump aegis-globals-$id.sql tables.tsv privileges.txt"
  n=$(grep -c '^file=' "$m" || true)
  [ "$n" -eq 4 ] || { echo "invalid manifest: expected 4 file entries, found $n" >&2; return 1; }
  while IFS= read -r line; do
    line="${line#file=}"
    read -r name size sum extra <<<"$line"
    [ -z "${extra:-}" ] && [[ "$size" =~ ^[0-9]+$ ]] && [[ "$sum" =~ ^[0-9a-f]{64}$ ]] \
      || { echo "invalid manifest: bad file entry" >&2; return 1; }
    [[ " $expected " == *" $name "* ]] || { echo "invalid manifest: unexpected file entry $name" >&2; return 1; }
    f="$dir/$name"
    [ -e "$f" ] || { echo "missing component: $name" >&2; return 1; }
    [ -f "$f" ] && [ ! -L "$f" ] || { echo "not a regular file: $name" >&2; return 1; }
    [ "$(stat -c %s -- "$f")" = "$size" ] || { echo "size mismatch (truncated or altered): $name" >&2; return 1; }
    [ "$(sha256_of "$f")" = "$sum" ] || { echo "checksum mismatch (corrupted): $name" >&2; return 1; }
    mode=$(stat -c %a -- "$f")
    [ "$mode" = 600 ] || [ "$mode" = 400 ] || hygiene="${hygiene:-unsafe permissions $mode on $name (expected 600 or 400)}"
  done < <(grep '^file=' "$m")
  for name in $expected; do
    [ "$(grep -c "^file=$name " "$m")" = 1 ] || { echo "invalid manifest: no single entry for $name" >&2; return 1; }
  done
  # Nothing else may be in a set: a stray file means it was altered after publication.
  for f in "$dir"/* "$dir"/.[!.]*; do
    [ -e "$f" ] || continue
    name="${f##*/}"
    [ "$name" = MANIFEST ] || [[ " $expected " == *" $name "* ]] || hygiene="${hygiene:-unexpected file $name}"
  done

  local g="$dir/aegis-globals-$id.sql"
  [ "$(sed -n 2p "$g")" = "-- PostgreSQL database cluster dump" ] \
    && grep -qx -- "-- PostgreSQL database cluster dump complete" "$g" \
    || { echo "globals file is not a complete pg_dumpall output" >&2; return 1; }
  [ -s "$dir/privileges.txt" ] || { echo "privileges.txt is empty" >&2; return 1; }
  # tables.tsv: table<TAB>name<TAB>rows<TAB>sha256<TAB>columns | sequence<TAB>name<TAB>last_value<TAB>is_called
  awk -F'\t' -v tc="$(manifest_get "$m" table_count)" -v rc="$(manifest_get "$m" row_count)" \
      -v sc="$(manifest_get "$m" sequence_count)" '
    ($1 == "table" || $1 == "sequence") { if (seen[$2]++) bad = 1 }
    $1 == "table" && NF == 5 && $2 ~ /^[a-z_][a-z0-9_]*\.[a-z_][a-z0-9_]*$/ && $3 ~ /^[0-9]+$/ && $4 ~ /^[0-9a-f]{64}$/ { t++; r += $3; next }
    $1 == "sequence" && NF == 4 && $2 ~ /^[a-z_][a-z0-9_]*\.[a-z_][a-z0-9_]*$/ && $3 ~ /^-?[0-9]+$/ && ($4 == "true" || $4 == "false") { s++; next }
    { bad = 1 }
    END { exit (bad || t == 0 || t != tc || r != rc || s != sc) ? 1 : 0 }' "$dir/tables.tsv" \
    || { echo "inconsistent: tables.tsv does not match the manifest" >&2; return 1; }
  [ -z "$hygiene" ] || { echo "$hygiene" >&2; return 4; }
  return 0
}

# Backup entries of a directory, newest first, as "<sortkey> <kind> <path>": kind = set | tmp | legacy.
list_entries() { # dir
  local d="$1" f name s
  for f in "$d"/aegis-* "$d"/.tmp-aegis-*; do
    [ -e "$f" ] || continue
    name="${f##*/}"
    if [ -d "$f" ] && [[ "$name" == aegis-* ]] && [[ "${name#aegis-}" =~ $SET_ID_RE ]]; then
      echo "${name#aegis-} set $f"
    elif [ -d "$f" ] && [[ "$name" == .tmp-aegis-* ]] && [[ "${name#.tmp-aegis-}" =~ $SET_ID_RE ]]; then
      echo "${name#.tmp-aegis-} tmp $f"
    elif [ -f "$f" ] && [[ "$name" == aegis-*.dump ]] && [[ "${name:6:16}" =~ $LEGACY_STAMP_RE ]] && [ "${#name}" = 27 ]; then
      echo "${name:6:16} legacy $f"
    fi
  done | sort -r
}
