"""Single asyncio background task: partitions, retention and offline detection.

Started from the FastAPI lifespan. Every job runs in its own try/except, so an error is
logged and the loop (and the app) keeps going.
"""

import asyncio
import logging
import time
from collections.abc import Awaitable, Callable
from dataclasses import dataclass

from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncEngine

from app.core.config import Settings
from app.services.commands import expire_commands
from app.services.partitions import (
    drop_old_partitions_as_service,
    ensure_partitions_as_service,
)

log = logging.getLogger("aegisnexus.maintenance")


async def run_ensure_partitions(engine: AsyncEngine, days_ahead: int) -> list[str]:
    # days_back=1: ingestion accepts samples up to 24 h old, which may be "yesterday".
    async with engine.begin() as conn:
        return await ensure_partitions_as_service(conn, days_ahead=days_ahead, days_back=1)


async def run_prune(engine: AsyncEngine, retention_days: int) -> list[str]:
    async with engine.begin() as conn:
        return await drop_old_partitions_as_service(conn, retention_days=retention_days)


async def mark_stale_servers_offline(
    engine: AsyncEngine, offline_after_seconds: float
) -> list[str]:
    """online -> offline for servers silent longer than the threshold; one audit row each."""
    async with engine.begin() as conn:
        rows = await conn.execute(
            text(
                """
                WITH stale AS (
                    UPDATE servers
                       SET status = 'offline', updated_at = now()
                     WHERE status = 'online' AND is_active
                       AND last_seen_at < now() - make_interval(secs => :secs)
                    RETURNING id, hostname, last_seen_at
                ), audit AS (
                    INSERT INTO audit_logs (actor_type, actor_id, action, entity_type,
                                            entity_id, details)
                    SELECT 'system', 'maintenance', 'server.offline', 'server', id::text,
                           jsonb_build_object('hostname', hostname, 'last_seen_at', last_seen_at)
                      FROM stale
                )
                SELECT hostname FROM stale
                """
            ),
            {"secs": offline_after_seconds},
        )
        return [r[0] for r in rows]


async def run_expire_commands(engine: AsyncEngine) -> dict[str, int] | None:
    async with engine.begin() as conn:
        counts = await expire_commands(conn)
    return {k: v for k, v in counts.items() if v} or None


@dataclass
class _Job:
    name: str
    interval: float
    fn: Callable[[], Awaitable[object]]
    next_due: float = 0.0


async def run_maintenance(
    engine: AsyncEngine,
    settings: Settings,
    clock: Callable[[], float] = time.monotonic,
    sleep: Callable[[float], Awaitable[None]] = asyncio.sleep,
) -> None:
    """Run forever (until cancelled). All jobs are due immediately at startup.

    `clock`/`sleep` are injectable so tests can drive time instead of sleeping."""
    jobs = [
        _Job(
            "partitions",
            settings.partition_check_interval_seconds,
            lambda: run_ensure_partitions(engine, settings.partition_days_ahead),
        ),
        _Job(
            "prune",
            settings.prune_interval_seconds,
            lambda: run_prune(engine, settings.retention_days),
        ),
        _Job(
            "offline",
            settings.offline_check_interval_seconds,
            lambda: mark_stale_servers_offline(engine, settings.offline_after_seconds),
        ),
        _Job(
            "commands",
            settings.command_check_interval_seconds,
            lambda: run_expire_commands(engine),
        ),
    ]
    # Startup grace: agents need time to reconnect after a backend restart (last_seen_at is
    # stale from the downtime), so do not judge anyone offline until offline_after + one check
    # interval has passed since process start.
    started = clock()
    for job in jobs:
        if job.name == "offline":
            job.next_due = (
                started + settings.offline_after_seconds + settings.offline_check_interval_seconds
            )
    log.info("maintenance loop started")
    while True:
        now = clock()
        for job in jobs:
            if now < job.next_due:
                continue
            job.next_due = now + job.interval
            try:
                result = await job.fn()
                if result:
                    log.info("maintenance job %s: %s", job.name, result)
            except asyncio.CancelledError:
                raise
            except Exception:
                log.exception("maintenance job %s failed; will retry", job.name)
        await sleep(max(0.01, min(j.next_due for j in jobs) - clock()))
