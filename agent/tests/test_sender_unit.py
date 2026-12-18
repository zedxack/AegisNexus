import random
import sqlite3
from dataclasses import replace
from datetime import UTC, datetime
from pathlib import Path

import pytest

from aegis_agent.buffer import MAX_SAMPLES_PER_REQUEST, MIB, SampleBuffer
from aegis_agent.collector import Sample
from aegis_agent.config import Config
from aegis_agent.sender import backoff_delay


def samples(n: int, first: int = 0, width: int = 0) -> list[Sample]:
    ts = datetime.now(UTC)
    return [
        Sample(ts, "cpu.percent", f"{i}:" + "\u754c" * width, float(i))
        for i in range(first, first + n)
    ]


def config(tmp_path: Path) -> Config:
    return Config("http://backend", "test-agent", "token", buffer_path=tmp_path / "buffer.db")


def test_expiry_and_counter_survive_reopen(
    tmp_path: Path, caplog: pytest.LogCaptureFixture
) -> None:
    now = 0.0
    cfg = config(tmp_path)
    buf = SampleBuffer(cfg, clock=lambda: now)
    buf.add(samples(2))
    now = 1800
    buf.add(samples(3))
    assert len(buf) == 5
    buf.close()

    now = 3601
    buf = SampleBuffer(cfg, clock=lambda: now)
    try:
        ids, chunk = buf.peek_chunk()
        assert len(ids) == len(chunk) == 3
        assert buf.expired == 2
        assert "expired_total=2" in caplog.text
    finally:
        buf.close()


def test_chunking_and_exact_ack_after_head_eviction(tmp_path: Path) -> None:
    cfg = replace(config(tmp_path), buffer_max_rows=1100)
    buf = SampleBuffer(cfg)
    try:
        buf.add(samples(1050))
        ids, chunk = buf.peek_chunk()
        assert len(ids) == len(chunk) == MAX_SAMPLES_PER_REQUEST
        assert [s.value for s in chunk] == list(range(1000))
        buf.add(samples(450, 1050))
        buf.acknowledge(ids)
        assert [s.value for s in buf.peek_chunk()[1]] == list(range(1000, 1500))
        assert buf.overflow == 400
    finally:
        buf.close()
    buf = SampleBuffer(cfg)
    try:
        assert len(buf) == 500 and buf.overflow == 400
    finally:
        buf.close()


def test_sqlite_file_and_sidecars_are_bounded(
    tmp_path: Path, caplog: pytest.LogCaptureFixture
) -> None:
    cfg = replace(config(tmp_path), buffer_max_mb=1, buffer_max_rows=100_000)
    buf = SampleBuffer(cfg)
    try:
        for i in range(15):
            buf.add(samples(200, i * 200, width=240))
            assert sum(p.stat().st_size for p in tmp_path.glob("buffer.db*")) <= MIB
        remaining = [int(s.value) for s in buf.peek_chunk()[1]]
        assert remaining == list(range(3000 - len(remaining), 3000))
        assert 0 < len(remaining) < 3000
        assert buf.overflow + len(remaining) == 3000
        assert f"overflow_total={buf.overflow}" in caplog.text
        with sqlite3.connect(cfg.buffer_path) as probe:
            assert probe.execute("PRAGMA journal_mode").fetchone() == ("wal",)
    finally:
        buf.close()


def test_smaller_limit_and_exclusive_writer(tmp_path: Path) -> None:
    cfg = config(tmp_path)
    buf = SampleBuffer(cfg)
    try:
        buf.add(samples(800, width=240))
        with pytest.raises(BlockingIOError):
            SampleBuffer(cfg)
    finally:
        buf.close()
    buf = SampleBuffer(replace(cfg, buffer_max_mb=1, buffer_max_rows=700))
    try:
        latest = [int(s.value) for s in buf.peek_chunk()[1]]
        assert latest == list(range(800 - len(latest), 800))
        assert buf.overflow + len(latest) == 800
        assert sum(p.stat().st_size for p in tmp_path.glob("buffer.db*")) <= MIB
    finally:
        buf.close()


def test_backoff_grows_is_capped_and_jittered() -> None:
    rng = random.Random(1)
    delays = [backoff_delay(n, rng=rng) for n in range(1, 12)]
    assert 0.5 <= delays[0] <= 1.0
    assert 30 <= delays[-1] <= 60  # capped at 60 s
    for n in range(1, 8):
        d = min(60, 2 ** (n - 1))
        assert d / 2 <= backoff_delay(n, rng=rng) <= d
    assert len({backoff_delay(5, rng=rng) for _ in range(20)}) > 1  # jitter
    assert 30 <= backoff_delay(100_000, rng=rng) <= 60


def test_invalid_samples_are_counted_without_blocking_valid_rows(
    tmp_path: Path, caplog: pytest.LogCaptureFixture
) -> None:
    buf = SampleBuffer(config(tmp_path))
    ts = datetime.now(UTC)
    good = Sample(ts, "cpu.percent", "", 5.0)
    try:
        buf.add(
            [
                Sample(ts, "cpu.percent", "", float("nan")),
                Sample(ts, "net.rx_bps", "", float("inf")),
                Sample(ts, "disk.used_percent", "x" * 256, 4.0),
                Sample(ts, "disk.used_percent", "\udcff", 4.0),
                good,
            ]
        )
        assert buf.peek_chunk()[1] == [good]
        assert buf.invalid == 4
        assert "invalid_total=4" in caplog.text
    finally:
        buf.close()


def test_pinned_wal_preserves_committed_rows_and_size_limit(tmp_path: Path) -> None:
    cfg = replace(config(tmp_path), buffer_max_mb=1)
    buf = SampleBuffer(cfg)
    reader = sqlite3.connect(f"{cfg.buffer_path.as_uri()}?mode=ro", uri=True)
    try:
        buf.add(samples(100, width=240))
        reader.execute("BEGIN")
        assert reader.execute("SELECT count(*) FROM pending").fetchone() == (100,)
        buf.add(samples(100, 100, width=240))
        assert cfg.buffer_path.with_suffix(".db-wal").stat().st_size > 0
        assert sum(p.stat().st_size for p in tmp_path.glob("buffer.db*")) <= MIB
        with pytest.raises(sqlite3.OperationalError, match="checkpointed"):
            buf.add(samples(50, 200, width=240))
        assert [s.value for s in buf.peek_chunk()[1]] == list(range(200))
        reader.rollback()
        buf.add(samples(50, 200, width=240))
        assert [s.value for s in buf.peek_chunk()[1]] == list(range(250))
    finally:
        reader.close()
        buf.close()
