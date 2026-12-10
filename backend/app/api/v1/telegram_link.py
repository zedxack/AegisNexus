"""`/api/v1/telegram-link`: a signed-in user links or unlinks their OWN Telegram account for the
assistant (ADR 0011 T4). Any role; CSRF and Origin checks come from the auth dependencies."""

from typing import Any

from fastapi import APIRouter, HTTPException, Request, status
from sqlalchemy import text

from app.assistant import telegram_link
from app.assistant.telegram_bot import command_name
from app.auth.deps import Engine, Viewer, client_ip, utcnow
from app.core.config import get_settings
from app.services.runtime import telegram_unavailable_reason

router = APIRouter(prefix="/telegram-link", tags=["telegram"])


@router.get("")
async def link_status(engine: Engine, who: Viewer) -> dict[str, Any]:
    async with engine.connect() as conn:
        reason = await telegram_unavailable_reason(conn)
        row = (
            await conn.execute(
                text("SELECT telegram_username, linked_at FROM telegram_links WHERE user_id = :u"),
                {"u": who.user_id},
            )
        ).first()
    return {
        "linked": row is not None,
        "telegram_username": row.telegram_username if row else None,
        "linked_at": row.linked_at.isoformat() if row else None,
        "command": command_name(get_settings()),
        "available": reason is None,
        "reason": reason,  # "not_configured" | "unknown" when a code cannot be used
    }


@router.post("/code")
async def create_code(request: Request, engine: Engine, who: Viewer) -> dict[str, Any]:
    """The code is returned exactly once; the database keeps only its hash. Refused (409) while
    the Telegram channel does not exist: such a code could never be used."""
    async with engine.begin() as conn:
        if (reason := await telegram_unavailable_reason(conn)) is not None:
            raise HTTPException(status.HTTP_409_CONFLICT, f"telegram channel unavailable: {reason}")
        code, expires = await telegram_link.create_code(
            conn, get_settings(), utcnow(), who.user_id, who.username, client_ip(request)
        )
    return {"code": code, "expires_at": expires.isoformat()}


@router.delete("")
async def revoke(request: Request, engine: Engine, who: Viewer) -> dict[str, Any]:
    async with engine.begin() as conn:
        gone = await telegram_link.unlink(
            conn, utcnow(), user_id=who.user_id, actor_type="user", actor_id=who.username,
            ip=client_ip(request),
        )  # fmt: skip
    return {"linked": False, "revoked": gone}
