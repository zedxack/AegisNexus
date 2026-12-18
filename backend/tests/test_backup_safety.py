"""Stage 12c B1.1: deletion safety, database scoping, path safety and exit codes of the backup
scripts, with SYNTHETIC sets and a stub `docker` (no container, no database: MOCK results, unlike
test_backup_scripts.py). The scripts run from a disposable copy of scripts/ with its own .env, so
the repository's .env and backups/ are never read or written; a snapshot of backups/ (names, sizes,
modes, mtimes; no contents) is compared at the end. AEGIS_BACKUP_SCRIPTS_ROOT=<dir holding scripts/>
runs the same tests against another copy of the scripts (the pre-fix ones, for old-fail evidence).
"""

import fcntl
import hashlib
import os
import re
import shutil
import stat
import subprocess
from collections.abc import Iterator
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path

import pytest

REPO = Path(__file__).resolve().parents[2]
SCRIPTS_ROOT = Path(os.environ.get("AEGIS_BACKUP_SCRIPTS_ROOT", str(REPO)))
IMAGE = "sha256:" + "ab" * 32
MAIN_DB, TEST_DB = "aegisnexus", "testdb"  # the stub's POSTGRES_DB, and a second database
OLD_ID = "20200103T000000Z-bbbbb1"
LEAK = "STUB-LEAK"  # in every stub error text: must never reach the scripts' output

STUB_DOCKER = r"""#!/usr/bin/env bash
# Synthetic docker: answers the calls of scripts/backup*.sh and restore-test.sh up to the restore
# volume. STUB_FAIL=<stage> fails that stage with a text that must never be shown;
# STUB_MISSING_DB=<name> fails every connection to that database.
a="$*"
if [ -n "${STUB_DOCKER_LOG:-}" ]; then printf '%s\n' "$a" >> "$STUB_DOCKER_LOG"; fi
case "$a" in
  "volume create "*)
    [ "${STUB_VOLUME_COLLISION:-}" = yes ] && exit 0
    exit 1 ;;
  "volume inspect "*)
    [ "${STUB_VOLUME_COLLISION:-}" = yes ] && { echo another-run; exit 0; }
    exit 1 ;;
  *'printf %s "$POSTGRES_DB"'*) stage=lookup ;;
  *pg_dumpall*) stage=globals ;;
  *"pg_dump -Fc"*) stage=pg_dump ;;
  *"pg_restore --data-only"*) stage=readback ;;
  *"pg_restore --list"*) stage=toc ;;
  *exclude_role=*) stage=fingerprint ;;
  *server_version*) stage=meta ;;
  *"SELECT 1"*) stage=connect ;;
  "compose "*" ps -q db") stage=ps ;;
  "inspect --format {{.Image}} "*) stage=inspect ;;
  "image inspect --format {{.Id}} "*) stage=image ;;
  "image inspect "*) stage=image_env ;;
  "ps -aq "*|"volume ls "*) exit 0 ;;
  *) echo "stub docker: unsupported call" >&2; exit 1 ;;
esac
if [ "${STUB_FAIL:-}" = "$stage" ]; then
  echo "ERROR: STUB-LEAK SELECT password_hash FROM users WHERE token = 'secret-value'" >&2; exit 3
fi
case "$stage" in connect|fingerprint|meta|pg_dump)
  if [ -n "${STUB_MISSING_DB:-}" ] && [[ " $a " == *" $STUB_MISSING_DB "* ]]; then
    echo "psql: error: FATAL: database \"$STUB_MISSING_DB\" does not exist STUB-LEAK" >&2; exit 2
  fi ;;
esac
case "$stage" in
  lookup) printf %s "${STUB_DEFAULT_DB:-aegisnexus}" ;;
  connect) echo 1 ;;
  fingerprint)
    cat > /dev/null
    previous=
    for arg in "$@"; do
      if [ "$previous" = _ ]; then
        printf 'database %s owner=stub_role\nrole stub_role login=true\n' "$arg"
        break
      fi
      previous=$arg
    done ;;
  meta) echo "18.7 (stub)|180007|UTC|0015_stub" ;;
  pg_dump) printf '%s\n' STUBDUMP "3916; 1262 16384 DATABASE - ${@: -1} aegis" \
      "10; 0 0 TABLE DATA public t aegis" "11; 0 0 SEQUENCE SET public t_id_seq aegis" ;;
  globals) printf -- '%s\n' -- "-- PostgreSQL database cluster dump" -- "" \
      "CREATE ROLE stub_role;" "" -- "-- PostgreSQL database cluster dump complete" -- "" ;;
  readback) cat > /dev/null; printf 'COPY public.t (id, name) FROM stdin;\n1\tx\n\\.\n\n'
      echo "SELECT pg_catalog.setval('public.t_id_seq', 5, true);" ;;
  toc) tail -n +2 ;;
  ps) echo stubdb0 ;;
  inspect|image) echo "sha256:ABIMAGE" ;;
  image_env) echo "PG_MAJOR=18" ;;
esac
""".replace("ABIMAGE", "ab" * 32)

