"""Stream verified AegisNexus backup sets through age, with separate-disk retention."""

from __future__ import annotations

import argparse
import hashlib
import json
import os
import re
import shutil
import signal
import stat
import subprocess
import sys
import tarfile
import tempfile
import time
import uuid
from collections.abc import Iterator
from contextlib import ExitStack, contextmanager
from dataclasses import asdict, dataclass
from datetime import datetime
from pathlib import Path
from typing import BinaryIO

ROOT = Path(__file__).resolve().parents[1]
VERIFY = ROOT / "scripts/backup-verify.sh"
RESTORE = ROOT / "scripts/restore-test.sh"
FORMAT = "aegis-offsite/1"
PREFIX = "aegis-offsite-"
CIPHER = "backup.tar.age"
MANIFEST = "MANIFEST.json"
LOCK = ".aegis-offsite.lock"
RECEIPTS = ".offsite-receipts"
DIR_FLAGS = os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW
IDENTIFIER = re.compile(r"[a-z_][a-z0-9_]*")
SET_ID = re.compile(r"([0-9]{8}T[0-9]{6}Z)-[0-9a-f]{6}")
DIGEST = re.compile(r"[0-9a-f]{64}")
RECIPIENT = re.compile(r"age1[023456789acdefghjklmnpqrstuvwxyz]{58}")
BUF = 1024 * 1024


class BackupError(Exception):
    """A diagnostic safe to present to the operator."""


def set_id(value: str) -> str:
    m = SET_ID.fullmatch(value)
    if not m:
        raise BackupError("invalid backup set ID")
    try:
        datetime.strptime(m[1], "%Y%m%dT%H%M%SZ")
    except ValueError:
        raise BackupError("invalid date in backup set ID") from None
    return value


def components(backup_id: str) -> set[str]:
    return {
        "MANIFEST",
        f"aegis-{backup_id}.dump",
        f"aegis-globals-{backup_id}.sql",
        "tables.tsv",
        "privileges.txt",
    }


def settings() -> dict[str, str]:
    keys = {
        "BACKUP_DIR",
        "BACKUP_DATABASE",
        "BACKUP_OFFSITE_DIR",
        "BACKUP_OFFSITE_KEEP",
        "BACKUP_AGE_RECIPIENT",
    }
    values: dict[str, str] = {}
    dotenv = ROOT / ".env"
    if dotenv.is_file():
        with dotenv.open(encoding="utf-8") as stream:
            for line in stream:
                name, sep, value = line.strip().partition("=")
                if sep and name in keys:
                    value = value.split(" #", 1)[0].strip()
                    if len(value) >= 2 and value[0] == value[-1] and value[0] in "\"'":
                        value = value[1:-1]
                    values[name] = value
    values.update({key: os.environ[key] for key in keys if os.environ.get(key)})
    return values


def mount_id(fd: int) -> str:
    # Linux mount IDs distinguish bind mounts even when their st_dev values are identical.
    with open(f"/proc/self/fdinfo/{fd}", encoding="ascii") as info:
        for line in info:
            if line.startswith("mnt_id:"):
                return line.split(":", 1)[1].strip()
    raise BackupError("cannot establish the filesystem mount boundary")


@contextmanager
def child_dir(parent: int, name: str, *, same_mount: bool = True) -> Iterator[int]:
    fd = os.open(name, DIR_FLAGS, dir_fd=parent)
    try:
        if same_mount and mount_id(fd) != mount_id(parent):
            raise BackupError("entry crosses a nested filesystem mount")
        yield fd
    finally:
        os.close(fd)


@contextmanager
def directory(path: Path) -> Iterator[int]:
    """Open each path component without following links; hold the mounted filesystem open."""
    if not path.is_absolute() or ".." in path.parts:
        raise BackupError(
            "a directory path must be absolute and contain no '..' components"
        )
    fd = os.open("/", DIR_FLAGS)
    try:
        for part in path.parts[1:]:
            next_fd = os.open(part, DIR_FLAGS, dir_fd=fd)
            os.close(fd)
            fd = next_fd
        yield fd
    finally:
        os.close(fd)


