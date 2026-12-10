"""Daily partition management for ``metric_samples``.

The backend's maintenance loop schedules it (through the owner's SECURITY DEFINER functions,
migration 0014); by hand:

    uv run python -m app.services.partitions ensure [--days-ahead 3]
    uv run python -m app.services.partitions prune  [--retention-days 30]
"""

import argparse
import asyncio
import re
from datetime import UTC, date, datetime, timedelta

from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncConnection

PARENT_TABLE = "metric_samples"
_BOUND_RE = re.compile(r"FROM \('([^']+)'\) TO \('([^']+)'\)")


def partition_name(day: date) -> str:
    return f"{PARENT_TABLE}_p{day:%Y%m%d}"


def utc_today() -> date:
    return datetime.now(UTC).date()


def _parse_bound(raw: str) -> datetime:
    # Rendered as e.g. '2026-11-29 00:00:00+00' (session time zone forced to UTC below).
    if re.search(r"[+-]\d{2}$", raw):
        raw += ":00"
    return datetime.fromisoformat(raw)


async def ensure_partitions(
    conn: AsyncConnection, days_ahead: int = 3, today: date | None = None, days_back: int = 0
) -> list[str]:
    """Create partitions for today and the next ``days_ahead`` days. Idempotent.

    ``days_back`` additionally covers that many past days (ingestion accepts samples up to
    24 h old, so the maintenance loop keeps yesterday's partition too).

    Returns the names of partitions that were actually created by this call.
    """
    if days_ahead < 0 or days_back < 0:
        raise ValueError("days_ahead and days_back must be >= 0")
    start_day = (today or utc_today()) - timedelta(days=days_back)
    existing = set(await _partition_names(conn))
    created: list[str] = []
    for offset in range(days_back + days_ahead + 1):
        day = start_day + timedelta(days=offset)
        name = partition_name(day)
        if name in existing:
            continue
        # Identifiers/dates come from our own formatting, never from user input.
        await conn.execute(
            text(
                f"CREATE TABLE IF NOT EXISTS {name} PARTITION OF {PARENT_TABLE} "
                f"FOR VALUES FROM ('{day:%Y-%m-%d} 00:00:00+00') "
                f"TO ('{day + timedelta(days=1):%Y-%m-%d} 00:00:00+00')"
            )
        )
        created.append(name)
    return created


async def drop_old_partitions(
    conn: AsyncConnection, retention_days: int = 30, today: date | None = None
) -> list[str]:
    """Drop partitions whose whole range is older than ``retention_days`` days.

    A partition is dropped only if its upper bound is <= (today 00:00 UTC - retention_days).
    Returns the names of dropped partitions.
    """
    if retention_days < 0:
        raise ValueError("retention_days must be >= 0")
    day = today or utc_today()
    cutoff = datetime(day.year, day.month, day.day, tzinfo=UTC) - timedelta(days=retention_days)
    dropped: list[str] = []
    for name, upper in await _partition_bounds(conn):
        if upper <= cutoff:
            await conn.execute(text(f"DROP TABLE {name}"))
            dropped.append(name)
    return dropped


async def ensure_partitions_as_service(
    conn: AsyncConnection, days_ahead: int = 3, days_back: int = 0
) -> list[str]:
    """The backend's path (Stage 12b, G10): the service role does not own `metric_samples`, so it
    calls the owner's SECURITY DEFINER function (migration 0014: today from the server clock,
    days_ahead 0..14, days_back 0..2). Same partition names and bounds as ensure_partitions."""
    rows = await conn.execute(
        text("SELECT aegis_ensure_metric_partitions(:a, :b)"), {"a": days_ahead, "b": days_back}
    )
    return [r[0] for r in rows]


async def drop_old_partitions_as_service(
    conn: AsyncConnection, retention_days: int = 30
) -> list[str]:
    """The backend's path for retention: the owner's function (migration 0014) drops only
    partitions entirely older than retention_days (>= 7) before today 00:00 UTC."""
    rows = await conn.execute(
        text("SELECT aegis_drop_old_metric_partitions(:r)"), {"r": retention_days}
    )
    return [r[0] for r in rows]


async def _partition_names(conn: AsyncConnection) -> list[str]:
    return [name for name, _ in await _partition_bounds(conn)]


async def _partition_bounds(conn: AsyncConnection) -> list[tuple[str, datetime]]:
    """(partition name, exclusive upper bound) for every partition of the parent table."""
    await conn.execute(text("SET LOCAL TIME ZONE 'UTC'"))
    rows = await conn.execute(
        text(
            """
            SELECT c.relname, pg_get_expr(c.relpartbound, c.oid)
            FROM pg_inherits i
            JOIN pg_class c ON c.oid = i.inhrelid
            WHERE i.inhparent = CAST(:parent AS regclass)
            ORDER BY c.relname
            """
        ),
        {"parent": PARENT_TABLE},
    )
    result: list[tuple[str, datetime]] = []
    for name, bound in rows:
        match = _BOUND_RE.search(bound or "")
        if match is None:  # e.g. a DEFAULT partition; not ours to manage
            continue
        result.append((name, _parse_bound(match.group(2))))
    return result


async def _main(argv: list[str] | None = None) -> None:
    from app.db.session import dispose_engine, get_engine

    parser = argparse.ArgumentParser(prog="python -m app.services.partitions")
    sub = parser.add_subparsers(dest="command", required=True)
    p_ensure = sub.add_parser("ensure", help="create today + N future daily partitions")
    p_ensure.add_argument("--days-ahead", type=int, default=3)
    p_prune = sub.add_parser("prune", help="drop partitions entirely older than retention")
    p_prune.add_argument("--retention-days", type=int, default=30)
    args = parser.parse_args(argv)

    try:
        async with get_engine().begin() as conn:
            if args.command == "ensure":
                names = await ensure_partitions_as_service(conn, args.days_ahead)
                print(f"created {len(names)} partition(s): {', '.join(names) or '-'}")
            else:
                names = await drop_old_partitions_as_service(conn, args.retention_days)
                print(f"dropped {len(names)} partition(s): {', '.join(names) or '-'}")
    finally:
        await dispose_engine()


if __name__ == "__main__":
    asyncio.run(_main())
