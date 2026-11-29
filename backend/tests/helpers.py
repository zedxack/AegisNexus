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