@contextmanager
def regular(parent: int, name: str) -> Iterator[BinaryIO]:
    if not stat.S_ISREG(os.stat(name, dir_fd=parent, follow_symlinks=False).st_mode):
        raise BackupError(f"{name} is not a regular file")
    fd = os.open(name, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK, dir_fd=parent)
    with os.fdopen(fd, "rb") as stream:
        if not stat.S_ISREG(os.fstat(stream.fileno()).st_mode):
            raise BackupError(f"{name} is not a regular file")
        if mount_id(stream.fileno()) != mount_id(parent):
            raise BackupError(f"{name} crosses a nested filesystem mount")
        yield stream


def sync_mount(fd: int) -> None:
    # Flush the mounted filesystem even on filesystems without directory fsync support.
    result = subprocess.run(
        ["sync", "-f", "--", f"/proc/self/fd/{fd}"],
        pass_fds=(fd,),
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
        check=False,
    )
    if result.returncode:
        raise BackupError("could not flush the offsite filesystem")


@contextmanager
def offsite(path: Path, *, source_device: int | None = None) -> Iterator[int]:
    if not path.is_absolute() or ".." in path.parts or path == Path("/"):
        raise BackupError(
            "BACKUP_OFFSITE_DIR must be an absolute directory below a mount"
        )
    local_devices = {ROOT.stat().st_dev, Path("/").stat().st_dev}
    if source_device is not None:
        local_devices.add(source_device)
    with ExitStack() as directories:
        try:
            parent = directories.enter_context(directory(path.parent))
            try:
                os.stat(path.name, dir_fd=parent, follow_symlinks=False)
            except FileNotFoundError:
                if source_device is None or os.fstat(parent).st_dev in local_devices:
                    raise BackupError(
                        f"offsite disk is not mounted or directory is missing: {path}"
                    ) from None
                os.mkdir(path.name, dir_fd=parent)
            fd = directories.enter_context(
                child_dir(parent, path.name, same_mount=False)
            )
            if os.fstat(fd).st_dev in local_devices:
                raise BackupError(
                    f"offsite disk is not mounted on a separate filesystem: {path}"
                )
        except (NotADirectoryError, FileNotFoundError):
            raise BackupError(
                f"offsite disk or directory is unavailable, or the path contains a symlink: {path}"
            ) from None
        yield fd


@contextmanager
def write_lock(fd: int) -> Iterator[None]:
    try:
        os.mkdir(LOCK, dir_fd=fd)
    except FileExistsError:
        raise BackupError(
            "offsite writer lock already exists; check for an active or interrupted copy"
        ) from None
    try:
        yield
    finally:
        os.rmdir(LOCK, dir_fd=fd)


@dataclass(frozen=True)
class Bundle:
    format: str
    id: str
    database: str
    recipient_sha256: str
    size: int
    sha256: str

    @property
    def name(self) -> str:
        return PREFIX + self.id


def record_bytes(record: Bundle) -> bytes:
    return (json.dumps(asdict(record), sort_keys=True) + "\n").encode()


def require_private(fd: int, message: str) -> None:
    info = os.fstat(fd)
    if info.st_uid != os.getuid() or info.st_mode & 0o077:
        raise BackupError(message)


@contextmanager
def receipt_dir(source: Path) -> Iterator[int]:
    # Receipts contain no keys. They keep an untrusted removable disk from manufacturing
    # a new retention generation by rewriting its own unkeyed manifest and checksum.
    with directory(source) as root:
        require_private(root, "local backup directory must be private and owned by you")
        try:
            os.mkdir(RECEIPTS, mode=0o700, dir_fd=root)
            os.fsync(root)
        except FileExistsError:
            pass
        with child_dir(root, RECEIPTS) as receipts:
            require_private(
                receipts,
                "local offsite receipt directory must be private and owned by you",
            )
            yield receipts


def receipt_name(record: Bundle) -> str:
    return f"{record.id}-{record.sha256}.json"


def has_receipt(receipts: int, record: Bundle) -> bool:
    try:
        with regular(receipts, receipt_name(record)) as stream:
            require_private(stream.fileno(), "unsafe local offsite receipt permissions")
            return stream.read(4097) == record_bytes(record)
    except FileNotFoundError:
        return False


