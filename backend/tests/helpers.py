from datetime import datetime  # noqa: F401
from uuid import UUID

from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncConnection


async def make_server(conn: AsyncConnection, hostname: str = "web-1") -> UUID:
    row = await conn.execute(
        text(
            "INSERT INTO servers (hostname, agent_token_hash) VALUES (:h, md5(random()::text)) "
            "RETURNING id"
        ),
        {"h": hostname},
    )
    return row.scalar_one()


async def enroll(conn: AsyncConnection, hostname: str = "web-01", **cols: object) -> str:
    """Insert a server and return its plaintext agent token (only the hash is stored)."""
    import secrets

    from app.api.v1.ingest import hash_token

    token = secrets.token_urlsafe(32)
    cols = {"status": "unknown", "is_active": True, **cols}
    await conn.execute(
        text(
            "INSERT INTO servers (hostname, agent_token_hash, status, is_active, last_seen_at) "
            "VALUES (:h, :t, :st, :a, :ls)"
        ),
        {
            "h": hostname,
            "t": hash_token(token),
            "st": cols["status"],
            "a": cols["is_active"],
            "ls": cols.get("last_seen_at"),
        },
    )
    return token


async def add_samples(
    conn: AsyncConnection,
    server_id: UUID,
    metric: str,
    values: list[float],
    *,
    end: datetime,
    step: float = 15,
    label: str = "",
) -> None:
    """Insert len(values) samples `step` seconds apart; the LAST one is at `end`."""
    from datetime import timedelta

    n = len(values)
    for i, v in enumerate(values):
        await conn.execute(
            text(
                "INSERT INTO metric_samples (server_id, ts, metric, label, value) "
                "VALUES (:s, :ts, :m, :l, :v)"
            ),
            {"s": server_id, "ts": end - timedelta(seconds=step * (n - 1 - i)), "m": metric,
             "l": label, "v": v},
        )  # fmt: skip


async def put_samples(
    conn: AsyncConnection,
    server_id: UUID,
    metric: str,
    points: list[tuple[float, float]],
    base: datetime,
    label: str = "",
) -> None:
    """Insert (offset_seconds_from_base, value) points."""
    from datetime import timedelta

    for offset, v in points:
        await conn.execute(
            text(
                "INSERT INTO metric_samples (server_id, ts, metric, label, value) "
                "VALUES (:s, :ts, :m, :l, :v)"
            ),
            {
                "s": server_id,
                "ts": base + timedelta(seconds=offset),
                "m": metric,
                "l": label,
                "v": v,
            },
        )
