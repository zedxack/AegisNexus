"""Server-side sessions: an opaque random cookie token, only its SHA-256 is stored."""

import hashlib
import secrets
from dataclasses import dataclass
from datetime import datetime, timedelta
from uuid import UUID

from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncConnection

ROLE_RANK = {"viewer": 1, "operator": 2, "admin": 3}


@dataclass(frozen=True)
class Principal:
    user_id: UUID
    username: str
    role: str
    session_id: UUID
    csrf_token: str

    def at_least(self, role: str) -> bool:
        return ROLE_RANK[self.role] >= ROLE_RANK[role]


def hash_session_token(token: str) -> str:
    return hashlib.sha256(token.encode()).hexdigest()


async def create_session(
    conn: AsyncConnection, user_id: UUID, now: datetime, ttl_seconds: int, ip: str | None
) -> tuple[str, str]:
    """(cookie token, csrf token). The cookie token is shown once, here."""
    token = secrets.token_urlsafe(32)
    csrf = secrets.token_urlsafe(32)
    await conn.execute(
        text(
            "INSERT INTO user_sessions (user_id, token_hash, csrf_token, created_at, expires_at, "
            "source_ip) VALUES (:u, :h, :c, :now, :exp, CAST(:ip AS inet))"
        ),
        {
            "u": user_id, "h": hash_session_token(token), "c": csrf, "now": now,
            "exp": now + timedelta(seconds=ttl_seconds), "ip": ip,
        },
    )  # fmt: skip
    return token, csrf


async def lookup_session(conn: AsyncConnection, token: str, now: datetime) -> Principal | None:
    """The session must be unexpired and its user active; the role is read live, so a role
    change or `users disable` takes effect on the very next request."""
    row = (
        await conn.execute(
            text(
                "SELECT s.id AS sid, s.csrf_token, u.id AS uid, u.username, u.role "
                "FROM user_sessions s JOIN users u ON u.id = s.user_id "
                "WHERE s.token_hash = :h AND s.expires_at > :now AND u.is_active"
            ),
            {"h": hash_session_token(token), "now": now},
        )
    ).first()
    if row is None:
        return None
    return Principal(row.uid, row.username, row.role, row.sid, row.csrf_token)


async def delete_session(conn: AsyncConnection, session_id: UUID) -> None:
    await conn.execute(text("DELETE FROM user_sessions WHERE id = :i"), {"i": session_id})


async def delete_user_sessions(conn: AsyncConnection, user_id: UUID) -> int:
    res = await conn.execute(text("DELETE FROM user_sessions WHERE user_id = :u"), {"u": user_id})
    return res.rowcount