def write_receipt(receipts: int, record: Bundle) -> None:
    temporary = f".receipt-{uuid.uuid4().hex}"
    fd = os.open(
        temporary,
        os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW,
        0o600,
        dir_fd=receipts,
    )
    try:
        with os.fdopen(fd, "wb") as stream:
            stream.write(record_bytes(record))
            stream.flush()
            os.fsync(stream.fileno())
        os.replace(
            temporary, receipt_name(record), src_dir_fd=receipts, dst_dir_fd=receipts
        )
        os.fsync(receipts)
    finally:
        try:
            os.unlink(temporary, dir_fd=receipts)
        except FileNotFoundError:
            pass


def manifest(fd: int, name: str) -> Bundle:
    with regular(fd, MANIFEST) as stream:
        raw = stream.read(4097)
    if len(raw) > 4096:
        raise BackupError("offsite manifest is too large")
    try:
        obj = Bundle(**json.loads(raw))
        if (
            obj.format != FORMAT
            or set_id(obj.id) != name.removeprefix(PREFIX)
            or not IDENTIFIER.fullmatch(obj.database)
            or not DIGEST.fullmatch(obj.recipient_sha256)
            or not DIGEST.fullmatch(obj.sha256)
            or type(obj.size) is not int
            or obj.size < 1
        ):
            raise ValueError
    except (ValueError, TypeError, RecursionError, BackupError):
        raise BackupError("invalid offsite manifest") from None
    if set(os.listdir(fd)) != {MANIFEST, CIPHER}:
        raise BackupError("unexpected entries in offsite set")
    return obj


def checksum(stream: BinaryIO) -> tuple[int, str]:
    size = os.fstat(stream.fileno()).st_size
    digest = hashlib.file_digest(stream, "sha256").hexdigest()
    stream.seek(0)
    return size, digest


def verify_cipher(stream: BinaryIO, record: Bundle) -> None:
    if checksum(stream) != (record.size, record.sha256):
        raise BackupError("encrypted archive size or SHA-256 mismatch")


def list_bundles(fd: int, *, strict: bool = False) -> Iterator[Bundle]:
    for name in sorted(os.listdir(fd), reverse=True):
        if not name.startswith(PREFIX) or not SET_ID.fullmatch(
            name.removeprefix(PREFIX)
        ):
            continue
        try:
            with child_dir(fd, name) as entry:
                yield manifest(entry, name)
        except (BackupError, FileNotFoundError, NotADirectoryError):
            print(
                f"offsite: keeping unreadable or invalid entry {name}", file=sys.stderr
            )
        except OSError:
            if strict:
                raise
            print(
                f"offsite: cannot read {name}; checking older copies", file=sys.stderr
            )


def warn_invalid(record: Bundle, error: BackupError) -> None:
    print(f"offsite: keeping {record.name}: {error}", file=sys.stderr)


def apply_retention(fd: int, receipts: int, newest: Bundle, keep: int) -> int:
    valid: list[Bundle] = []
    # Build the entire deletion plan before unlinking. Read errors abort instead of proving damage.
    for record in list_bundles(fd, strict=True):
        if (record.database, record.recipient_sha256) != (
            newest.database,
            newest.recipient_sha256,
        ):
            continue
        if not has_receipt(receipts, record):
            warn_invalid(record, BackupError("no matching local copy receipt"))
            continue
        try:
            with child_dir(fd, record.name) as entry, regular(entry, CIPHER) as stream:
                verify_cipher(stream, record)
        except BackupError as error:
            warn_invalid(record, error)
            continue
        valid.append(record)

    removed = 0
    for record in valid[keep:]:
        if record == newest:
            continue
        # Only unlink our two regular children through a no-follow directory descriptor.
        with child_dir(fd, record.name) as entry:
            if manifest(entry, record.name) != record or not has_receipt(
                receipts, record
            ):
                raise BackupError("offsite retention stopped: a planned entry changed")
            with regular(entry, CIPHER):
                os.unlink(CIPHER, dir_fd=entry)
            os.unlink(MANIFEST, dir_fd=entry)
        os.rmdir(record.name, dir_fd=fd)
        removed += 1
    if removed:
        sync_mount(fd)
    return removed