# Fails like an I/O error, only for an argument containing $STUB_<TOOL>_FAIL; else the real tool.
WRAPPER = r"""#!/usr/bin/env bash
if [ -n "${STUB_TOOL_FAIL:-}" ]; then
  for x in "$@"; do
    case "$x" in *"$STUB_TOOL_FAIL"*) echo "TOOL: $x: Input/output error" >&2; exit 1 ;; esac
  done
fi
exec /usr/bin/TOOL "$@"
"""

GLOBALS = (
    "--\n-- PostgreSQL database cluster dump\n--\n\nCREATE ROLE stub_role;\n\n"
    "--\n-- PostgreSQL database cluster dump complete\n--\n\n"
)


@dataclass
class Ctx:
    base: Path
    root: Path
    bin: Path
    outside: Path
    ops: Path


def _tree_snapshot(d: Path) -> list[tuple[str, int, int, int]]:
    """Metadata only (never contents) of a directory and one level below."""
    out: list[tuple[str, int, int, int]] = []
    if not d.exists():
        return out
    for p in sorted(d.iterdir()):
        st = p.lstat()
        out.append((p.name, st.st_size, st.st_mode, st.st_mtime_ns))
        if stat.S_ISDIR(st.st_mode) and os.access(p, os.R_OK | os.X_OK):
            for q in sorted(p.iterdir()):
                qs = q.lstat()
                out.append((f"{p.name}/{q.name}", qs.st_size, qs.st_mode, qs.st_mtime_ns))
    return out


def _make_writable(d: Path) -> None:
    for dirpath, dirnames, _ in os.walk(d):
        for n in dirnames:
            p = Path(dirpath) / n
            if not p.is_symlink():
                p.chmod(0o700)


@pytest.fixture(scope="module")
def ctx(tmp_path_factory: pytest.TempPathFactory) -> Iterator[Ctx]:
    real_backups = REPO / "backups"
    before = _tree_snapshot(real_backups)
    base = tmp_path_factory.mktemp("backup-safety")
    base.chmod(0o700)
    root, binp, outside = base / "root", base / "bin", base / "outside"
    shutil.copytree(SCRIPTS_ROOT / "scripts", root / "scripts")
    ops = base / "ops-backups"
    (root / ".env").write_text(f"BACKUP_DIR={ops}\n")
    binp.mkdir()
    (binp / "docker").write_text(STUB_DOCKER)
    for tool in ("sha256sum", "cat"):
        wrapper = WRAPPER.replace("STUB_TOOL_FAIL", f"STUB_{tool.upper()}_FAIL")
        (binp / tool).write_text(wrapper.replace("TOOL", tool))
    for f in binp.iterdir():
        f.chmod(0o755)
    outside.mkdir()
    (outside / "sentinel.txt").write_text("protected\n")
    c = Ctx(base, root, binp, outside, ops)
    yield c
    assert (outside / "sentinel.txt").read_text() == "protected\n"
    _make_writable(base)
    shutil.rmtree(base)
    assert not base.exists()  # every synthetic fixture is gone
    assert _tree_snapshot(real_backups) == before  # the real backups were not touched


def run(
    c: Ctx, script: str, bdir: Path, *args: str, **extra: str | None
) -> subprocess.CompletedProcess[str]:
    env = {
        k: v
        for k, v in os.environ.items()
        if not k.startswith(("POSTGRES_", "BACKUP_", "STUB_", "ASSISTANT_", "RESTORE_TEST_"))
    }
    env.update(
        PATH=f"{c.bin}:{env.get('PATH', '/usr/bin:/bin')}",
        BACKUP_DIR=str(bdir),
        BACKUP_KEEP_DAYS="14",
        BACKUP_KEEP_MIN="3",
        BACKUP_MAX_AGE_HOURS="26",
    )
    for k, v in extra.items():
        if v is None:
            env.pop(k, None)
        else:
            env[k] = v
    r = subprocess.run(
        [str(c.root / "scripts" / script), *args],
        cwd=c.root,
        env=env,
        stdin=subprocess.DEVNULL,
        capture_output=True,
        text=True,
        timeout=120,
        check=False,
    )
    assert LEAK not in r.stdout + r.stderr, "a raw tool error reached the output"
    return r


def _sha(b: bytes) -> str:
    return hashlib.sha256(b).hexdigest()


