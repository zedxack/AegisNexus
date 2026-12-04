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