def verify_backup(path: Path, env: dict[str, str]) -> bool:
    return (
        subprocess.run(
            [VERIFY, path],
            cwd=ROOT,
            env=env,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
            check=False,
        ).returncode
        == 0
    )


def local_database(snapshot: Path) -> str:
    with (snapshot / "MANIFEST").open(encoding="utf-8") as stream:
        values = [
            line.rstrip("\n").split("=", 1)[1]
            for line in stream
            if line.startswith("database=")
        ]
    if len(values) != 1 or not IDENTIFIER.fullmatch(values[0]):
        raise BackupError("backup manifest has no unambiguous database")
    return values[0]


def snapshot_latest(work: Path, env: dict[str, str]) -> Path:
    result = subprocess.run(
        [VERIFY, "--candidates"],
        cwd=ROOT,
        env=env,
        text=True,
        stdout=subprocess.PIPE,
        check=False,
    )
    if result.returncode:
        raise BackupError("cannot select a local backup set (see backup-verify)")
    for line in result.stdout.splitlines():
        candidate = ROOT / line
        backup_id = set_id(candidate.name.removeprefix("aegis-"))
        snapshot = work / candidate.name
        snapshot.mkdir(mode=0o700)
        try:
            with directory(candidate) as source:
                for name in components(backup_id):
                    with (
                        regular(source, name) as src,
                        (snapshot / name).open("xb") as dst,
                    ):
                        shutil.copyfileobj(src, dst, BUF)
            if verify_backup(snapshot, env):
                return snapshot
            print(
                f"offsite: skipping {backup_id}; full backup verification failed",
                file=sys.stderr,
            )
        except FileNotFoundError:
            print(
                f"offsite: skipping {backup_id}; local backup disappeared",
                file=sys.stderr,
            )
        shutil.rmtree(snapshot)
    raise BackupError("no fully verified local backup set is available")


def encrypt(snapshot: Path, raw: Path, recipient: str) -> tuple[int, str]:
    with (
        raw.open("x+b") as out,
        subprocess.Popen(
            ["age", "--encrypt", "--recipient", recipient],
            stdin=subprocess.PIPE,
            stdout=out,
            stderr=subprocess.DEVNULL,
        ) as age,
    ):
        assert age.stdin is not None
        broken_pipe = False
        try:
            with tarfile.open(fileobj=age.stdin, mode="w|") as archive:
                for name in sorted(components(snapshot.name.removeprefix("aegis-"))):
                    archive.add(snapshot / name, arcname=name, recursive=False)
            age.stdin.close()
        except BrokenPipeError:
            broken_pipe = True
        if age.wait() or broken_pipe:
            raise BackupError("age encryption failed; check the public recipient")
        out.seek(0)
        return checksum(out)


def publish(fd: int, source: Path, record: Bundle) -> None:
    if record.name in os.listdir(fd):
        raise BackupError("offsite set path already exists; resolve it manually")
    stage = f".aegis-offsite-{uuid.uuid4().hex}"
    os.mkdir(stage, dir_fd=fd)
    published = False
    try:
        with child_dir(fd, stage) as entry:
            cipher_fd = os.open(
                CIPHER,
                os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW,
                0o600,
                dir_fd=entry,
            )
            with source.open("rb") as src, os.fdopen(cipher_fd, "wb") as dst:
                shutil.copyfileobj(src, dst, BUF)
                dst.flush()
                os.fsync(dst.fileno())
            with regular(entry, CIPHER) as stream:
                verify_cipher(stream, record)
            manifest_fd = os.open(
                MANIFEST,
                os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW,
                0o600,
                dir_fd=entry,
            )
            with os.fdopen(manifest_fd, "w", encoding="utf-8") as out:
                json.dump(asdict(record), out, sort_keys=True)
                out.write("\n")
                out.flush()
                os.fsync(out.fileno())
            sync_mount(entry)
            if record.name in os.listdir(fd):
                raise BackupError(
                    "offsite set path already exists; resolve it manually"
                )
            os.rename(stage, record.name, src_dir_fd=fd, dst_dir_fd=fd)
            published = True
            sync_mount(fd)
    finally:
        if not published:
            with child_dir(fd, stage) as entry:
                for name in (MANIFEST, CIPHER):
                    try:
                        os.unlink(name, dir_fd=entry)
                    except FileNotFoundError:
                        pass
            os.rmdir(stage, dir_fd=fd)