def write_manifest(d: Path, sid: str, db: str | None, *, drop: tuple[str, ...] = ()) -> None:
    s = sid.split("-")[0]
    keys = {
        "format": "aegis-backup/1",
        "id": sid,
        "created_utc": f"{s[0:4]}-{s[4:6]}-{s[6:8]}T{s[9:11]}:{s[11:13]}:{s[13:15]}Z",
        "database": db,
        "git_commit": "unknown",
        "git_dirty": "unknown",
        "postgres_version": "18.7 (stub)",
        "postgres_version_num": "180007",
        "postgres_image": IMAGE,
        "alembic_revision": "0015_stub",
        "timezone": "UTC",
        "service_roles": "aegis_backend,aegis_analyzer,aegis_responder,aegis_assistant",
        "assistant_role": "aegis_assistant",
        "table_count": "1",
        "row_count": "1",
        "sequence_count": "1",
        "dump_seconds": "0.1",
    }
    lines = [f"{k}={v}" for k, v in keys.items() if k not in drop and v is not None]
    for name in (f"aegis-{sid}.dump", f"aegis-globals-{sid}.sql", "tables.tsv", "privileges.txt"):
        p = d / name
        if p.is_symlink() or not p.exists():
            continue
        b = p.read_bytes()
        lines.append(f"file={name} {len(b)} {_sha(b)}")
    m = d / "MANIFEST"
    if m.exists():
        m.chmod(0o600)
    m.write_text("\n".join(lines) + "\n")
    m.chmod(0o600)


def make_set(bdir: Path, sid: str, db: str = MAIN_DB, *, cols: str = "id, name") -> Path:
    """A set exactly as the stubbed backup.sh writes it (accepted by the pre-fix check_set too)."""
    bdir.mkdir(mode=0o700, parents=True, exist_ok=True)
    d = bdir / f"aegis-{sid}"
    d.mkdir(mode=0o700)
    files = {
        f"aegis-{sid}.dump": (
            f"STUBDUMP\n3916; 1262 16384 DATABASE - {db} aegis\n10; 0 0 TABLE DATA public t aegis\n"
            "11; 0 0 SEQUENCE SET public t_id_seq aegis\n"
        ),
        f"aegis-globals-{sid}.sql": GLOBALS,
        "tables.tsv": (
            f"table\tpublic.t\t1\t{_sha(b'1' + bytes([9]) + b'x' + bytes([10]))}\t{cols}\n"
            "sequence\tpublic.t_id_seq\t5\ttrue\n"
        ),
        "privileges.txt": f"database {db} owner=stub_role\nrole stub_role login=true\n",
    }
    for name, text in files.items():
        (d / name).write_text(text)
        (d / name).chmod(0o600)
    write_manifest(d, sid, db)
    return d


def now_id(suffix: str) -> str:
    return datetime.now(UTC).strftime("%Y%m%dT%H%M%SZ") + "-" + suffix


def sets(d: Path) -> list[str]:
    return sorted(
        p.name for p in d.iterdir() if re.fullmatch(r"aegis-\d{8}T\d{6}Z-[0-9a-f]{6}", p.name)
    )


def file_hashes(d: Path) -> dict[str, str]:
    return {p.name: _sha(p.read_bytes()) for p in sorted(d.iterdir())}


def flip(p: Path, offset: int = 3) -> None:
    mode = p.stat().st_mode
    p.chmod(0o600)
    b = bytearray(p.read_bytes())
    b[offset] ^= 0x01
    p.write_bytes(bytes(b))
    p.chmod(stat.S_IMODE(mode))


def new_dir(c: Ctx, name: str) -> Path:
    d = c.base / "t" / name
    d.parent.mkdir(mode=0o700, exist_ok=True)
    return d


# --- A. Positive evidence before deletion ----------------------------------------------------


def test_failed_checksum_read_never_deletes_a_recoverable_set(ctx: Ctx) -> None:
    d = new_dir(ctx, "a-failed-read")
    old = make_set(d, OLD_ID)
    # before any fault: a valid (stale) set that verifies
    r = run(ctx, "backup-status.sh", d)
    assert r.returncode == 4 and "status: STALE" in r.stdout, r.stdout + r.stderr
    assert run(ctx, "backup-verify.sh", d, str(old)).returncode == 0
    original = file_hashes(old)
    r = run(
        ctx,
        "backup.sh",
        d,
        BACKUP_KEEP_MIN="3",
        BACKUP_KEEP_DAYS="1",
        STUB_SHA256SUM_FAIL=f"aegis-{OLD_ID}.dump",  # read error on the OLD dump only
    )
    assert old.exists(), "a set whose checksum could not be READ was deleted as corrupted"
    assert r.returncode == 4 and "retention ABORTED" in r.stderr and "IS published" in r.stderr, r
    assert len(sets(d)) == 2
    assert file_hashes(old) == original
    assert run(ctx, "backup-verify.sh", d, str(old)).returncode == 0  # fault removed: still good


def test_genuine_checksum_mismatch_is_still_pruned(ctx: Ctx) -> None:
    d = new_dir(ctx, "a-corrupted")
    old = make_set(d, OLD_ID)
    flip(old / f"aegis-{OLD_ID}.dump")  # same size, different bytes: proven damage
    r = run(ctx, "backup-status.sh", d)
    assert r.returncode == 5 and "checksum mismatch" in r.stdout, r.stdout
    r = run(ctx, "backup.sh", d, BACKUP_KEEP_MIN="3", BACKUP_KEEP_DAYS="1")
    assert r.returncode == 0 and "removed corrupted set" in r.stdout, r.stdout + r.stderr
    assert not old.exists() and len(sets(d)) == 1


