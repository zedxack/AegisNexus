"""Outbox delivery: sends `pending` notifications to Telegram with retry + backoff.

Never logs or stores the bot token (it is part of the Bot API URL, so exception text is
redacted before it reaches the log or `notifications.last_error`).
"""

import asyncio
import logging
from datetime import UTC, datetime, timedelta

import httpx
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncEngine

from app.core.config import Settings

log = logging.getLogger("aegisnexus.notifier")

BATCH = 20


class NotifyError(Exception):
    pass


def describe_startup(settings: Settings) -> str:
    if settings.telegram_configured:
        chat = settings.telegram_chat_id or ""
        return f"Telegram notifications ENABLED (chat id ending ...{chat[-3:]})"
    return (
        "Telegram notifications DISABLED: TELEGRAM_BOT_TOKEN and/or TELEGRAM_CHAT_ID not set; "
        "outbox rows will be marked 'disabled'"
    )


def _redact(msg: str, settings: Settings) -> str:
    token = settings.telegram_bot_token.get_secret_value() if settings.telegram_bot_token else ""
    return msg.replace(token, "<token>") if token else msg


async def send_telegram(client: httpx.AsyncClient, settings: Settings, body: str) -> None:
    assert settings.telegram_bot_token is not None and settings.telegram_chat_id is not None
    token = settings.telegram_bot_token.get_secret_value()
    url = f"{settings.telegram_api_base}/bot{token}/sendMessage"
    try:
        resp = await client.post(
            url,
            json={
                "chat_id": settings.telegram_chat_id,
                "text": body,
                "disable_web_page_preview": True,
            },
        )
    except httpx.HTTPError as e:
        raise NotifyError(_redact(f"{type(e).__name__}: {e}", settings)) from None
    if resp.status_code != 200:
        # Telegram answers with {"ok": false, "description": "..."}; no token in the body.
        raise NotifyError(_redact(f"HTTP {resp.status_code}: {resp.text[:200]}", settings))
    try:
        ok = resp.json().get("ok") is True
    except ValueError:
        ok = False
    if not ok:
        raise NotifyError(_redact(f"unexpected response: {resp.text[:200]}", settings))


async def process_outbox(
    engine: AsyncEngine,
    settings: Settings,
    client: httpx.AsyncClient,
    now: datetime | None = None,
) -> int:
    """One pass. Returns the number of rows handled."""
    now = now or datetime.now(UTC)
    if not settings.telegram_configured:
        async with engine.begin() as conn:
            res = await conn.execute(
                text(
                    "UPDATE notifications SET status = 'disabled', "
                    "last_error = 'telegram not configured' WHERE status = 'pending'"
                )
            )
        return res.rowcount

    async with engine.connect() as conn:
        due = (
            await conn.execute(
                text(
                    "SELECT id, kind, payload, attempts FROM notifications "
                    "WHERE status = 'pending' AND next_attempt_at <= :now "
                    "ORDER BY created_at LIMIT :n"
                ),
                {"now": now, "n": BATCH},
            )
        ).all()
        await conn.commit()

    handled = 0
    for row in due:
        attempts = row.attempts + 1
        try:
            await send_telegram(client, settings, row.payload["text"])
        except NotifyError as e:
            exhausted = attempts >= settings.notify_max_attempts
            delay = settings.notify_backoff_base_seconds * 2 ** (attempts - 1)
            log.warning(
                "notification %s (%s) attempt %d/%d failed: %s",
                row.id,
                row.kind,
                attempts,
                settings.notify_max_attempts,
                e,
            )
            async with engine.begin() as conn:
                await conn.execute(
                    text(
                        "UPDATE notifications SET attempts = :a, last_error = :e, status = :st, "
                        "next_attempt_at = :next WHERE id = :id"
                    ),
                    {
                        "a": attempts,
                        "e": str(e),
                        "st": "failed" if exhausted else "pending",
                        "next": now + timedelta(seconds=delay),
                        "id": row.id,
                    },
                )
        else:
            async with engine.begin() as conn:
                await conn.execute(
                    text(
                        "UPDATE notifications SET attempts = :a, status = 'sent', "
                        "sent_at = :now, last_error = NULL WHERE id = :id"
                    ),
                    {"a": attempts, "now": now, "id": row.id},
                )
            log.info("notification %s (%s) sent", row.id, row.kind)
        handled += 1
    return handled


async def run_notifier(engine: AsyncEngine, settings: Settings) -> None:
    async with httpx.AsyncClient(timeout=settings.notify_http_timeout_seconds) as client:
        while True:
            try:
                await process_outbox(engine, settings, client)
            except asyncio.CancelledError:
                raise
            except Exception:
                log.exception("notifier pass failed; will retry")
            await asyncio.sleep(settings.notify_poll_seconds)