def current_bundle(
    fd: int, backup_id: str, database: str, key_digest: str
) -> Bundle | None:
    name = PREFIX + backup_id
    if name not in os.listdir(fd):
        return None
    with child_dir(fd, name) as entry:
        record = manifest(entry, name)
        if (record.database, record.recipient_sha256) != (database, key_digest):
            raise BackupError(
                "offsite set ID already exists for another database or recipient"
            )
        with regular(entry, CIPHER) as stream:
            verify_cipher(stream, record)
    return record


def copy(config: dict[str, str], target: Path) -> None:
    recipient = config.get("BACKUP_AGE_RECIPIENT", "")
    if not RECIPIENT.fullmatch(recipient):
        raise BackupError("set BACKUP_AGE_RECIPIENT to a native age public recipient")
    keep_value = config.get("BACKUP_OFFSITE_KEEP", "3")
    if not re.fullmatch(r"[1-9][0-9]{0,3}", keep_value) or int(keep_value) > 1000:
        raise BackupError("BACKUP_OFFSITE_KEEP must be an integer from 1 to 1000")
    source = ROOT / config.get("BACKUP_DIR", "backups")
    env = os.environ | {
        "BACKUP_DIR": str(source),
        "BACKUP_DATABASE": config.get("BACKUP_DATABASE", ""),
    }
    key_digest = hashlib.sha256(recipient.encode()).hexdigest()
    started = time.perf_counter()
    # Check the target even when there is no local backup, to report a missing disk explicitly.
    source_device = source.stat().st_dev if source.exists() else ROOT.stat().st_dev
    with offsite(target, source_device=source_device) as fd, write_lock(fd):
        if not source.is_dir():
            raise BackupError(
                "local backup directory is missing; run make backup first"
            )
        with (
            receipt_dir(source) as receipts,
            tempfile.TemporaryDirectory(prefix="aegis-offsite-", dir="/tmp") as temp,
        ):
            work = Path(temp)
            if work.stat().st_dev == os.fstat(fd).st_dev:
                raise BackupError(
                    "private staging directory must be on a local filesystem"
                )
            snapshot = snapshot_latest(work, env)
            backup_id = snapshot.name.removeprefix("aegis-")
            database = local_database(snapshot)
            local_bytes = sum(path.stat().st_size for path in snapshot.iterdir())
            record = current_bundle(fd, backup_id, database, key_digest)
            if record is None:
                encrypted = work / CIPHER
                size, sha256 = encrypt(snapshot, encrypted, recipient)
                record = Bundle(FORMAT, backup_id, database, key_digest, size, sha256)
                write_receipt(receipts, record)
                publish(fd, encrypted, record)
                action = "published"
            else:
                if not has_receipt(receipts, record):
                    raise BackupError(
                        "existing copy has no matching local receipt; keep it and create a new B1 set"
                    )
                action = "already present; readback verified"
            print(
                f"backup-offsite: {action} {record.name}; local {local_bytes} bytes; "
                f"encrypted {record.size} bytes; SHA-256 readback OK; {time.perf_counter() - started:.2f} s",
                flush=True,
            )
            try:
                sync_mount(fd)
                removed = apply_retention(fd, receipts, record, int(keep_value))
            except (BackupError, OSError):
                raise BackupError(
                    "offsite copy verified, but retention stopped or was incomplete"
                ) from None
            print(
                f"backup-offsite: retention removed {removed}; keep newest {keep_value} verified copies"
            )


def public_digest(identity: BinaryIO) -> str:
    result = subprocess.run(
        ["age-keygen", "-y"],
        stdin=identity,
        stdout=subprocess.PIPE,
        stderr=subprocess.DEVNULL,
        check=False,
    )
    identity.seek(0)
    try:
        public = result.stdout.decode("ascii").strip()
    except UnicodeError:
        public = ""
    if result.returncode or not RECIPIENT.fullmatch(public):
        raise BackupError("identity file must contain one native age key")
    return hashlib.sha256(public.encode()).hexdigest()


