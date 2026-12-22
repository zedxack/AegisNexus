"""Stage 12c (B1): scripts/backup.sh, backup-verify.sh, backup-status.sh, restore-test.sh against
the REAL compose PostgreSQL (the test database `aegisnexus_test`, migrated to head by conftest)
and real disposable restore containers. Corruption tests work on copies inside pytest's tmp
directories; the sets hold cluster role hashes, so every directory is removed at the end. Nothing
here writes to the live database: the isolated restore test compares live resources before/after.
"""

import hashlib
import json
import os
import re
import shutil
import signal
import subprocess
import tarfile
import tempfile
import time
from collections.abc import Iterator
from pathlib import Path

import pytest

REPO = Path(__file__).resolve().parents[2]
TEST_DB = "aegisnexus_test"
COMPOSE = ["docker", "compose", "--env-file", ".env", "-f", "deploy/docker-compose.yml"]
SET_RE = re.compile(r"^aegis-\d{8}T\d{6}Z-[0-9a-f]{6}$")
LABEL = "label=aegis.restore-test=1"


def _env(backup_dir: Path, **extra: str) -> dict[str, str]:
    env = {k: v for k, v in os.environ.items() if not k.startswith(("POSTGRES_", "BACKUP_"))}
    env.update(BACKUP_DIR=str(backup_dir), BACKUP_DATABASE=TEST_DB)
    env.update(extra)
    return env


def run(
    script: str, backup_dir: Path, *args: str, timeout: int = 300, **extra: str
) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        [f"scripts/{script}", *args],
        cwd=REPO,
        env=_env(backup_dir, **extra),
        capture_output=True,
        text=True,
        timeout=timeout,
        check=False,
    )


def sets(d: Path) -> list[Path]:
    return sorted(p for p in d.iterdir() if p.is_dir() and SET_RE.match(p.name))


def psql_test(sql: str) -> str:
    out = subprocess.run(
        [
            *COMPOSE,
            "exec",
            "-T",
            "db",
            "sh",
            "-c",
            'psql -X -q -U "$POSTGRES_USER" -d "$1" -At -v ON_ERROR_STOP=1 -c "$2"',
            "_",
            TEST_DB,
            sql,
        ],
        cwd=REPO,
        capture_output=True,
        text=True,
        timeout=60,
        check=True,
    )
    return out.stdout.strip()


def manifest(set_dir: Path) -> dict[str, str]:
    d: dict[str, str] = {}
    for line in (set_dir / "MANIFEST").read_text().splitlines():
        k, _, v = line.partition("=")
        if k != "file":
            d[k] = v
    return d


def copy_set(src: Path, dst_root: Path) -> Path:
    dst_root.mkdir(mode=0o700, parents=True, exist_ok=True)
    dst = dst_root / src.name
    shutil.copytree(src, dst)  # copies the modes too (600 files)
    return dst


def rehash(set_dir: Path) -> None:
    """Rewrites the manifest's file lines after a deliberate edit: a CONSISTENT but wrong set."""
    lines = []
    for line in (set_dir / "MANIFEST").read_text().splitlines():
        if line.startswith("file="):
            name = line[5:].split(" ")[0]
            p = set_dir / name
            sha = subprocess.run(["sha256sum", str(p)], capture_output=True, text=True, check=True)
            line = f"file={name} {p.stat().st_size} {sha.stdout[:64]}"
        lines.append(line)
    (set_dir / "MANIFEST").write_text("\n".join(lines) + "\n")


def redate(src: Path, dst_root: Path, new_id: str) -> Path:
    """A valid copy of a set under another (older) id: names, id and created_utc follow."""
    old_id = src.name.removeprefix("aegis-")
    dst_root.mkdir(mode=0o700, parents=True, exist_ok=True)
    dst = dst_root / f"aegis-{new_id}"
    dst.mkdir(mode=0o700)
    for f in src.iterdir():
        target = dst / f.name.replace(old_id, new_id)
        shutil.copy2(f, target)
    s = new_id.split("-")[0]
    created = f"{s[0:4]}-{s[4:6]}-{s[6:8]}T{s[9:11]}:{s[11:13]}:{s[13:15]}Z"
    text = (dst / "MANIFEST").read_text().replace(old_id, new_id)
    text = re.sub(r"^created_utc=.*$", f"created_utc={created}", text, flags=re.M)
    (dst / "MANIFEST").write_text(text)
    (dst / "MANIFEST").chmod(0o600)
    return dst


def restore_resources() -> tuple[str, str]:
    c = subprocess.run(
        ["docker", "ps", "-aq", "--filter", LABEL], capture_output=True, text=True, check=True
    )
    v = subprocess.run(
        ["docker", "volume", "ls", "-q", "--filter", LABEL],
        capture_output=True,
        text=True,
        check=True,
    )
    return c.stdout.strip(), v.stdout.strip()


@pytest.fixture(scope="module")
def workdir(tmp_path_factory: pytest.TempPathFactory) -> Iterator[Path]:
    d = tmp_path_factory.mktemp("backup-scripts")
    d.chmod(0o700)
    yield d
    shutil.rmtree(d, ignore_errors=True)  # the sets hold role password hashes


