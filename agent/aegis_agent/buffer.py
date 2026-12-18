"""A durable, bounded SQLite FIFO for unsent metric samples."""

import fcntl
import logging
import math
import os
import sqlite3
import time
from collections.abc import Callable, Iterable
from datetime import datetime
from pathlib import Path
from typing import BinaryIO

from aegis_agent.collector import Sample
from aegis_agent.config import Config

log = logging.getLogger("aegis_agent.buffer")
MAX_SAMPLES_PER_REQUEST = 1000
MIB = 1024**2


def _encodable(sample: Sample) -> bool:
    # A Linux mount path can be decoded by Python with surrogate escapes. SQLite and the
    # HTTP peer both require valid UTF-8, so reject it before it can invalidate a collection.
    try:
        sample.metric.encode()
        sample.label.encode()
    except UnicodeEncodeError:
        return False
    return True


class SampleBuffer:
    """One writer per queue. IDs survive restart and are never reused for a later sample."""

    def __init__(self, cfg: Config, clock: Callable[[], float] = time.time) -> None:
        self._clock = clock
        self.max_age = cfg.buffer_max_age_seconds
        self.max_rows = cfg.buffer_max_rows
        path = cfg.buffer_path
        path.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
        self._lock = self._open_lock(path.with_suffix(path.suffix + ".lock"))
        try:
            # SQLite derives the WAL/SHM files' permissions from the database.
            fd = os.open(path, os.O_RDWR | os.O_CREAT | os.O_NOFOLLOW, 0o600)
            os.close(fd)
            self.db = sqlite3.connect(path, timeout=0.2)
            try:
                self._initialize(cfg)
            except BaseException:
                self.db.close()
                raise
        except BaseException:
            self._lock.close()
            raise

    @staticmethod
    def _open_lock(path: Path) -> BinaryIO:
        fd = os.open(path, os.O_RDWR | os.O_CREAT | os.O_NOFOLLOW, 0o600)
        lock = os.fdopen(fd, "r+b")
        try:
            fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except OSError:
            lock.close()
            raise
        return lock

    def _initialize(self, cfg: Config) -> None:
        # FULL auto-vacuum reclaims head pages after eviction, including when a limit is reduced.
        self.db.execute("PRAGMA auto_vacuum=FULL")
        journal = self.db.execute("PRAGMA journal_mode=WAL").fetchone()[0]
        if journal != "wal":
            raise sqlite3.OperationalError("the metric buffer requires SQLite WAL")
        self.db.execute("PRAGMA synchronous=FULL")
        self.db.execute("PRAGMA cache_spill=OFF")
        self.db.execute("PRAGMA wal_autocheckpoint=0")
        with self.db:
            self.db.execute(
                """CREATE TABLE IF NOT EXISTS pending (
                    id INTEGER PRIMARY KEY AUTOINCREMENT, enqueued_at REAL NOT NULL,
                    ts TEXT NOT NULL, metric TEXT NOT NULL, label TEXT NOT NULL, value REAL NOT NULL
                )"""
            )
            self.db.execute(
                """CREATE TABLE IF NOT EXISTS buffer_state (
                    singleton INTEGER PRIMARY KEY CHECK (singleton = 1),
                    hostname TEXT NOT NULL, backend_url TEXT NOT NULL,
                    expired INTEGER NOT NULL DEFAULT 0, overflow INTEGER NOT NULL DEFAULT 0,
                    invalid INTEGER NOT NULL DEFAULT 0
                )"""
            )
            self.db.execute(
                "INSERT OR IGNORE INTO buffer_state (singleton, hostname, backend_url) "
                "VALUES (1, ?, ?)",
                (cfg.hostname, cfg.backend_url),
            )
            if self.db.execute("SELECT hostname, backend_url FROM buffer_state").fetchone() != (
                cfg.hostname,
                cfg.backend_url,
            ):
                if len(self):
                    raise sqlite3.OperationalError(
                        "metric buffer belongs to a different host or backend"
                    )
                self.db.execute(
                    "UPDATE buffer_state SET hostname=?, backend_url=?",
                    (cfg.hostname, cfg.backend_url),
                )
        # Room for the main file, one transaction's WAL frames, and SQLite's shared index.
        # Each write is checkpointed before another write may append to the WAL.
        page_size = self.db.execute("PRAGMA page_size").fetchone()[0]
        max_bytes = cfg.buffer_max_mb * MIB
        self._page_limit = (max_bytes - max(MIB // 16, max_bytes // 20)) // (2 * page_size + 24)
        self._checkpoint_pending = False
        self._checkpoint()
        self._apply_smaller_limits()
        log.info(
            "disk buffer: queued=%d expired_total=%d overflow_total=%d invalid_total=%d "
            "limit=%d MiB/%d rows",
            len(self),
            self.expired,
            self.overflow,
            self.invalid,
            cfg.buffer_max_mb,
            self.max_rows,
        )

    @property
    def expired(self) -> int:
        return int(self.db.execute("SELECT expired FROM buffer_state").fetchone()[0])

    @property
    def overflow(self) -> int:
        return int(self.db.execute("SELECT overflow FROM buffer_state").fetchone()[0])

    @property
    def invalid(self) -> int:
        return int(self.db.execute("SELECT invalid FROM buffer_state").fetchone()[0])

    def __len__(self) -> int:
        return int(self.db.execute("SELECT count(*) FROM pending").fetchone()[0])

    def _checkpoint(self) -> None:
        try:
            self._checkpoint_pending = bool(
                self.db.execute("PRAGMA wal_checkpoint(TRUNCATE)").fetchone()[0]
            )
        except sqlite3.Error:
            self._checkpoint_pending = True
        if self._checkpoint_pending:
            log.warning(
                "disk buffer WAL checkpoint unavailable; writes wait for the next checkpoint"
            )

    def _before_write(self) -> None:
        if self._checkpoint_pending:
            self._checkpoint()
            if self._checkpoint_pending:
                raise sqlite3.OperationalError("metric buffer WAL could not be checkpointed")

    def _delete_oldest(self, count: int) -> None:
        if count:
            self.db.execute(
                "DELETE FROM pending WHERE id IN (SELECT id FROM pending ORDER BY id LIMIT ?)",
                (count,),
            )

    def _expire(self, now: float) -> int:
        return self.db.execute(
            "DELETE FROM pending WHERE enqueued_at < ?", (now - self.max_age,)
        ).rowcount

    def _record_drops(self, expired: int, overflow: int, invalid: int = 0) -> None:
        if expired or overflow or invalid:
            self.db.execute(
                "UPDATE buffer_state SET expired=expired+?, overflow=overflow+?, invalid=invalid+?",
                (expired, overflow, invalid),
            )

    def _log_drops(self, expired: int, overflow: int) -> None:
        if expired:
            log.error("disk buffer expired %d samples; expired_total=%d", expired, self.expired)
        if overflow:
            log.error(
                "disk buffer limit evicted %d samples; overflow_total=%d", overflow, self.overflow
            )

    def _apply_smaller_limits(self) -> None:
        # max_page_count cannot be set below the existing file size until pages are reclaimed.
        self.add([])
        while self.db.execute("PRAGMA page_count").fetchone()[0] > self._page_limit:
            queued = len(self)
            if not queued:
                raise sqlite3.OperationalError("metric buffer cannot fit in configured disk limit")
            count = max(1, queued // 8)
            self._before_write()
            with self.db:
                self._delete_oldest(count)
                self._record_drops(0, count)
            self._checkpoint()
            self._log_drops(0, count)
        self.db.execute(f"PRAGMA max_page_count={self._page_limit}")

    def add(self, samples: list[Sample]) -> None:
        """Append a collection atomically, evicting from the head and counting policy drops."""
        self._before_write()
        now = self._clock()
        # A permanent wire validation failure must not block otherwise valid metrics in the FIFO.
        valid = [
            sample
            for sample in samples
            if sample.ts.utcoffset() is not None
            and 0 < len(sample.metric) <= 100
            and len(sample.label) <= 255
            and math.isfinite(sample.value)
            and _encodable(sample)
        ]
        invalid = len(samples) - len(valid)
        extra_trim = 0
        step = 1
        while True:
            queued = 0
            trim = 0
            try:
                with self.db:
                    expired = self._expire(now)
                    queued = len(self)
                    trim = min(
                        queued + len(valid),
                        max(0, queued + len(valid) - self.max_rows) + extra_trim,
                    )
                    self._delete_oldest(min(trim, queued))
                    self.db.executemany(
                        "INSERT INTO pending (enqueued_at, ts, metric, label, value) "
                        "VALUES (?, ?, ?, ?, ?)",
                        (
                            (now, s.ts.isoformat(), s.metric, s.label, s.value)
                            for s in valid[max(0, trim - queued) :]
                        ),
                    )
                    self._record_drops(expired, trim, invalid)
            except sqlite3.OperationalError as error:
                if getattr(
                    error, "sqlite_errorcode", None
                ) != sqlite3.SQLITE_FULL or trim == queued + len(valid):
                    raise
                # The failed transaction rolled back. Retry with more head rows cleared.
                extra_trim += step
                step *= 2
                continue
            self._checkpoint()
            self._log_drops(expired, trim)
            if invalid:
                log.error(
                    "disk buffer refused %d invalid samples; invalid_total=%d",
                    invalid,
                    self.invalid,
                )
            return

    def peek_chunk(self) -> tuple[list[int], list[Sample]]:
        """Return the oldest rows in collection order, without consuming them."""
        now = self._clock()
        if self.db.execute(
            "SELECT 1 FROM pending WHERE enqueued_at < ? LIMIT 1", (now - self.max_age,)
        ).fetchone():
            self._before_write()
            with self.db:
                expired = self._expire(now)
                self._record_drops(expired, 0)
            self._checkpoint()
            self._log_drops(expired, 0)
        rows = self.db.execute(
            "SELECT id, ts, metric, label, value FROM pending ORDER BY id LIMIT ?",
            (MAX_SAMPLES_PER_REQUEST,),
        ).fetchall()
        return [row[0] for row in rows], [
            Sample(datetime.fromisoformat(ts), metric, label, value)
            for _, ts, metric, label, value in rows
        ]

    def acknowledge(self, ids: Iterable[int]) -> None:
        """Remove exactly the ACKed rows (some may already have been evicted while sending)."""
        self._before_write()
        with self.db:
            self.db.executemany("DELETE FROM pending WHERE id=?", ((row_id,) for row_id in ids))
        self._checkpoint()

    def close(self) -> None:
        try:
            self.db.close()
        finally:
            self._lock.close()
