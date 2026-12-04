"""Login throttle computed from audit_logs (ADR 0010 s.4): survives restarts, no extra table."""

from datetime import datetime, timedelta

from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncConnection

from app.core.config import Settings


async def login_retry_after(
    conn: AsyncConnection, settings: Settings, now: datetime, username: str, ip: str | None
) -> int | None:
    """Seconds to wait when this username or IP has too many recent failures, else None."""
    since = now - timedelta(seconds=settings.login_window_seconds)
    by_user = (
        await conn.execute(
            text(
                "SELECT count(*) AS n, min(ts) AS first FROM audit_logs "
                "WHERE action = 'auth.login_failed' AND ts > :since AND actor_id = :u"
            ),
            {"since": since, "u": username},
        )
    ).one()
    wait = 0.0
    if by_user.n >= settings.login_max_failures_per_user:
        wait = max(wait, _remaining(by_user.first, settings, now))
    if ip is not None:
        by_ip = (
            await conn.execute(
                text(
                    "SELECT count(*) AS n, min(ts) AS first FROM audit_logs "
                    "WHERE action = 'auth.login_failed' AND ts > :since "
                    "AND source_ip = CAST(:ip AS inet)"
                ),
                {"since": since, "ip": ip},
            )
        ).one()
        if by_ip.n >= settings.login_max_failures_per_ip:
            wait = max(wait, _remaining(by_ip.first, settings, now))
    return max(1, int(wait) + 1) if wait > 0 else None


def _remaining(first: datetime, settings: Settings, now: datetime) -> float:
    return (first + timedelta(seconds=settings.login_window_seconds) - now).total_seconds()