def test_normal_pruning_and_keep_min(ctx: Ctx) -> None:
    d = new_dir(ctx, "a-normal")
    olds = [make_set(d, f"2020010{i}T000000Z-aaaaa{i}") for i in (1, 2, 3)]
    r = run(ctx, "backup.sh", d, BACKUP_KEEP_MIN="2", BACKUP_KEEP_DAYS="1")
    assert r.returncode == 0, r.stderr
    # newest two valid kept (the new one + the newest old one); the two oldest go
    assert [p.exists() for p in olds] == [False, False, True]
    assert len(sets(d)) == 2


def test_stale_but_restorable_set_is_kept(ctx: Ctx) -> None:
    d = new_dir(ctx, "a-stale")
    old = make_set(d, OLD_ID)
    r = run(ctx, "backup.sh", d, BACKUP_KEEP_MIN="3", BACKUP_KEEP_DAYS="1")
    assert r.returncode == 0 and old.exists() and len(sets(d)) == 2, r.stderr


def test_empty_and_missing_directories(ctx: Ctx) -> None:
    d = new_dir(ctx, "a-empty")
    assert run(ctx, "backup-status.sh", d).returncode == 3  # missing: NO_BACKUP
    assert run(ctx, "backup-verify.sh", d).returncode == 3
    d.mkdir(mode=0o700)
    assert run(ctx, "backup-status.sh", d).returncode == 3  # empty: NO_BACKUP
    r = run(ctx, "backup.sh", d)
    assert r.returncode == 0 and len(sets(d)) == 1, r.stderr
    r = run(ctx, "backup-status.sh", d)
    assert r.returncode == 0 and "status: VALID" in r.stdout, r.stdout


def test_published_set_is_complete_and_private(ctx: Ctx) -> None:
    d = new_dir(ctx, "a-published")
    r = run(ctx, "backup.sh", d)
    assert r.returncode == 0, r.stderr
    (name,) = sets(d)
    s = d / name
    assert stat.S_IMODE(d.stat().st_mode) == 0o700 and stat.S_IMODE(s.stat().st_mode) == 0o700
    assert all(stat.S_IMODE(p.stat().st_mode) == 0o600 for p in s.iterdir())
    assert "database=aegisnexus" in (s / "MANIFEST").read_text()
    assert not [p for p in d.iterdir() if p.name.startswith(".tmp-aegis-")]
    assert run(ctx, "backup-verify.sh", d).returncode == 0


# --- B. Each database's backups are independent ---------------------------------------------


def test_other_database_sets_are_never_pruned(ctx: Ctx) -> None:
    d = new_dir(ctx, "b-main-then-test")
    main = make_set(d, "20200101T000000Z-aaaaa1", MAIN_DB)
    for _ in range(3):
        r = run(
            ctx, "backup.sh", d, BACKUP_DATABASE=TEST_DB, BACKUP_KEEP_MIN="3", BACKUP_KEEP_DAYS="1"
        )
        assert r.returncode == 0, r.stderr
    assert main.exists(), "the last backup of another database was pruned"
    assert len(sets(d)) == 4


def test_other_database_sets_are_never_pruned_reverse(ctx: Ctx) -> None:
    d = new_dir(ctx, "b-test-then-main")
    other = make_set(d, "20200101T000000Z-aaaaa1", TEST_DB)
    for _ in range(3):
        r = run(ctx, "backup.sh", d, BACKUP_KEEP_MIN="3", BACKUP_KEEP_DAYS="1")
        assert r.returncode == 0, r.stderr
    assert other.exists() and len(sets(d)) == 4


def test_mislabeled_database_is_never_pruned(ctx: Ctx) -> None:
    d = new_dir(ctx, "b-mislabeled")
    other = make_set(d, OLD_ID, TEST_DB)
    write_manifest(other, OLD_ID, MAIN_DB)
    r = run(ctx, "backup-status.sh", d)
    assert r.returncode == 9 and "status: INVALID" in r.stdout, r
    assert "does not identify the manifest database" in r.stdout, r
    original = file_hashes(other)
    r = run(ctx, "backup.sh", d, BACKUP_KEEP_MIN="1", BACKUP_KEEP_DAYS="1")
    assert r.returncode == 0 and f"retention keeps {other.name}" in r.stdout, r
    assert file_hashes(other) == original


def test_restore_does_not_mount_or_remove_a_preexisting_volume(ctx: Ctx) -> None:
    d = new_dir(ctx, "b-volume-collision")
    source = make_set(d, now_id("aaaaa8"))
    log = ctx.base / "docker-volume-collision.log"
    r = run(
        ctx,
        "restore-test.sh",
        d,
        str(source),
        STUB_VOLUME_COLLISION="yes",
        STUB_DOCKER_LOG=str(log),
    )
    assert r.returncode == 1 and "could not confirm ownership of the restore volume" in r.stderr, r
    calls = log.read_text().splitlines()
    assert any(call.startswith("volume create ") for call in calls), calls
    assert not any(call.startswith(("create ", "start ", "rm ", "volume rm ")) for call in calls)