PROBE_SEQUENCES = ("backup_probe_seq_a", "backup_probe_seq_b")


@pytest.fixture(scope="module")
def good_set(workdir: Path) -> Iterator[Path]:
    # Some rows, incl. an audit row (the restore checks that UPDATE on it is refused), and two
    # extra sequences with distinct values so that more than one sequence is compared.
    psql_test("INSERT INTO audit_logs (actor_type, action) VALUES ('system', 'backup-test')")
    for i, name in enumerate(PROBE_SEQUENCES):
        psql_test(f"CREATE SEQUENCE {name}; SELECT setval('{name}', {1000 + i * 111}, true)")
    try:
        d = workdir / "main"
        r = run("backup.sh", d)
        assert r.returncode == 0, r.stderr
        (s,) = sets(d)
        yield s
    finally:
        psql_test("DROP SEQUENCE IF EXISTS " + ", ".join(PROBE_SEQUENCES))


def test_backup_creates_a_complete_protected_set(good_set: Path) -> None:
    m = manifest(good_set)
    sid = good_set.name.removeprefix("aegis-")
    assert m["format"] == "aegis-backup/1" and m["id"] == sid and m["database"] == TEST_DB
    assert m["alembic_revision"] == psql_test("SELECT version_num FROM alembic_version")
    assert m["postgres_version_num"].startswith("18") and m["postgres_image"].startswith("sha256:")
    assert re.fullmatch(r"[0-9a-f]{40}", m["git_commit"]) and m["git_dirty"] in ("true", "false")
    assert int(m["table_count"]) > 0 and m["service_roles"].count(",") == 3
    assert int(m["sequence_count"]) >= 3  # the audit_logs identity + the two probes
    assert sorted(p.name for p in good_set.iterdir()) == sorted(
        [
            "MANIFEST",
            f"aegis-{sid}.dump",
            f"aegis-globals-{sid}.sql",
            "privileges.txt",
            "tables.tsv",
        ]
    )
    assert oct(good_set.stat().st_mode & 0o777) == "0o700"
    assert all(oct(p.stat().st_mode & 0o777) == "0o600" for p in good_set.iterdir())
    assert not list(good_set.parent.glob(".tmp-aegis-*"))
    fp = (good_set / "privileges.txt").read_text()
    assert "PASSWORD" not in fp and "SCRAM" not in fp  # the fingerprint carries no secrets


def test_verify_and_status_accept_a_good_set(good_set: Path) -> None:
    r = run("backup-verify.sh", good_set.parent)
    assert r.returncode == 0 and "backup-verify: OK" in r.stdout, r.stderr
    r = run("backup-status.sh", good_set.parent)
    assert r.returncode == 0 and "status: VALID" in r.stdout


def _flip_byte(p: Path, offset: int) -> None:
    data = bytearray(p.read_bytes())
    data[offset] ^= 0xFF
    p.write_bytes(bytes(data))


