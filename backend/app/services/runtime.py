"""Runtime switches stored in the database (ADR 0010).

The kill switch has two layers: the AUTOREMEDIATION_ENABLED env var (operator, needs a restart)
and a DB flag the dashboard API flips at runtime. Effective state = env AND db, so an operator
who set the env to false can never be overridden from the web.
"""

import json
from datetime import datetime

from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncConnection

from app.core.config import Settings

AUTOREMEDIATION_KEY = "autoremediation_enabled"
TELEGRAM_KEY = "telegram_assistant"  # written by the responder at start, read by the dashboard API


async def db_autoremediation_enabled(conn: AsyncConnection) -> bool:
    """The DB layer; a missing row means enabled (the default)."""
    value = await conn.scalar(
        text("SELECT value FROM runtime_settings WHERE key = :k"), {"k": AUTOREMEDIATION_KEY}
    )
    return value is not False


async def autoremediation_enabled(conn: AsyncConnection, settings: Settings) -> bool:
    return settings.autoremediation_enabled and await db_autoremediation_enabled(conn)


async def set_db_autoremediation(
    conn: AsyncConnection, enabled: bool, by: str, now: datetime
) -> None:
    await conn.execute(
        text(
            "INSERT INTO runtime_settings (key, value, updated_at, updated_by) "
            "VALUES (:k, CAST(:v AS jsonb), :now, :by) ON CONFLICT (key) DO UPDATE SET "
            "value = EXCLUDED.value, updated_at = EXCLUDED.updated_at, "
            "updated_by = EXCLUDED.updated_by"
        ),
        {"k": AUTOREMEDIATION_KEY, "v": json.dumps(enabled), "now": now, "by": by},
    )


async def set_telegram_available(conn: AsyncConnection, available: bool, now: datetime) -> None:
    """The responder is the only process that holds the bot token: it tells the dashboard
    whether the Telegram channel exists (the token itself never leaves the responder)."""
    await conn.execute(
        text(
            "INSERT INTO runtime_settings (key, value, updated_at, updated_by) "
            "VALUES (:k, CAST(:v AS jsonb), :now, 'responder') ON CONFLICT (key) DO UPDATE SET "
            "value = EXCLUDED.value, updated_at = EXCLUDED.updated_at, "
            "updated_by = EXCLUDED.updated_by"
        ),
        {"k": TELEGRAM_KEY, "v": json.dumps({"available": available}), "now": now},
    )


async def telegram_unavailable_reason(conn: AsyncConnection) -> str | None:
    """None when the channel is up; else "not_configured" (the responder says so) or "unknown"
    (it has not reported: not started yet, or an older version)."""
    value = await conn.scalar(
        text("SELECT value FROM runtime_settings WHERE key = :k"), {"k": TELEGRAM_KEY}
    )
    if value is None:
        return "unknown"
    return None if value.get("available") is True else "not_configured"