def _mixed(ctx: Ctx, name: str) -> tuple[Path, Path, Path]:
    d = new_dir(ctx, name)
    main = make_set(d, "20200101T000000Z-aaaaa1", MAIN_DB)  # stale
    test = make_set(d, now_id("bbbbb2"), TEST_DB)  # fresh, newest
    return d, main, test


def test_status_never_presents_another_database_as_healthy(ctx: Ctx) -> None:
    d, main, test = _mixed(ctx, "b-status")
    r = run(ctx, "backup-status.sh", d)
    assert r.returncode == 2 and "several databases" in r.stderr, r.stdout + r.stderr
    r = run(ctx, "backup-status.sh", d, BACKUP_DATABASE=MAIN_DB)
    assert r.returncode == 4 and "status: STALE" in r.stdout and "OTHER_DB" in r.stdout, r.stdout
    r = run(ctx, "backup-status.sh", d, BACKUP_DATABASE=TEST_DB)
    assert r.returncode == 0 and "status: VALID" in r.stdout, r.stdout


def test_verify_and_restore_selection_in_a_mixed_directory(ctx: Ctx) -> None:
    d, main, test = _mixed(ctx, "b-select")
    assert run(ctx, "backup-verify.sh", d).returncode == 2
    r = run(ctx, "backup-verify.sh", d, BACKUP_DATABASE=MAIN_DB)
    assert r.returncode == 0 and main.name in r.stdout and "database aegisnexus" in r.stdout, r
    # an explicit set of another database than the one asked for is refused
    r = run(ctx, "backup-verify.sh", d, str(test), BACKUP_DATABASE=MAIN_DB)
    assert r.returncode == 1 and "not of BACKUP_DATABASE" in r.stderr, r.stderr
    assert run(ctx, "restore-test.sh", d).returncode == 2
    # The stub cannot create a volume: the run stops there, after choosing its source.
    r = run(ctx, "restore-test.sh", d, BACKUP_DATABASE=MAIN_DB)
    assert f"restore-test: set {main} (database aegisnexus)" in r.stdout, r.stdout + r.stderr
    assert r.returncode == 1 and "could not create the restore volume" in r.stderr, r.stderr
    assert not [p for p in d.iterdir() if p.name.startswith(".restore-work.")]


def test_another_database_cannot_write_into_the_operational_directory(ctx: Ctx) -> None:
    r = run(ctx, "backup.sh", ctx.ops, BACKUP_DATABASE=TEST_DB)
    assert r.returncode == 2 and "its own BACKUP_DIR" in r.stderr, r.stdout + r.stderr
    assert not ctx.ops.exists()


def test_missing_database_metadata_is_never_pruned(ctx: Ctx) -> None:
    d = new_dir(ctx, "b-no-db-key")
    s = make_set(d, OLD_ID)
    write_manifest(s, OLD_ID, None)  # no database= line
    r = run(ctx, "backup-status.sh", d)
    assert r.returncode == 9 and "status: INVALID" in r.stdout, r.stdout
    r = run(ctx, "backup-verify.sh", d, str(s))
    assert r.returncode == 1 and "key database missing" in r.stderr, r.stderr
    r = run(ctx, "backup.sh", d, BACKUP_KEEP_MIN="1", BACKUP_KEEP_DAYS="1")
    assert r.returncode == 0 and s.exists() and f"retention keeps {s.name}" in r.stdout, r


def test_unreadable_metadata_aborts_retention(ctx: Ctx) -> None:
    d = new_dir(ctx, "b-unreadable")
    s = make_set(d, OLD_ID)
    fault = {"STUB_CAT_FAIL": f"aegis-{OLD_ID}/MANIFEST"}
    r = run(ctx, "backup-status.sh", d, **fault)
    assert r.returncode == 10 and "status: UNREADABLE" in r.stdout, r.stdout + r.stderr
    r = run(ctx, "backup.sh", d, BACKUP_KEEP_MIN="1", BACKUP_KEEP_DAYS="1", **fault)
    assert r.returncode == 4 and "retention ABORTED" in r.stderr and s.exists(), r
    assert len(sets(d)) == 2


# --- C. Exact cleanup, path safety, hygiene ---------------------------------------------------


