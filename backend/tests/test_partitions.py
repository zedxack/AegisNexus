from collections.abc import AsyncIterator
from datetime import UTC, date, datetime, timedelta

import pytest
from sqlalchemy import text
from sqlalchemy.exc import DBAPIError
from sqlalchemy.ext.asyncio import AsyncEngine

from app.services.partitions import (
    drop_old_partitions,
    ensure_partitions,
    partition_name,
    utc_today,
)
from tests.helpers import make_server


def midnight(day: date) -> datetime:
    return datetime(day.year, day.month, day.day, tzinfo=UTC)


async def partitions(engine: AsyncEngine) -> set[str]:
    async with engine.connect() as conn:
        rows = await conn.execute(
            text(
                "SELECT inhrelid::regclass::text FROM pg_inherits "
                "WHERE inhparent = 'metric_samples'::regclass"
            )
        )
        return {r[0] for r in rows}


@pytest.fixture
async def extra_cleanup(engine: AsyncEngine) -> AsyncIterator[list[str]]:
    """Names of non-standard partitions a test created; dropped afterwards."""
    names: list[str] = []
    yield names
    async with engine.begin() as conn:
        for name in names:
            await conn.execute(text(f"DROP TABLE IF EXISTS {name}"))


async def test_insert_lands_in_correct_daily_partition(engine: AsyncEngine) -> None:
    today = utc_today()
    cases = [
        midnight(today) + timedelta(hours=13, minutes=5),
        midnight(today),  # lower bound is inclusive
        midnight(today + timedelta(days=1)) - timedelta(microseconds=1),  # last instant of today
        midnight(today + timedelta(days=1)),  # first instant of tomorrow
        midnight(today + timedelta(days=3)) + timedelta(hours=1),
    ]
    async with engine.begin() as conn:
        server_id = await make_server(conn)
        for ts in cases:
            await conn.execute(
                text(
                    "INSERT INTO metric_samples (server_id, ts, metric, value) "
                    "VALUES (:s, :ts, 'cpu.percent', 1.5)"
                ),
                {"s": server_id, "ts": ts},
            )
        rows = await conn.execute(
            text("SELECT ts, tableoid::regclass::text FROM metric_samples ORDER BY ts")
        )
        landed = [(ts, part) for ts, part in rows]
    assert len(landed) == len(cases)
    for ts, part in landed:
        assert part == partition_name(ts.astimezone(UTC).date())


async def test_insert_without_partition_fails_clearly(engine: AsyncEngine) -> None:
    far_future = midnight(utc_today() + timedelta(days=30))
    async with engine.begin() as conn:
        server_id = await make_server(conn)
    with pytest.raises(DBAPIError, match="no partition of relation"):
        async with engine.begin() as conn:
            await conn.execute(
                text(
                    "INSERT INTO metric_samples (server_id, ts, metric, value) "
                    "VALUES (:s, :ts, 'cpu.percent', 1)"
                ),
                {"s": server_id, "ts": far_future},
            )


async def test_ensure_partitions_is_idempotent(
    engine: AsyncEngine, extra_cleanup: list[str]
) -> None:
    today = utc_today()
    before = await partitions(engine)

    async with engine.begin() as conn:
        first = await ensure_partitions(conn, days_ahead=5)
    # today..+3 already exist from the migration; +4 and +5 are new
    assert first == [partition_name(today + timedelta(days=d)) for d in (4, 5)]
    extra_cleanup.extend(first)

    async with engine.begin() as conn:
        second = await ensure_partitions(conn, days_ahead=5)
    assert second == []

    after = await partitions(engine)
    assert after == before | set(first)


async def test_drop_old_partitions_removes_only_expired(
    engine: AsyncEngine, extra_cleanup: list[str]
) -> None:
    today = utc_today()
    days = {
        "expired_old": today - timedelta(days=40),
        "expired_edge": today - timedelta(days=31),  # upper bound == cutoff -> expired
        "kept_edge": today - timedelta(days=30),  # still overlaps the 30-day window
        "kept_recent": today - timedelta(days=5),
    }
    async with engine.begin() as conn:
        for day in days.values():
            await ensure_partitions(conn, days_ahead=0, today=day)
    names = {k: partition_name(d) for k, d in days.items()}
    extra_cleanup.extend(names[k] for k in ("kept_edge", "kept_recent"))
    before = await partitions(engine)
    assert set(names.values()) <= before

    async with engine.begin() as conn:
        dropped = await drop_old_partitions(conn, retention_days=30)

    assert sorted(dropped) == sorted([names["expired_old"], names["expired_edge"]])
    after = await partitions(engine)
    assert after == before - set(dropped)
    assert {names["kept_edge"], names["kept_recent"]} <= after
    assert {partition_name(today + timedelta(days=d)) for d in range(4)} <= after
