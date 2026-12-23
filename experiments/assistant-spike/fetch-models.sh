#!/usr/bin/env bash
# One-time, checksum-verified download of the Stage 11 spike models into deploy/models/ (gitignored).
# Every file is pinned in models.lock (Hugging Face revision + size + sha256, or git blob sha1 for
# small non-LFS files). A file is downloaded to <dest>.part, checked, and only then renamed; a
# mismatch deletes the .part and exits non-zero. Already verified files are skipped (re-verified).
# After this, nothing in the spike touches the network.
# Another lock file (paths under deploy/models/ as well): LOCK=voice/models.lock fetch-models.sh
set -euo pipefail

here=$(cd "$(dirname "$0")" && pwd)
root=$(cd "$here/../.." && pwd)
out="$root/deploy/models"
lock=${LOCK:-$here/models.lock}
mkdir -p "$out"

git_sha1() { # git blob id: sha1("blob <size>\0" + content)
  local f=$1
  { printf 'blob %s\0' "$(stat -c %s "$f")"; cat "$f"; } | sha1sum | cut -d' ' -f1
}

verify() { # verify <file> <algo> <hash> <size>
  local f=$1 algo=$2 want=$3 size=$4 got
  [[ $(stat -c %s "$f") == "$size" ]] || { echo "size mismatch: $f ($(stat -c %s "$f") != $size)"; return 1; }
  case $algo in
    sha256) got=$(sha256sum "$f" | cut -d' ' -f1) ;;
    gitsha1) got=$(git_sha1 "$f") ;;
    *) echo "unknown algo $algo"; return 1 ;;
  esac
  [[ $got == "$want" ]] || { echo "checksum mismatch: $f ($algo $got != $want)"; return 1; }
}

only=${1:-}
grep -v '^#' "$lock" | while read -r hash algo size dest url; do
  [[ -z $hash ]] && continue
  [[ -n $only && $dest != "$only"/* ]] && continue
  f="$out/$dest"
  mkdir -p "$(dirname "$f")"
  if [[ -f $f ]]; then
    verify "$f" "$algo" "$hash" "$size" && { echo "ok (cached) $dest"; continue; }
    echo "re-downloading $dest"; rm -f "$f"
  fi
  echo "downloading $dest ($size bytes)"
  # a .part that is already complete would make 'curl -C -' fail with HTTP 416: verify it first
  if [ "$(stat -c %s "$f.part" 2>/dev/null || echo 0)" != "$size" ]; then
    curl -fL --proto '=https' --proto-redir '=https' --retry 5 --retry-delay 5 -C - -o "$f.part" "$url"
  fi
  if verify "$f.part" "$algo" "$hash" "$size"; then
    mv "$f.part" "$f"; echo "ok $dest"
  else
    rm -f "$f.part"; exit 1
  fi
done