def test_cleanup_removes_only_exact_leftovers_of_ours(ctx: Ctx) -> None:
    d = new_dir(ctx, "c-cleanup")
    d.mkdir(mode=0o700)
    notes = d / ".tmp-aegis-notes"
    notes.mkdir()
    (notes / "notes.txt").write_text("keep me\n")
    (d / ".tmp-aegis-readme").write_text("keep me too\n")
    bad_pid = d / ".tmp-aegis-20200101T000000Z-cccccc"
    bad_pid.mkdir()
    (d / ".tmp-aegis-20200101T000000Z-cccccc.pid").write_text("not-a-pid\n")
    nopid = d / ".tmp-aegis-20200101T000000Z-ffffff"
    nopid.mkdir()
    link = d / ".tmp-aegis-20200101T000000Z-eeeeee"
    link.symlink_to(ctx.outside)
    interrupted = d / ".tmp-aegis-20200101T000000Z-dddddd"
    interrupted.mkdir()
    (interrupted / "aegis-20200101T000000Z-dddddd.dump").write_text("partial")
    (d / ".tmp-aegis-20200101T000000Z-dddddd.pid").write_text("999999999\n")
    r = run(ctx, "backup-status.sh", d)
    assert "interrupted backup" in r.stdout and "malformed process id file" in r.stdout, r.stdout
    r = run(ctx, "backup.sh", d, STUB_FAIL="pg_dump")  # a deliberately failed backup
    assert r.returncode == 1 and "pg_dump failed" in r.stderr, r.stdout + r.stderr
    assert (notes / "notes.txt").read_text() == "keep me\n"
    assert (d / ".tmp-aegis-readme").exists()
    assert bad_pid.is_dir() and (d / ".tmp-aegis-20200101T000000Z-cccccc.pid").exists()
    assert nopid.is_dir() and link.is_symlink()
    assert (ctx.outside / "sentinel.txt").read_text() == "protected\n"
    assert not interrupted.exists() and not (d / ".tmp-aegis-20200101T000000Z-dddddd.pid").exists()
    assert "removed incomplete leftover .tmp-aegis-20200101T000000Z-dddddd" in r.stdout
    assert "kept .tmp-aegis-20200101T000000Z-cccccc" in r.stderr
    assert sets(d) == []


def test_lock_file_is_never_truncated_or_followed(ctx: Ctx) -> None:
    d = new_dir(ctx, "c-lock-link")
    d.mkdir(mode=0o700)
    target = ctx.outside / "lock-target.txt"
    target.write_text("do not truncate\n")
    (d / ".backup.lock").symlink_to(target)
    r = run(ctx, "backup.sh", d)
    assert r.returncode == 2 and "unsafe lock file" in r.stderr, r.stdout + r.stderr
    assert target.read_text() == "do not truncate\n" and sets(d) == []
    d2 = new_dir(ctx, "c-lock-regular")
    d2.mkdir(mode=0o700)
    (d2 / ".backup.lock").write_text("existing\n")
    r = run(ctx, "backup.sh", d2)
    assert r.returncode == 0, r.stderr
    assert (d2 / ".backup.lock").read_text() == "existing\n"


def test_concurrent_backup_gets_75_and_changes_nothing(ctx: Ctx) -> None:
    d = new_dir(ctx, "c-concurrent")
    d.mkdir(mode=0o700)
    fd = os.open(d / ".backup.lock", os.O_CREAT | os.O_RDWR, 0o600)
    try:
        fcntl.flock(fd, fcntl.LOCK_EX)
        r = run(ctx, "backup.sh", d)
    finally:
        os.close(fd)
    assert r.returncode == 75 and "lock held" in r.stderr, r.stdout + r.stderr
    assert sorted(p.name for p in d.iterdir()) == [".backup.lock"]


def test_unsafe_backup_root_is_refused_without_chmod(ctx: Ctx) -> None:
    d = new_dir(ctx, "c-root-0755")
    d.mkdir()
    d.chmod(0o755)
    r = run(ctx, "backup.sh", d)
    assert r.returncode == 2 and "group/other access" in r.stderr, r.stdout + r.stderr
    assert stat.S_IMODE(d.stat().st_mode) == 0o755 and list(d.iterdir()) == []
    assert run(ctx, "backup-status.sh", d).returncode == 8
    link = new_dir(ctx, "c-root-link")
    real = new_dir(ctx, "c-root-real")
    real.mkdir(mode=0o700)
    link.symlink_to(real)
    r = run(ctx, "backup.sh", link)
    assert r.returncode == 2 and "symbolic link" in r.stderr and list(real.iterdir()) == []


def _unsafe(ctx: Ctx, kind: str, s: Path) -> None:
    sid = s.name.removeprefix("aegis-")
    dump = s / f"aegis-{sid}.dump"
    if kind == "manifest-0666":
        (s / "MANIFEST").chmod(0o666)
    elif kind == "setdir-0755":
        s.chmod(0o755)
    elif kind == "symlinked-file":
        copy = ctx.outside / f"tables-{sid}.tsv"
        shutil.copy2(s / "tables.tsv", copy)
        (s / "tables.tsv").unlink()
        (s / "tables.tsv").symlink_to(copy)
    elif kind == "dangling-link":
        (s / ".x").symlink_to(ctx.outside / "no-such-file")
    elif kind == "dotdot-hidden":
        (s / "..hidden").write_text("x")
        (s / "..hidden").chmod(0o600)
    elif kind == "unsafe-and-corrupted":
        flip(dump)
        dump.chmod(0o644)