@pytest.mark.parametrize(
    ("damage", "message", "status"),
    [
        ("dump-byte", "checksum mismatch", "5 CORRUPTED"),
        ("globals-byte", "checksum mismatch", "5 CORRUPTED"),
        ("dump-truncated", "size mismatch", "5 CORRUPTED"),
        ("globals-missing", "missing component", "5 CORRUPTED"),
        ("tables-missing", "missing component", "5 CORRUPTED"),
        ("extra-file", "unexpected file", "8 UNSAFE"),
        ("loose-permissions", "unsafe permissions", "8 UNSAFE"),
    ],
)
def test_verify_rejects_damaged_copies(
    good_set: Path, workdir: Path, damage: str, message: str, status: str
) -> None:
    c = copy_set(good_set, workdir / f"damage-{damage}")
    sid = c.name.removeprefix("aegis-")
    dump, globals_ = c / f"aegis-{sid}.dump", c / f"aegis-globals-{sid}.sql"
    if damage == "dump-byte":
        _flip_byte(dump, dump.stat().st_size // 2)
    elif damage == "globals-byte":
        _flip_byte(globals_, 10)
    elif damage == "dump-truncated":
        with dump.open("r+b") as f:
            f.truncate(dump.stat().st_size - 1000)
    elif damage == "globals-missing":
        globals_.unlink()
    elif damage == "tables-missing":
        (c / "tables.tsv").unlink()
    elif damage == "extra-file":
        (c / "notes.txt").write_text("x")
        (c / "notes.txt").chmod(0o600)
    elif damage == "loose-permissions":
        dump.chmod(0o644)
    r = run("backup-verify.sh", c.parent, str(c))
    assert r.returncode == 1 and message in r.stderr, (r.returncode, r.stderr)
    code, word = status.split()
    r = run("backup-status.sh", c.parent)
    assert r.returncode == int(code) and f"status: {word}" in r.stdout, r.stdout
    # the original is untouched
    assert run("backup-verify.sh", good_set.parent, str(good_set)).returncode == 0


@pytest.mark.parametrize(
    ("edit", "message"),
    [
        ("format", "first line is not format=aegis-backup/1"),
        ("duplicate-key", "key database missing or repeated"),
        ("missing-key", "key alembic_revision missing or repeated"),
        ("malformed-line", "malformed line"),
        ("id-mismatch", "manifest id differs from the directory name"),
        ("unexpected-entry", "unexpected file entry ../tables.tsv"),
        ("row-count", "tables.tsv does not match the manifest"),
        ("bad-image", "invalid manifest: postgres_image"),
    ],
)
def test_verify_rejects_invalid_manifests(
    good_set: Path, workdir: Path, edit: str, message: str
) -> None:
    c = copy_set(good_set, workdir / f"manifest-{edit}")
    mf = c / "MANIFEST"
    text = mf.read_text()
    if edit == "format":
        text = text.replace("format=aegis-backup/1", "format=aegis-backup/9")
    elif edit == "duplicate-key":
        text += "database=other\n"
    elif edit == "missing-key":
        text = re.sub(r"^alembic_revision=.*\n", "", text, flags=re.M)
    elif edit == "malformed-line":
        text += "this is not a key value line\n"
    elif edit == "id-mismatch":
        text = re.sub(r"^id=.*$", "id=20200101T000000Z-000000", text, flags=re.M)
    elif edit == "unexpected-entry":
        text = re.sub(r"^file=tables\.tsv ", "file=../tables.tsv ", text, flags=re.M)
    elif edit == "bad-image":
        text = re.sub(r"^postgres_image=.*$", "postgres_image=--help", text, flags=re.M)
    elif edit == "row-count":
        text = re.sub(
            r"^row_count=(\d+)$", lambda m: f"row_count={int(m.group(1)) + 1}", text, flags=re.M
        )
    mf.write_text(text)
    r = run("backup-verify.sh", c.parent, str(c))
    assert r.returncode == 1, (edit, r.stdout, r.stderr)
    assert "FAILED" in r.stderr and message in r.stderr, r.stderr


def test_missing_manifest_is_incomplete(good_set: Path, workdir: Path) -> None:
    c = copy_set(good_set, workdir / "no-manifest")
    (c / "MANIFEST").unlink()
    r = run("backup-verify.sh", c.parent, str(c))
    assert r.returncode == 1 and "incomplete" in r.stderr
    r = run("backup-status.sh", c.parent)
    assert r.returncode == 6 and "status: INCOMPLETE" in r.stdout


def _tmp_dirs(d: Path) -> list[Path]:
    return [p for p in d.glob(".tmp-aegis-*") if p.is_dir()]


def _wait_for_tmp(d: Path, proc: subprocess.Popen[str], limit: float = 60) -> None:
    """Until THIS process's temporary set exists (its .pid, beside the set, is written after the
    traps are set and before the directory is created)."""
    end = time.monotonic() + limit
    while not any(
        p.read_text().strip() == str(proc.pid) and p.with_suffix("").is_dir()
        for p in d.glob(".tmp-aegis-*.pid")
        if p.is_file()
    ):
        assert proc.poll() is None, "the backup ended before it started writing"
        assert time.monotonic() < end, "no temporary set appeared"
        time.sleep(0.05)


def _popen_backup(d: Path) -> subprocess.Popen[str]:
    return subprocess.Popen(
        ["scripts/backup.sh"],
        cwd=REPO,
        env=_env(d),
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        text=True,
        start_new_session=True,
    )


def test_concurrent_backup_is_refused(workdir: Path) -> None:
    d = workdir / "concurrent"
    first = _popen_backup(d)
    _wait_for_tmp(d, first)
    status = run("backup-status.sh", d)
    assert "RUNNING" in status.stdout and "status: NO_BACKUP" in status.stdout, status.stdout
    second = run("backup.sh", d)
    out, err = first.communicate(timeout=300)
    assert second.returncode == 75 and "another backup is running" in second.stderr
    assert first.returncode == 0, err
    assert len(sets(d)) == 1 and not list(d.glob(".tmp-aegis-*"))


def test_interrupted_backup_never_looks_like_a_backup(workdir: Path) -> None:
    d = workdir / "interrupted"
    # SIGKILL (power loss, OOM): no trap runs; the leftover is INCOMPLETE, never a set.
    p = _popen_backup(d)
    _wait_for_tmp(d, p)
    os.killpg(p.pid, signal.SIGKILL)
    p.communicate(timeout=60)
    time.sleep(1)
    assert sets(d) == [] and len(_tmp_dirs(d)) == 1
    r = run("backup-status.sh", d)
    assert r.returncode == 6 and "interrupted backup" in r.stdout
    assert run("backup-verify.sh", d).returncode == 3  # nothing to verify
    # The next run clears the SIGKILL leftover and publishes a valid set.
    r = run("backup.sh", d)
    assert r.returncode == 0 and "removed incomplete leftover" in r.stdout, r.stderr
    assert len(sets(d)) == 1 and not list(d.glob(".tmp-aegis-*"))
    assert run("backup-status.sh", d).returncode == 0
    # SIGTERM (systemd stop, Ctrl-C): the trap removes the temporary set; nothing is published.
    d2 = workdir / "terminated"
    p = _popen_backup(d2)
    _wait_for_tmp(d2, p)
    os.kill(p.pid, signal.SIGTERM)
    p.communicate(timeout=120)
    assert p.returncode == 143
    assert sets(d2) == [] and not list(d2.glob(".tmp-aegis-*"))


def test_a_signal_while_the_temporary_set_is_created_leaves_nothing(workdir: Path) -> None:
    """The real mkdir runs, then SIGTERM reaches the script before mkdir has returned."""
    d = workdir / "early"
    tools = workdir / "early-bin"
    tools.mkdir()
    mkdir = tools / "mkdir"
    mkdir.write_text(
        f'#!/bin/sh\n{shutil.which("mkdir")} "$@"; rc=$?\n'
        'case "$*" in *.tmp-aegis-*) kill -TERM "$PPID" ;; esac\nexit "$rc"\n'
    )
    mkdir.chmod(0o755)
    r = run("backup.sh", d, PATH=f"{tools}:{os.environ['PATH']}")
    assert r.returncode == 143, r.stderr
    assert sets(d) == [] and not list(d.glob(".tmp-aegis-*"))


def test_retention_removes_old_sets_but_never_the_newest_valid(
    good_set: Path, workdir: Path
) -> None:
    d = workdir / "retention"
    v1 = redate(good_set, d, "20200101T000000Z-aaaaaa")
    v2 = redate(good_set, d, "20200102T000000Z-bbbbbb")
    bad = redate(good_set, d, "20200103T000000Z-cccccc")
    _flip_byte(next(bad.glob("*.dump")), 100)
    incomplete = redate(good_set, d, "20200104T000000Z-dddddd")
    (incomplete / "MANIFEST").unlink()
    loose = redate(good_set, d, "20200105T000000Z-eeeeee")
    next(loose.glob("*.dump")).chmod(0o640)  # contents intact, permissions wrong: kept
    legacy = d / "aegis-20200101T000000Z.dump"
    shutil.copy2(next(good_set.glob("*.dump")), legacy)
    other = d / "safety-20200101T000000Z"
    other.mkdir()
    assert run("backup-verify.sh", d, str(v1)).returncode == 0  # the redated copies are valid

    # A failed backup changes nothing: retention only runs after a new valid set exists.
    r = run(
        "backup.sh",
        d,
        BACKUP_DATABASE="aegis_no_such_db",
        BACKUP_KEEP_DAYS="1",
        BACKUP_KEEP_MIN="1",
    )
    assert r.returncode != 0
    assert [p.name for p in sets(d)] == [v1.name, v2.name, bad.name, incomplete.name, loose.name]
    assert not list(d.glob(".tmp-aegis-*"))

    # KEEP_MIN=3: the new set and both old valid ones are the newest three valid: all kept;
    # the old corrupted set goes.
    r = run("backup.sh", d, BACKUP_KEEP_DAYS="1", BACKUP_KEEP_MIN="3")
    assert r.returncode == 0, r.stderr
    names = [p.name for p in sets(d)]
    assert v1.name in names and v2.name in names and bad.name not in names
    assert "removed corrupted set" in r.stdout
    assert loose.name in names and f"retention keeps {loose.name}" in r.stdout

    # KEEP_MIN=1: only the newest valid set is protected; the old valid ones are past KEEP_DAYS.
    r = run("backup.sh", d, BACKUP_KEEP_DAYS="1", BACKUP_KEEP_MIN="1")
    assert r.returncode == 0, r.stderr
    names = [p.name for p in sets(d)]
    assert v1.name not in names and v2.name not in names
    assert len(names) == 4  # the two new sets + the set without manifest + the unsafe one
    # never touched: a set without manifest, an unsafe set, legacy files, other directories
    assert incomplete.exists() and loose.exists() and legacy.exists() and other.exists()


def test_status_reports_a_stale_backup(good_set: Path, workdir: Path) -> None:
    d = workdir / "stale"
    redate(good_set, d, "20200101T000000Z-ffffff")
    r = run("backup-status.sh", d, BACKUP_MAX_AGE_HOURS="26")
    assert r.returncode == 4 and "status: STALE" in r.stdout, r.stdout
    assert run("backup-verify.sh", d).returncode == 0  # stale is about age, not integrity


def test_legacy_backup_is_never_reported_as_verified(good_set: Path, workdir: Path) -> None:
    d = workdir / "legacy"
    d.mkdir(mode=0o700)
    dump = d / "aegis-20261201T000000Z.dump"
    shutil.copy2(next(good_set.glob("*.dump")), dump)
    shutil.copy2(
        next(good_set.glob("aegis-globals-*.sql")), d / "aegis-globals-20261201T000000Z.sql"
    )
    r = run("backup-status.sh", d)
    assert (
        r.returncode == 7
        and "status: LEGACY_UNVERIFIED" in r.stdout
        and "integrity unknown" in r.stdout
    )
    assert run("backup-verify.sh", d).returncode == 4
    assert run("backup-verify.sh", d, str(dump)).returncode == 4
    r = run("restore-test.sh", d, str(dump))
    assert r.returncode == 4 and "legacy" in r.stderr


def _live_snapshot() -> dict[str, str]:
    """Live resources a restore test must never change (not the data: it keeps flowing)."""

    def sh(*cmd: str) -> str:
        return subprocess.run(
            list(cmd), cwd=REPO, capture_output=True, text=True, check=True
        ).stdout

    sql = (
        "SELECT string_agg(datname || ':' || coalesce(datacl::text, 'NULL'), ' ' ORDER BY datname)"
        " FROM pg_database;"
        " SELECT string_agg(rolname || ':' || rolcanlogin || rolsuper || rolcreaterole"
        " || rolcreatedb"
        " || coalesce(array_to_string(rolconfig, ';'), ''), ' ' ORDER BY rolname) FROM pg_roles;"
    )
    live = sh(
        *COMPOSE,
        "exec",
        "-T",
        "db",
        "sh",
        "-c",
        'psql -X -q -U "$POSTGRES_USER" -d "$POSTGRES_DB" -At -v ON_ERROR_STOP=1 -c "$1"',
        "_",
        sql,
    )
    return {
        "databases_roles": live,
        # ids + names only: a live container changing state meanwhile is not the test's doing
        "containers": sh("docker", "ps", "-a", "--format", "{{.ID}} {{.Names}}"),
        "volumes": sh("docker", "volume", "ls", "-q"),
        "networks": sh("docker", "network", "ls", "-q"),
    }


def test_isolated_restore_passes_and_leaves_live_resources_unchanged(good_set: Path) -> None:
    before = _live_snapshot()
    r = run("restore-test.sh", good_set.parent, str(good_set), timeout=600)
    after = _live_snapshot()
    assert r.returncode == 0 and "restore-test: OK" in r.stdout, r.stdout + r.stderr
    assert "FAIL" not in r.stdout
    passed = [ln for ln in r.stdout.splitlines() if ln.startswith("  PASS ")]
    for check in (
        "alembic revision = manifest",
        "= tables.tsv (rows + SHA-256)",
        "= source fingerprint",
        "0015: PUBLIC has no TEMPORARY",
        "no service role can create a temporary table",
        "audit_logs refuses TRUNCATE (functional)",
        "audit_logs refuses UPDATE and DELETE (functional)",
        "mandatory security checks reported exactly once",
        "tables and column lists of tables.tsv = restored catalog",
        "secret columns hidden",
        "service roles not elevated",
    ):
        assert any(check in ln for ln in passed), check
    seq = int(manifest(good_set)["sequence_count"])
    assert any(
        f"{seq} restored sequence(s) = the {seq} of tables.tsv, every value equal" in ln
        for ln in passed
    )
    iso = next(ln for ln in r.stdout.splitlines() if ln.startswith("restore-test: isolation "))
    assert "network=none ports=0 readonly_root=true" in iso and "caps_dropped=ALL" in iso, iso
    assert "memory=805306368" in iso and "pids=256" in iso, iso
    mounts = iso.split("mounts=")[1].split()
    assert len(mounts) == 1 and mounts[0].startswith("volume:aegis-restore-"), iso
    assert "= the backup's" in r.stdout
    assert "removed container and volume" in r.stdout
    assert restore_resources() == ("", "")
    assert before == after


def test_restore_detects_wrong_data_and_cleans_up(good_set: Path, workdir: Path) -> None:
    c = copy_set(good_set, workdir / "wrong-data")
    lines = (c / "tables.tsv").read_text().splitlines()
    i = next(
        i for i, ln in enumerate(lines) if ln.startswith("table\t") and int(ln.split("\t")[2]) > 0
    )
    f = lines[i].split("\t")
    f[3] = "0" * 64  # data digest of a table no longer matches
    lines[i] = "\t".join(f)
    (c / "tables.tsv").write_text("\n".join(lines) + "\n")
    rehash(c)
    assert (
        run("backup-verify.sh", c.parent, str(c)).returncode == 0
    )  # consistent, so it is restored
    r = run("restore-test.sh", c.parent, str(c), timeout=600)
    assert r.returncode == 1 and "FAIL data of" in r.stdout and f[1] in r.stdout, r.stdout
    assert "removed container and volume" in r.stdout
    assert restore_resources() == ("", "")


def test_restore_detects_a_privilege_difference(good_set: Path, workdir: Path) -> None:
    c = copy_set(good_set, workdir / "wrong-privileges")
    p = c / "privileges.txt"
    text = p.read_text()
    changed = re.sub(
        r"^(role aegis_analyzer .*?) login=(true|false)",
        lambda m: f"{m.group(1)} login={'false' if m.group(2) == 'true' else 'true'}",
        text,
        count=1,
        flags=re.M,
    )
    assert changed != text
    p.write_text(changed)
    rehash(c)
    r = run("restore-test.sh", c.parent, str(c), timeout=600)
    assert r.returncode == 1 and "FAIL ownership, table/column/database ACLs" in r.stdout, r.stdout
    assert "aegis_analyzer" in r.stdout
    assert restore_resources() == ("", "")


def test_restore_refuses_a_corrupted_set_before_creating_anything(
    good_set: Path, workdir: Path
) -> None:
    c = copy_set(good_set, workdir / "refuse")
    _flip_byte(next(c.glob("*.dump")), 50)
    r = run("restore-test.sh", c.parent, str(c))
    assert r.returncode == 4 and "nothing restored" in r.stderr
    assert "removed container" not in r.stdout
    assert restore_resources() == ("", "")


def _restore_expect_failure(c: Path, *expect: str, stream: str = "stdout") -> None:
    rehash(c)
    r = run("restore-test.sh", c.parent, str(c), timeout=600)
    out = r.stdout if stream == "stdout" else r.stderr
    assert r.returncode == 1, r.stdout + r.stderr
    for e in expect:
        assert e in out, (e, r.stdout, r.stderr)
    assert restore_resources() == ("", "")


def test_restore_compares_every_sequence(good_set: Path, workdir: Path) -> None:
    # The LAST sequence line is wrong: a check that only looked at the first would pass.
    c = copy_set(good_set, workdir / "wrong-sequence")
    lines = (c / "tables.tsv").read_text().splitlines()
    last = max(i for i, ln in enumerate(lines) if ln.startswith("sequence\t"))
    f = lines[last].split("\t")
    f[2] = str(int(f[2]) + 7)
    lines[last] = "\t".join(f)
    (c / "tables.tsv").write_text("\n".join(lines) + "\n")
    _restore_expect_failure(c, "FAIL ", "restored sequence(s)", f[1])


def test_restore_flags_an_elevated_service_role(good_set: Path, workdir: Path) -> None:
    # A source whose analyzer role is SUPERUSER: the fingerprint agrees with it, the invariant not.
    c = copy_set(good_set, workdir / "elevated")
    g = next(c.glob("aegis-globals-*.sql"))
    text = g.read_text()
    changed = text.replace(
        "ALTER ROLE aegis_analyzer WITH NOSUPERUSER", "ALTER ROLE aegis_analyzer WITH SUPERUSER", 1
    )
    assert changed != text
    g.write_text(changed)
    _restore_expect_failure(c, "FAIL service roles not elevated", "aegis_analyzer")


def test_restore_refuses_a_bootstrap_role_conflict(good_set: Path, workdir: Path) -> None:
    c = copy_set(good_set, workdir / "bootstrap")
    g = next(c.glob("aegis-globals-*.sql"))
    lines = g.read_text().splitlines()
    i = next(i for i, ln in enumerate(lines) if ln.startswith("CREATE ROLE "))
    lines.insert(i, "CREATE ROLE aegis_restore_bootstrap;")
    g.write_text("\n".join(lines) + "\n")
    _restore_expect_failure(c, "bootstrap conflict", stream="stderr")


def test_restore_stops_on_a_globals_sql_error(good_set: Path, workdir: Path) -> None:
    c = copy_set(good_set, workdir / "globals-error")
    g = next(c.glob("aegis-globals-*.sql"))
    lines = g.read_text().splitlines()
    i = next(i for i, ln in enumerate(lines) if ln.startswith("CREATE ROLE "))
    lines.insert(i, "SELECT aegis_no_such_function();")
    g.write_text("\n".join(lines) + "\n")
    _restore_expect_failure(c, "restoring the globals (roles) failed", stream="stderr")


@pytest.fixture
def offsite_drive() -> Iterator[Path]:
    # A different mounted filesystem, even on a CI runner without a physical removable drive.
    with tempfile.TemporaryDirectory(prefix="aegis-offsite-test-", dir="/dev/shm") as tmp:
        path = Path(tmp)
        assert path.stat().st_dev != REPO.stat().st_dev
        yield path


def new_identity(path: Path) -> str:
    subprocess.run(["age-keygen", "-o", path], capture_output=True, check=True)
    return subprocess.check_output(["age-keygen", "-y", path], text=True).strip()


def offsite_make(
    target: str, source: Path, disk: Path, recipient: str, **extra: str
) -> subprocess.CompletedProcess[str]:
    env = _env(source)
    env = {key: value for key, value in env.items() if not key.startswith("BACKUP_")}
    env.update(
        BACKUP_DIR=str(source),
        BACKUP_OFFSITE_DIR=str(disk),
        BACKUP_AGE_RECIPIENT=recipient,
        BACKUP_DATABASE=TEST_DB,
    )
    env.update(extra)
    return subprocess.run(
        ["make", target],
        cwd=REPO,
        env=env,
        stdin=subprocess.DEVNULL,
        capture_output=True,
        text=True,
        timeout=240,
        check=False,
    )


def test_offsite_copy_drill_and_recovery_extract(
    good_set: Path, tmp_path: Path, offsite_drive: Path
) -> None:
    source = tmp_path / "source"
    valid = redate(good_set, source, "20210101T000000Z-aaaaa1")
    newer = redate(good_set, source, "20210102T000000Z-aaaaa2")
    _flip_byte(next(newer.glob("*.dump")), 100)
    key = tmp_path / "key.txt"
    recipient = new_identity(key)
    disk = offsite_drive / "copies"
    copied = offsite_make("backup-offsite", source, disk, recipient)
    assert copied.returncode == 0 and "SHA-256 readback OK" in copied.stdout, copied.stderr
    # A newer corrupt local set is skipped, and neither dump nor globals reaches the other disk.
    (bundle,) = disk.iterdir()
    assert bundle.name == valid.name.replace("aegis-", "aegis-offsite-")
    assert {entry.name for entry in bundle.iterdir()} == {"MANIFEST.json", "backup.tar.age"}
    encrypted = (bundle / "backup.tar.age").read_bytes()
    index = json.loads((bundle / "MANIFEST.json").read_text())
    assert encrypted.startswith(b"age-encryption.org/v1\n")
    assert index["sha256"] == hashlib.sha256(encrypted).hexdigest() and index["size"] == len(
        encrypted
    )
    again = offsite_make("backup-offsite", source, disk, recipient)
    assert again.returncode == 0 and "already present" in again.stdout, again
    assert (bundle / "backup.tar.age").read_bytes() == encrypted

    # Windows mounts may report permissive Unix modes. These files hold ciphertext only.
    bundle.chmod(0o755)
    for entry in bundle.iterdir():
        entry.chmod(0o644)
    before = _live_snapshot()
    restored = offsite_make(
        "restore-test-offsite",
        source,
        disk,
        "",
        BACKUP_IDENTITY_FILE=str(key),
        COMPOSE_PROJECT_NAME="aegis-offsite-no-source",
    )
    assert restored.returncode == 0 and "restore-test-offsite: OK" in restored.stdout, (
        restored.stdout,
        restored.stderr,
    )
    assert "mandatory security checks reported exactly once" in restored.stdout
    assert "network=none ports=0 readonly_root=true" in restored.stdout
    assert _live_snapshot() == before and restore_resources() == ("", "")

    recovered = tmp_path / "recovery"
    recovered.mkdir(mode=0o700)
    extracted = offsite_make(
        "backup-offsite-extract",
        source,
        disk,
        "",
        BACKUP_IDENTITY_FILE=str(key),
        BACKUP_RECOVERY_DIR=str(recovered),
        BACKUP_SET=index["id"],
        COMPOSE_PROJECT_NAME="aegis-offsite-no-source",
    )
    assert extracted.returncode == 0, extracted.stderr
    assert (recovered / valid.name / "tables.tsv").read_bytes() == (
        valid / "tables.tsv"
    ).read_bytes()
    assert (recovered / valid.name).stat().st_mode & 0o777 == 0o700
    print(copied.stdout, end="")
    print(
        "\n".join(
            line
            for line in restored.stdout.splitlines()
            if line.startswith(("restore-test: database restore ", "restore-test-offsite: OK "))
        )
    )


def test_offsite_retains_newest_verified_and_keeps_damaged_links(
    good_set: Path, tmp_path: Path, offsite_drive: Path
) -> None:
    source = tmp_path / "source"
    recipient = new_identity(tmp_path / "key.txt")
    outside = tmp_path / "protected"
    outside.mkdir()
    sentinel = outside / "sentinel"
    sentinel.write_text("keep\n")
    symlink = offsite_drive / "aegis-offsite-20200101T000000Z-000000"
    symlink.symlink_to(outside)
    names = []
    fabricated = offsite_drive / "aegis-offsite-20990101T000000Z-ffffff"
    for day in range(1, 5):
        sid = f"2020010{day}T000000Z-bbbbb{day}"
        redate(good_set, source, sid)
        names.append(f"aegis-offsite-{sid}")
        result = offsite_make(
            "backup-offsite", source, offsite_drive, recipient, BACKUP_OFFSITE_KEEP="2"
        )
        assert result.returncode == 0, result.stderr
        if day == 1:
            _flip_byte(offsite_drive / names[0] / "backup.tar.age", 100)
        elif day == 2:
            # A drive owner can rewrite the outer manifest and its checksum. That must not let
            # an unregistered archive count toward retention or evict a recoverable generation.
            shutil.copytree(offsite_drive / names[1], fabricated)
            index = fabricated / "MANIFEST.json"
            record = json.loads(index.read_text())
            record["id"] = "20990101T000000Z-ffffff"
            index.write_text(json.dumps(record))
    assert sorted(p.name for p in offsite_drive.iterdir() if not p.is_symlink()) == [
        names[0],
        names[2],
        names[3],
        fabricated.name,
    ]
    assert symlink.is_symlink() and sentinel.read_text() == "keep\n"


def test_offsite_refuses_local_or_aliased_disk(tmp_path: Path, offsite_drive: Path) -> None:
    recipient = new_identity(tmp_path / "key.txt")
    source = tmp_path / "source"
    source.mkdir(mode=0o700)
    absent_mount = tmp_path / "not-mounted"
    absent_mount.mkdir()
    attempted = absent_mount / "copies"
    failed = offsite_make("backup-offsite", source, attempted, recipient)
    assert failed.returncode != 0 and "not mounted" in failed.stderr
    assert not attempted.exists()
    alias = tmp_path / "linked-disk"
    alias.symlink_to(offsite_drive)
    failed = offsite_make("backup-offsite", source, alias / "copies", recipient)
    assert failed.returncode != 0 and "symlink" in failed.stderr
    assert not list(offsite_drive.iterdir())
    keygen = offsite_make("backup-keygen", source, offsite_drive, recipient)
    assert keygen.returncode != 0 and "private interactive terminal" in keygen.stderr


def test_offsite_rejects_wrong_key_corruption_and_archive_link(
    good_set: Path, tmp_path: Path, offsite_drive: Path
) -> None:
    source = tmp_path / "source"
    older = redate(good_set, source, "20000101T000000Z-aaaaa0")
    key = tmp_path / "key.txt"
    recipient = new_identity(key)
    wrong_key = tmp_path / "wrong.txt"
    new_identity(wrong_key)
    old_copy = offsite_make("backup-offsite", source, offsite_drive, recipient)
    assert old_copy.returncode == 0, old_copy.stderr
    newest = copy_set(good_set, source)
    copied = offsite_make("backup-offsite", source, offsite_drive, recipient)
    assert copied.returncode == 0, copied.stderr
    bundle = offsite_drive / newest.name.replace("aegis-", "aegis-offsite-")
    index_path = bundle / "MANIFEST.json"
    index = json.loads(index_path.read_text())
    extra = {"BACKUP_SET": index["id"], "BACKUP_IDENTITY_FILE": str(key)}
    wrong = offsite_make(
        "restore-test-offsite",
        source,
        offsite_drive,
        "",
        **(extra | {"BACKUP_IDENTITY_FILE": str(wrong_key)}),
    )
    assert wrong.returncode != 0 and "matches the supplied identity" in wrong.stderr
    key.chmod(0o644)
    broad = offsite_make("restore-test-offsite", source, offsite_drive, "", **extra)
    assert broad.returncode != 0 and "identity file must be private" in broad.stderr
    key.chmod(0o600)
    cipher = bundle / "backup.tar.age"
    _flip_byte(cipher, 100)
    bad_hash = offsite_make("restore-test-offsite", source, offsite_drive, "", **extra)
    assert bad_hash.returncode != 0 and "SHA-256 mismatch" in bad_hash.stderr
    assert restore_resources() == ("", "")

    # Even authenticated ciphertext from a recipient can contain an unsafe archive shape.
    sentinel = tmp_path / "sentinel"
    sentinel.write_text("keep\n")
    bad_tar = tmp_path / "malformed.tar"
    with tarfile.open(bad_tar, "w") as archive:
        link = tarfile.TarInfo("MANIFEST")
        link.type = tarfile.SYMTYPE
        link.linkname = str(sentinel)
        archive.addfile(link)

    def replace_cipher() -> None:
        with cipher.open("wb") as out:
            subprocess.run(
                ["age", "-r", recipient, bad_tar], stdout=out, stderr=subprocess.DEVNULL, check=True
            )
        data = cipher.read_bytes()
        index.update(size=len(data), sha256=hashlib.sha256(data).hexdigest())
        index_path.write_text(json.dumps(index))

    replace_cipher()
    bad_tar_result = offsite_make("restore-test-offsite", source, offsite_drive, "", **extra)
    assert bad_tar_result.returncode != 0 and "unsupported" in bad_tar_result.stderr
    assert restore_resources() == ("", "") and sentinel.read_text() == "keep\n"

    with tarfile.open(bad_tar, "w") as archive:
        entry = tarfile.TarInfo("MANIFEST")
        entry.pax_headers = {"GNU.sparse.map": "invalid"}
        archive.addfile(entry)
    replace_cipher()
    malformed = offsite_make("restore-test-offsite", source, offsite_drive, "", **extra)
    assert (
        malformed.returncode != 0 and "decrypted archive could not be unpacked" in malformed.stderr
    )
    assert "Traceback" not in malformed.stderr

    unreadable = offsite_drive / "aegis-offsite-20990102T000000Z-ffffff"
    shutil.copytree(bundle, unreadable)
    (unreadable / "MANIFEST.json").chmod(0o000)

    nested = offsite_drive / "aegis-offsite-20990103T000000Z-ffffff"
    shutil.copytree(bundle, nested)
    (nested / "MANIFEST.json").write_text("[" * 1500 + "]" * 1500)
    recovery = tmp_path / "fallback"
    recovery.mkdir(mode=0o700)
    fallback = offsite_make(
        "backup-offsite-extract",
        source,
        offsite_drive,
        "",
        BACKUP_IDENTITY_FILE=str(key),
        BACKUP_RECOVERY_DIR=str(recovery),
    )
    assert fallback.returncode == 0, fallback.stderr
    assert (recovery / older.name / "MANIFEST").is_file()
