from uuid import UUID

from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncConnection


async def make_server(conn: AsyncConnection, hostname: str = "web-1") -> UUID:
    row = await conn.execute(
        text("INSERT INTO servers (hostname, agent_token_hash) VALUES (:h, 'hash') RETURNING id"),
        {"h": hostname},
    )
    return row.scalar_one()
