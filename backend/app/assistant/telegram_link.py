"""Linking a Telegram account to a dashboard user (ADR 0011 T4).

The web (an authenticated user) creates a one-time code; the same person sends it to the bot.
Only the SHA-256 of the code is stored. A link gives the Telegram account the right to ASK as that
user, with that user's role. It never gives approval rights: approvals read
`users.telegram_chat_id`, which this module does not touch.
"""

import hashlib
import secrets
from dataclasses import dataclass
from datetime import datetime, timedelta
from uuid import UUID

from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncConnection

from app.auth.audit import audit_event
from app.core.config import Settings

ALPHABET = "ABCDEFGHJKLMNPQRSTUVWXYZ23456789"  # no 0/O/1/I
CODE_LENGTH = 10  # 32^10 = 50 bits, for 10 minutes and a few attempts


@dataclass(frozen=True)
class LinkedUser:
    user_id: UUID
    username: str
    role: str


def _hash(code: str) -> str:
    return hashlib.sha256(code.encode()).hexdigest()


def normalise(code: str) -> str:
    return "".join(c for c in code.upper() if c not in " -")


async def create_code(
    conn: AsyncConnection,
    settings: Settings,
    now: datetime,
    user_id: UUID,
    username: str,
    ip: str | None,
) -> tuple[str, datetime]:
    """A new code replaces the user's previous one."""
    code = "".join(secrets.choice(ALPHABET) for _ in range(CODE_LENGTH))
    expires = now + timedelta(seconds=settings.telegram_link_code_ttl_seconds)
    await conn.execute(
        text(
            "INSERT INTO telegram_link_codes (user_id, code_hash, expires_at, created_at) "
            "VALUES (:u, :h, :e, :now) ON CONFLICT (user_id) DO UPDATE SET "
            "code_hash = EXCLUDED.code_hash, expires_at = EXCLUDED.expires_at, "
            "created_at = EXCLUDED.created_at"
        ),
        {"u": user_id, "h": _hash(code), "e": expires, "now": now},
    )
    await audit_event(
        conn, now, actor_id=username, action="assistant.telegram_code",
        entity_type="user", entity_id=user_id, ip=ip,
    )  # fmt: skip
    return code, expires


async def burn_code(conn: AsyncConnection, code: str) -> None:
    """A code that was posted but not used (stale, throttled, wrong chat) may have been seen by
    others in a group: it must not stay valid."""
    await conn.execute(
        text("DELETE FROM telegram_link_codes WHERE code_hash = :h"), {"h": _hash(normalise(code))}
    )


async def too_many(
    conn: AsyncConnection,
    settings: Settings,
    now: datetime,
    action: str,
    sender: int | None,
    limit: int | None = None,
) -> bool:
    """Throttle computed from audit_logs (like the login throttle): survives restarts.
    `sender=None` counts everybody."""
    since = now - timedelta(seconds=settings.telegram_link_code_ttl_seconds)
    n = await conn.scalar(
        text(
            "SELECT count(*) FROM audit_logs WHERE action = :a AND actor_type = 'telegram' "
            "AND (CAST(:s AS text) IS NULL OR actor_id = :s) AND ts > :since"
        ),
        {"a": action, "s": None if sender is None else str(sender), "since": since},
    )
    return int(n or 0) >= (limit or settings.telegram_link_max_failures)


async def consume_code(
    conn: AsyncConnection,
    settings: Settings,
    now: datetime,
    code: str,
    sender: int,
    sender_name: str | None,
) -> LinkedUser | str:
    """The linked user, or why not: "throttled" | "invalid". Single use: the row is deleted by
    the same statement that reads it, so two racing messages cannot both succeed."""
    if await too_many(conn, settings, now, "assistant.telegram_link_failed", sender):
        await burn_code(conn, code)
        return "throttled"
    row = (
        await conn.execute(
            text(
                "DELETE FROM telegram_link_codes c USING users u WHERE c.code_hash = :h "
                "AND c.expires_at > :now AND u.id = c.user_id AND u.is_active "
                "RETURNING u.id, u.username, u.role"
            ),
            {"h": _hash(normalise(code)), "now": now},
        )
    ).first()
    if row is None:
        await audit_event(
            conn, now, actor_type="telegram", actor_id=str(sender),
            action="assistant.telegram_link_failed",
        )  # fmt: skip
        return "invalid"
    # one Telegram account <-> one user: the newest link wins on both sides
    await conn.execute(
        text("DELETE FROM telegram_links WHERE user_id = :u OR telegram_user_id = :t"),
        {"u": row.id, "t": sender},
    )
    await conn.execute(
        text(
            "INSERT INTO telegram_links (user_id, telegram_user_id, telegram_username, linked_at) "
            "VALUES (:u, :t, :n, :now)"
        ),
        {"u": row.id, "t": sender, "n": sender_name, "now": now},
    )
    await audit_event(
        conn, now, actor_type="telegram", actor_id=str(sender), action="assistant.telegram_linked",
        entity_type="user", entity_id=row.id, details={"username": row.username},
    )  # fmt: skip
    return LinkedUser(row.id, row.username, row.role)


async def linked_user(conn: AsyncConnection, sender: int) -> LinkedUser | None:
    """Role and active flag are read at the time of every message, never cached."""
    row = (
        await conn.execute(
            text(
                "SELECT u.id, u.username, u.role FROM telegram_links l JOIN users u "
                "ON u.id = l.user_id WHERE l.telegram_user_id = :t AND u.is_active"
            ),
            {"t": sender},
        )
    ).first()
    return None if row is None else LinkedUser(row.id, row.username, row.role)


async def unlink(
    conn: AsyncConnection,
    now: datetime,
    *,
    user_id: UUID | None = None,
    sender: int | None = None,
    actor_id: str,
    actor_type: str,
    ip: str | None = None,
) -> bool:
    """By dashboard user (web) or by Telegram account (/unlink). Open codes are dropped too."""
    assert (user_id is None) != (sender is None)
    gone = await conn.scalar(
        text(
            "DELETE FROM telegram_links WHERE user_id = CAST(:u AS uuid) "
            "OR telegram_user_id = CAST(:t AS bigint) RETURNING user_id"
        ),
        {"u": user_id, "t": sender},
    )
    owner = gone or user_id
    if owner is not None:
        await conn.execute(text("DELETE FROM telegram_link_codes WHERE user_id = :u"), {"u": owner})
    if gone is None:
        return False
    await audit_event(
        conn, now, actor_type=actor_type, actor_id=actor_id, action="assistant.telegram_unlinked",
        entity_type="user", entity_id=gone, ip=ip,
    )  # fmt: skip
    return True
