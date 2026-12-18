"""Stage 12c (B1): scripts/backup.sh, backup-verify.sh, backup-status.sh, restore-test.sh against
the REAL compose PostgreSQL (the test database `aegisnexus_test`, migrated to head by conftest)
and real disposable restore containers. Corruption tests work on copies inside pytest's tmp
directories; the sets hold cluster role hashes, so every directory is removed at the end. Nothing
here writes to the live database: the isolated restore test compares live resources before/after.
"""

import os
import re
import shutil
import signal
import subprocess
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


@pytest.fixture(scope="module")
def good_set(workdir: Path) -> Path:
    # Some rows, incl. an audit row (the restore checks that UPDATE on it is refused).
    psql_test("INSERT INTO audit_logs (actor_type, action) VALUES ('system', 'backup-test')")
    d = workdir / "main"
    r = run("backup.sh", d)
    assert r.returncode == 0, r.stderr
    (s,) = sets(d)
    return s


def test_backup_creates_a_complete_protected_set(good_set: Path) -> None:
    m = manifest(good_set)
    sid = good_set.name.removeprefix("aegis-")
    assert m["format"] == "aegis-backup/1" and m["id"] == sid and m["database"] == TEST_DB
    assert m["alembic_revision"] == psql_test("SELECT version_num FROM alembic_version")
    assert m["postgres_version_num"].startswith("18") and m["postgres_image"].startswith("sha256:")
    assert re.fullmatch(r"[0-9a-f]{40}", m["git_commit"]) and m["git_dirty"] in ("true", "false")
    assert int(m["table_count"]) > 0 and m["service_roles"].count(",") == 3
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
    ("damage", "message"),
    [
        ("dump-byte", "checksum mismatch"),
        ("globals-byte", "checksum mismatch"),
        ("dump-truncated", "size mismatch"),
        ("globals-missing", "missing component"),
        ("tables-missing", "missing component"),
        ("extra-file", "unexpected file"),
        ("loose-permissions", "unsafe permissions"),
    ],
)
def test_verify_rejects_damaged_copies(
    good_set: Path, workdir: Path, damage: str, message: str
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
    r = run("backup-status.sh", c.parent)
    assert r.returncode == 5 and "status: CORRUPTED" in r.stdout
    # the original is untouched
    assert run("backup-verify.sh", good_set.parent, str(good_set)).returncode == 0


@pytest.mark.parametrize(
    "edit",
    [
        "format",
        "duplicate-key",
        "missing-key",
        "malformed-line",
        "id-mismatch",
        "unexpected-entry",
        "row-count",
    ],
)
def test_verify_rejects_invalid_manifests(good_set: Path, workdir: Path, edit: str) -> None:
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
    elif edit == "row-count":
        text = re.sub(
            r"^row_count=(\d+)$", lambda m: f"row_count={int(m.group(1)) + 1}", text, flags=re.M
        )
    mf.write_text(text)
    r = run("backup-verify.sh", c.parent, str(c))
    assert r.returncode == 1, (edit, r.stdout, r.stderr)
    assert "FAILED" in r.stderr


def test_missing_manifest_is_incomplete(good_set: Path, workdir: Path) -> None:
    c = copy_set(good_set, workdir / "no-manifest")
    (c / "MANIFEST").unlink()
    r = run("backup-verify.sh", c.parent, str(c))
    assert r.returncode == 1 and "incomplete" in r.stderr
    r = run("backup-status.sh", c.parent)
    assert r.returncode == 6 and "status: INCOMPLETE" in r.stdout


def _wait_for_tmp(d: Path, proc: subprocess.Popen[str], limit: float = 60) -> None:
    """Until THIS process's temporary set exists (its .pid is written after the traps are set)."""
    end = time.monotonic() + limit
    while not any(
        p.read_text().strip() == str(proc.pid) for p in d.glob(".tmp-aegis-*/.pid") if p.is_file()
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
    assert sets(d) == [] and len(list(d.glob(".tmp-aegis-*"))) == 1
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
    assert [p.name for p in sets(d)] == [v1.name, v2.name, bad.name, incomplete.name]
    assert not list(d.glob(".tmp-aegis-*"))

    # KEEP_MIN=3: the new set and both old valid ones are the newest three valid: all kept;
    # the old corrupted set goes.
    r = run("backup.sh", d, BACKUP_KEEP_DAYS="1", BACKUP_KEEP_MIN="3")
    assert r.returncode == 0, r.stderr
    names = [p.name for p in sets(d)]
    assert v1.name in names and v2.name in names and bad.name not in names
    assert "removed corrupted set" in r.stdout

    # KEEP_MIN=1: only the newest valid set is protected; the old valid ones are past KEEP_DAYS.
    r = run("backup.sh", d, BACKUP_KEEP_DAYS="1", BACKUP_KEEP_MIN="1")
    assert r.returncode == 0, r.stderr
    names = [p.name for p in sets(d)]
    assert v1.name not in names and v2.name not in names
    assert len(names) == 3  # the two new sets + the set without manifest
    # never touched: a set without manifest, legacy files, other directories
    assert incomplete.exists() and legacy.exists() and other.exists()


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
        "containers": sh("docker", "ps", "-a", "--format", "{{.ID}} {{.Names}} {{.State}}"),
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
        "audit_logs refuses TRUNCATE and UPDATE",
        "secret columns hidden",
    ):
        assert any(check in ln for ln in passed), check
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