@pytest.mark.parametrize(
    "kind",
    [
        "manifest-0666",
        "setdir-0755",
        "symlinked-file",
        "dangling-link",
        "dotdot-hidden",
        "unsafe-and-corrupted",
    ],
)
def test_unsafe_sets_are_reported_and_never_pruned(ctx: Ctx, kind: str) -> None:
    d = new_dir(ctx, f"c-unsafe-{kind}")
    s = make_set(d, OLD_ID)
    _unsafe(ctx, kind, s)
    r = run(ctx, "backup-status.sh", d)
    assert r.returncode == 8 and "status: UNSAFE" in r.stdout, (kind, r.stdout, r.stderr)
    r = run(ctx, "backup-verify.sh", d, str(s))
    assert r.returncode == 1 and "UNSAFE" in r.stderr, r.stderr
    r = run(ctx, "backup.sh", d, BACKUP_KEEP_MIN="1", BACKUP_KEEP_DAYS="1")
    assert r.returncode == 0, r.stderr
    assert s.exists() and f"retention keeps {s.name}" in r.stdout, (kind, r.stdout)
    assert (ctx.outside / "sentinel.txt").read_text() == "protected\n"


def test_symlinked_set_directory_is_unsafe(ctx: Ctx) -> None:
    d = new_dir(ctx, "c-set-link")
    d.mkdir(mode=0o700)
    real = make_set(ctx.outside / "real-set-root", OLD_ID)
    (d / real.name).symlink_to(real)
    r = run(ctx, "backup-status.sh", d)
    assert r.returncode == 8 and "symbolic link" in r.stdout, r.stdout
    r = run(ctx, "backup.sh", d, BACKUP_KEEP_MIN="1", BACKUP_KEEP_DAYS="1")
    assert r.returncode == 0 and (d / real.name).is_symlink() and real.exists(), r


def test_read_only_copy_stays_verifiable(ctx: Ctx) -> None:
    d = new_dir(ctx, "c-read-only")
    s = make_set(d, now_id("aaaaa9"))
    for p in s.iterdir():
        p.chmod(0o400)
    s.chmod(0o500)
    r = run(ctx, "backup-status.sh", d)
    assert r.returncode == 0 and "status: VALID" in r.stdout, r.stdout
    assert run(ctx, "backup-verify.sh", d).returncode == 0


def test_restore_work_leftover_is_reported_not_deleted(ctx: Ctx) -> None:
    d = new_dir(ctx, "c-restore-work")
    make_set(d, now_id("aaaaa8"))
    w = d / ".restore-work.Ab12Cd"
    w.mkdir(mode=0o700)
    (w / "1.data").write_text("x")
    r = run(ctx, "backup-status.sh", d)
    assert r.returncode == 0 and "LEFTOVER" in r.stdout and ".restore-work.Ab12Cd" in r.stdout, (
        r.stdout
    )
    assert "1 restore-test leftover(s)" in r.stdout
    assert run(ctx, "backup.sh", d).returncode == 0
    assert (w / "1.data").exists()


# --- Numeric settings and dates -------------------------------------------------------------


@pytest.mark.parametrize("value", ["08", "010", "0", "-1", "1e3", "99999999999999999999"])
def test_invalid_numbers_are_refused_up_front(ctx: Ctx, value: str) -> None:
    d = new_dir(ctx, f"n-{value}")
    s = make_set(d, OLD_ID)  # a valid, stale set
    r = run(ctx, "backup-status.sh", d, BACKUP_MAX_AGE_HOURS=value)
    assert r.returncode == 2 and "BACKUP_MAX_AGE_HOURS" in r.stderr, (value, r.stdout, r.stderr)
    for key in ("BACKUP_KEEP_DAYS", "BACKUP_KEEP_MIN"):
        r = run(ctx, "backup.sh", d, **{key: value})
        assert r.returncode == 2 and key in r.stderr, (key, value, r.stderr)
    assert sets(d) == [s.name]


def test_valid_numbers_are_decimal(ctx: Ctx) -> None:
    d = new_dir(ctx, "n-decimal")
    make_set(d, now_id("aaaaa7"))
    assert run(ctx, "backup-status.sh", d, BACKUP_MAX_AGE_HOURS="9").returncode == 0
    assert run(ctx, "backup-status.sh", d, BACKUP_MAX_AGE_HOURS="876000").returncode == 0
    assert run(ctx, "backup-status.sh", d, BACKUP_MAX_AGE_HOURS="876001").returncode == 2


def test_impossible_date_is_invalid_and_kept(ctx: Ctx) -> None:
    d = new_dir(ctx, "n-bad-date")
    s = make_set(d, "20201399T999999Z-aaaaaa")
    r = run(ctx, "backup-status.sh", d)
    assert r.returncode == 9 and "invalid backup id" in r.stdout, r.stdout + r.stderr
    r = run(ctx, "backup.sh", d, BACKUP_KEEP_MIN="1", BACKUP_KEEP_DAYS="1")
    assert r.returncode == 0 and s.exists(), r.stdout + r.stderr


# --- M2. Operational failures: exit 1, the step named, no raw output --------------------------