def decrypt(
    cipher: BinaryIO, identity: BinaryIO, record: Bundle, snapshot: Path
) -> None:
    expected = components(record.id)
    seen: set[str] = set()
    key_fd = identity.fileno()
    with subprocess.Popen(
        ["age", "--decrypt", "--identity", f"/proc/self/fd/{key_fd}"],
        stdin=cipher,
        stdout=subprocess.PIPE,
        stderr=subprocess.DEVNULL,
        pass_fds=(key_fd,),
    ) as age:
        assert age.stdout is not None
        try:
            with tarfile.open(fileobj=age.stdout, mode="r|") as archive:
                total = 0
                for member in archive:
                    total += member.size
                    if (
                        member.name not in expected - seen
                        or member.type not in {tarfile.REGTYPE, tarfile.AREGTYPE}
                        or member.sparse is not None
                        or member.size < 0
                        or total > record.size
                    ):
                        raise BackupError(
                            "decrypted archive contains unsupported, duplicate, or oversized entries"
                        )
                    source = archive.extractfile(member)
                    if source is None:
                        raise BackupError("decrypted archive member is not readable")
                    with source, (snapshot / member.name).open("xb") as out:
                        shutil.copyfileobj(source, out, BUF)
                    seen.add(member.name)
            # Wait for the final authenticated age chunk even after the tar end marker.
            while age.stdout.read(BUF):
                pass
        except (
            tarfile.TarError,
            BackupError,
            OSError,
            ValueError,
            IndexError,
            RecursionError,
        ) as error:
            if age.poll() is None:
                age.kill()
            if isinstance(error, BackupError):
                raise
            raise BackupError(
                "age authentication failed or decrypted archive could not be unpacked"
            ) from None
        if age.wait() or seen != expected:
            raise BackupError(
                "age authentication failed or the decrypted backup is incomplete"
            )


def choose_bundle(
    fd: int, key_digest: str, requested: str, database: str
) -> list[Bundle]:
    if requested:
        name = PREFIX + set_id(requested.removeprefix(PREFIX).removeprefix("aegis-"))
        with child_dir(fd, name) as entry:
            record = manifest(entry, name)
        choices = [record]
    else:
        choices = list(list_bundles(fd))
    matching = [
        record
        for record in choices
        if record.recipient_sha256 == key_digest
        and (not database or record.database == database)
    ]
    if not matching:
        raise BackupError(
            "no offsite backup matches the supplied identity, database, or set ID"
        )
    if len({record.database for record in matching}) > 1:
        raise BackupError(
            "offsite directory has several databases; set BACKUP_DATABASE or BACKUP_SET"
        )
    return matching


def unpack(
    fd: int,
    identity: BinaryIO,
    work: Path,
    requested: str,
    database: str,
) -> tuple[Bundle, Path]:
    for record in choose_bundle(fd, public_digest(identity), requested, database):
        snapshot = work / f"aegis-{record.id}"
        try:
            with child_dir(fd, record.name) as entry, regular(entry, CIPHER) as cipher:
                verify_cipher(cipher, record)
                snapshot.mkdir(mode=0o700)
                decrypt(cipher, identity, record, snapshot)
            env = os.environ | {"BACKUP_DATABASE": record.database}
            if not verify_backup(snapshot, env):
                raise BackupError(
                    "decrypted backup failed the existing backup verifier"
                )
            return record, snapshot
        except (BackupError, OSError) as error:
            if snapshot.exists():
                shutil.rmtree(snapshot)
            if requested:
                raise
            reason = (
                error
                if isinstance(error, BackupError)
                else BackupError("could not read this bundle")
            )
            warn_invalid(record, reason)
    raise BackupError("no intact offsite archive is available")


