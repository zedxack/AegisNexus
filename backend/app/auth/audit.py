"""audit_logs writer for API events (with the client IP, which the responder's helper lacks)."""

import json
from datetime import datetime
from typing import Any

from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncConnection


async def audit_event(
    conn: AsyncConnection,
    now: datetime,
    *,
    actor_id: str | None,
    action: str,
    entity_type: str | None = None,
    entity_id: object = None,
    details: dict[str, Any] | None = None,
    ip: str | None = None,
    actor_type: str = "user",
) -> None:
    await conn.execute(
        text(
            "INSERT INTO audit_logs (ts, actor_type, actor_id, action, entity_type, entity_id, "
            "details, source_ip) VALUES (:ts, :at, :ai, :a, :et, :eid, CAST(:d AS jsonb), "
            "CAST(:ip AS inet))"
        ),
        {
            "ts": now, "at": actor_type, "ai": actor_id, "a": action, "et": entity_type,
            "eid": None if entity_id is None else str(entity_id),
            "d": json.dumps(details or {}, default=str), "ip": ip,
        },
    )  # fmt: skip