@pytest.mark.parametrize(
    ("stage", "message"),
    [
        ("lookup", "database lookup"),
        ("connect", "cannot connect to database"),
        ("fingerprint", "privilege fingerprint failed"),
        ("pg_dump", "pg_dump failed"),
        ("globals", "pg_dumpall --globals-only failed"),
        ("meta", "metadata query failed"),
        ("ps", "db image lookup failed"),
        ("readback", "reading the dump back failed"),
        ("toc", "reading the table of contents failed"),
    ],
)
def test_operational_failures_exit_1_without_raw_output(ctx: Ctx, stage: str, message: str) -> None:
    d = new_dir(ctx, f"m2-{stage}")
    r = run(ctx, "backup.sh", d, STUB_FAIL=stage)
    assert r.returncode == 1 and message in r.stderr, (stage, r.returncode, r.stderr)
    assert "password_hash" not in r.stderr and "secret-value" not in r.stderr
    # nothing published, no temporary set left (a failed database lookup creates no directory)
    assert not d.exists() or (
        sets(d) == [] and not [p for p in d.iterdir() if p.name.startswith(".tmp-aegis-")]
    )


def test_missing_database_exits_1(ctx: Ctx) -> None:
    d = new_dir(ctx, "m2-missing-db")
    r = run(
        ctx, "backup.sh", d, BACKUP_DATABASE="aegis_no_such_db", STUB_MISSING_DB="aegis_no_such_db"
    )
    assert r.returncode == 1 and "cannot connect to database aegis_no_such_db" in r.stderr, r.stderr
    assert sets(d) == []


# --- Restore-side validation helpers (scripts/backup-lib.sh) ---------------------------------


def lib(ctx: Ctx, code: str, *args: str) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        ["bash", "-c", f". scripts/backup-lib.sh; {code}", "_", *args],
        cwd=ctx.root,
        capture_output=True,
        text=True,
        timeout=30,
        check=False,
    )


@pytest.mark.parametrize(
    ("cols", "ok"),
    [
        ("id, name", True),
        ('"Odd Col", b', True),
        ('"Odd, Col", "Escaped ""quotes"""', True),
        ('"Odd, Col", "Odd, Col"', False),
        ("id, ", False),
        ("id, id", False),
        ("id); DROP TABLE t; --", False),
        ("id,name", False),
        ("", False),
    ],
)
def test_column_list_grammar(ctx: Ctx, cols: str, ok: bool) -> None:
    assert (lib(ctx, 'valid_columns "$1"', cols).returncode == 0) is ok


def test_malformed_columns_make_a_set_invalid(ctx: Ctx) -> None:
    d = new_dir(ctx, "col-invalid")
    s = make_set(d, now_id("aaaaa6"), cols="id); DROP TABLE t; --")  # hashes match the bytes
    r = run(ctx, "backup-verify.sh", d, str(s))
    assert r.returncode == 1 and "invalid column list for public.t" in r.stderr, r.stderr
    assert run(ctx, "backup-status.sh", d).returncode == 9
    assert run(ctx, "restore-test.sh", d, str(s)).returncode == 4


@pytest.mark.parametrize(
    ("roles", "assistant", "ok"),
    [
        ("aegis_backend,aegis_analyzer,aegis_responder,aegis_assistant", "aegis_assistant", True),
        ("aegis_backend,aegis_backend,aegis_responder,aegis_assistant", "aegis_assistant", False),
        ("aegis_backend,aegis_analyzer,aegis_responder,other", "aegis_assistant", False),
        ("aegis_backend,aegis_analyzer,aegis_responder", "aegis_assistant", False),
        ("aegis_backend,aegis_analyzer,aegis_responder,aegis_backend", "aegis_backend", False),
    ],
)
def test_service_roles_must_be_the_four_distinct_roles(
    ctx: Ctx, roles: str, assistant: str, ok: bool
) -> None:
    assert (lib(ctx, 'valid_service_roles "$1" "$2"', roles, assistant).returncode == 0) is ok


@pytest.mark.parametrize("problem", ["none", "missing", "duplicate", "unexpected", "no-result"])
def test_mandatory_check_rows_are_complete(ctx: Ctx, problem: str) -> None:
    names = lib(ctx, 'printf "%s\\n" "${RESTORE_CHECK_NAMES[@]}"').stdout.splitlines()
    assert len(names) == 15
    rows = [f"{n}|t|" for n in names]
    if problem == "missing":
        rows.pop(10)
    elif problem == "duplicate":
        rows.append(rows[0])
    elif problem == "unexpected":
        rows.append("some other check|t|")
    elif problem == "no-result":
        rows[3] = f"{names[3]}||"
    f = ctx.base / f"rows-{problem}.txt"
    f.write_text("\n".join(rows) + "\n")
    r = lib(ctx, 'check_rows_complete "$1"; rc=$?; echo "$CHECK_REASON"; exit $rc', str(f))
    assert (r.returncode == 0) is (problem == "none"), (problem, r.stdout)
    if problem == "missing":
        assert names[10] in r.stdout and "ran 0 times" in r.stdout


def test_restore_checks_sql_prints_every_mandatory_check_once(ctx: Ctx) -> None:
    sql = (REPO / "scripts" / "sql" / "restore-checks.sql").read_text()
    names = lib(ctx, 'printf "%s\\n" "${RESTORE_CHECK_NAMES[@]}"').stdout.splitlines()
    for n in names:
        assert sql.count(f"'{n}'") == 1, n