def recover(config: dict[str, str], target: Path, args: argparse.Namespace) -> None:
    key = Path(args.identity_file).absolute() if args.identity_file else None
    if key is None or key.name == ".env" or key.is_relative_to(ROOT):
        raise BackupError(
            "pass a private age identity file outside the repository (BACKUP_IDENTITY_FILE)"
        )
    database = config.get("BACKUP_DATABASE", "")
    started = time.perf_counter()
    with (
        offsite(target) as fd,
        directory(key.parent) as key_dir,
        regular(key_dir, key.name) as identity,
    ):
        require_private(
            identity.fileno(),
            "identity file must be private and owned by you (mode 600 or 400)",
        )
        if os.fstat(identity.fileno()).st_dev == os.fstat(fd).st_dev:
            raise BackupError(
                "keep the private key on a different filesystem from the offsite copy"
            )
        recovery = Path(args.output_dir).absolute() if args.output_dir else None
        if args.action == "extract":
            if recovery is None:
                raise BackupError(
                    "specify an existing private local BACKUP_RECOVERY_DIR"
                )
            with directory(recovery) as local:
                info = os.fstat(local)
                if (
                    info.st_dev == os.fstat(fd).st_dev
                    or info.st_uid != os.getuid()
                    or info.st_mode & 0o077
                ):
                    raise BackupError(
                        "recovery output must be a private local directory owned by you"
                    )
        base = recovery if args.action == "extract" else Path("/tmp")
        with tempfile.TemporaryDirectory(
            prefix="aegis-offsite-restore-", dir=base
        ) as temp:
            work = Path(temp)
            if work.stat().st_dev == os.fstat(fd).st_dev:
                raise BackupError(
                    "restore staging directory must be on a local filesystem"
                )
            record, snapshot = unpack(fd, identity, work, args.set, database)
            unpack_seconds = time.perf_counter() - started
            if args.action == "restore-test":
                env = os.environ | {
                    "BACKUP_DIR": str(work),
                    "BACKUP_DATABASE": record.database,
                }
                with subprocess.Popen(
                    [RESTORE, snapshot], cwd=ROOT, env=env
                ) as restore:
                    try:
                        status = restore.wait()
                    except KeyboardInterrupt:
                        if restore.poll() is None:
                            restore.terminate()
                        restore.wait()
                        raise
                if status:
                    raise BackupError(f"isolated restore check failed (exit {status})")
            else:
                assert recovery is not None
                out = recovery / snapshot.name
                if out.exists() or out.is_symlink():
                    raise BackupError("recovery output already exists")
                snapshot.rename(out)
                print(f"offsite: verified set extracted to {out}")
        if args.action == "restore-test":
            print(
                f"restore-test-offsite: OK {record.name}; encrypted {record.size} bytes; "
                f"readback, decrypt and verify {unpack_seconds:.2f} s; "
                f"end-to-end recovery drill {time.perf_counter() - started:.2f} s",
            )


def terminate(_signum: int, _frame: object) -> None:
    raise KeyboardInterrupt


def main() -> int:
    signal.signal(signal.SIGTERM, terminate)
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("action", choices=("keygen", "copy", "restore-test", "extract"))
    parser.add_argument(
        "--identity-file", default=os.environ.get("BACKUP_IDENTITY_FILE")
    )
    parser.add_argument("--set", default=os.environ.get("BACKUP_SET", ""))
    parser.add_argument("--output-dir", default=os.environ.get("BACKUP_RECOVERY_DIR"))
    args = parser.parse_args()
    os.umask(0o077)
    try:
        if not shutil.which("age") or not shutil.which("age-keygen"):
            raise BackupError("age is required; install it with sudo apt install age")
        if args.action == "keygen":
            if not sys.stdout.isatty():
                raise BackupError(
                    "run make backup-keygen directly in a private interactive terminal"
                )
            print(
                "Record the private identity once on paper or a separate removable drive. "
                "Keep it outside the repository, .env, and backup drive. "
                "Copy only the public age1 recipient into BACKUP_AGE_RECIPIENT.",
                file=sys.stderr,
                flush=True,
            )
            os.execvp("age-keygen", ["age-keygen"])
        config = settings()
        target = Path(config.get("BACKUP_OFFSITE_DIR", "/mnt/d/aegisnexus-backups"))
        if args.action == "copy":
            copy(config, target)
        else:
            recover(config, target, args)
    except BackupError as error:
        print(f"offsite: {error}", file=sys.stderr)
        return 1
    except OSError as error:
        print(
            f"offsite: filesystem or command error: {error.strerror}", file=sys.stderr
        )
        return 1
    except subprocess.CalledProcessError as error:
        print(
            f"offsite: isolated restore check failed (exit {error.returncode})",
            file=sys.stderr,
        )
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
