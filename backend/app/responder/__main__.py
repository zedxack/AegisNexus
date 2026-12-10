"""Responder process: `python -m app.responder`. Exactly one instance (advisory lock).

Runs next to the analyzer but separately (ADR 0006): detection never waits for a response, and a
crashing responder never stops detection.

Exit codes: 0 clean stop, 2 invalid playbooks / bad configuration, 3 another responder running,
4 lost the lock connection.
"""

import asyncio
import contextlib
import logging
import signal
import sys
from datetime import UTC, datetime
from typing import Any

import httpx
from sqlalchemy.ext.asyncio import AsyncConnection, AsyncEngine

from app.analyzer.lock import RESPONDER_LOCK_KEY, acquire_singleton_lock, lock_still_held
from app.assistant.telegram_bot import AssistantBot, is_feedback
from app.core.config import Settings, get_settings
from app.db.session import dispose_engine, get_engine
from app.responder.approvals import (
    ApprovalKeyError,
    derive_key,
    handle_callback,
    send_approval_messages,
    sync_approval_messages,
)
from app.responder.engine import tick
from app.responder.playbooks import PlaybookError, load_playbooks, sync_playbooks
from app.responder.telegram import TelegramApi, TelegramError
from app.services.runtime import set_telegram_available

log = logging.getLogger("aegisnexus.responder")

EXIT_BAD_CONFIG = 2
EXIT_ALREADY_RUNNING = 3
EXIT_LOCK_LOST = 4


class LockLost(Exception):
    pass


async def run_ticker(
    engine: AsyncEngine,
    settings: Settings,
    lock_conn: AsyncConnection,
    tg: TelegramApi | None,
    key: bytes | None,
) -> None:
    while True:
        if not await lock_still_held(lock_conn):
            raise LockLost
        try:
            result = await tick(engine, settings, datetime.now(UTC))
            if result:
                log.info(
                    "tick: created=%d skipped=%d %s advanced=%d expired=%d",
                    result.created,
                    result.skipped,
                    result.counters,
                    result.advanced,
                    result.expired,
                )  # fmt: skip
            await send_approval_messages(engine, tg, key)
            await sync_approval_messages(engine, tg, datetime.now(UTC))
        except asyncio.CancelledError:
            raise
        except Exception:
            log.exception("responder tick failed; will retry")
        await asyncio.sleep(settings.responder_interval_seconds)


async def run_poller(
    engine: AsyncEngine,
    settings: Settings,
    tg: TelegramApi,
    key: bytes,
    bot: AssistantBot | None = None,
) -> None:
    """getUpdates long polling (no public URL needed). The offset only moves forward, so a
    poison update can never be fetched twice."""
    bot = bot or AssistantBot(engine, settings, tg)
    offset: int | None = None
    while True:
        try:
            updates = await tg.get_updates(offset, settings.telegram_poll_timeout_seconds)
        except asyncio.CancelledError:
            raise
        except TelegramError as e:
            log.warning("getUpdates failed: %s", e)
            await asyncio.sleep(5)
            continue
        for upd in updates:
            offset = int(upd["update_id"]) + 1
            try:
                await dispatch(engine, settings, tg, key, bot, upd)
            except asyncio.CancelledError:
                raise
            except Exception as e:
                if "message" in upd or is_feedback(upd.get("callback_query") or {}):
                    # no traceback: a database error would carry the typed text
                    log.error("assistant update failed: %s", type(e).__name__)
                else:
                    log.exception("update handling failed")
        if not updates:
            await asyncio.sleep(0.2)


async def dispatch(
    engine: AsyncEngine,
    settings: Settings,
    tg: TelegramApi,
    key: bytes,
    bot: AssistantBot,
    upd: dict[str, Any],
) -> None:
    """Messages and "f:" buttons belong to the assistant (ADR 0011 T4); every other button is an
    approval (ADR 0006). The assistant never reaches `decide()`."""
    if (msg := upd.get("message")) is not None:
        outcome = await bot.handle_message(msg, datetime.now(UTC))
        if outcome != "ignored":
            log.info("message from %s: %s", (msg.get("from") or {}).get("id"), outcome)
        return
    cb = upd.get("callback_query")
    if cb is None:
        return
    sender = (cb.get("from") or {}).get("id")
    if is_feedback(cb):
        log.info("feedback from %s: %s", sender, await bot.handle_feedback(cb, datetime.now(UTC)))
        return
    decision = await handle_callback(engine, settings, tg, key, cb, datetime.now(UTC))
    log.info("callback from %s: %s", sender, "ignored" if decision is None else decision.message)
    await sync_approval_messages(engine, tg, datetime.now(UTC))


async def amain() -> int:
    stop = asyncio.Event()
    loop = asyncio.get_running_loop()
    for sig in (signal.SIGTERM, signal.SIGINT):
        loop.add_signal_handler(sig, stop.set)

    settings = get_settings()
    key: bytes | None = None
    if settings.telegram_configured:
        try:
            key = derive_key(settings)
        except ApprovalKeyError as e:
            log.error("refusing to start: Telegram is configured but %s", e)
            return EXIT_BAD_CONFIG
    try:
        loaded = load_playbooks(settings.playbooks_dir)
    except PlaybookError as e:
        log.error("refusing to start: %s", e)
        return EXIT_BAD_CONFIG

    engine = get_engine()
    lock_conn = await acquire_singleton_lock(engine, RESPONDER_LOCK_KEY)
    if lock_conn is None:
        log.error("another responder instance holds the advisory lock; exiting")
        await dispose_engine()
        return EXIT_ALREADY_RUNNING

    async with engine.begin() as conn:
        synced = await sync_playbooks(conn, loaded)
        await set_telegram_available(conn, key is not None, datetime.now(UTC))
    log.info("playbooks synced from %s: %s", settings.playbooks_dir, synced)
    log.info(
        "auto-remediation %s; Telegram approvals %s",
        "ENABLED"
        if settings.autoremediation_enabled
        else "DISABLED (kill switch: actions are skipped)",
        "ENABLED" if key else "DISABLED (use `actions approve|reject` on the CLI)",
    )

    code = 0
    async with httpx.AsyncClient(timeout=settings.notify_http_timeout_seconds) as client:
        tg = TelegramApi(settings, client) if settings.telegram_configured else None
        tasks = [
            asyncio.create_task(run_ticker(engine, settings, lock_conn, tg, key), name="ticker"),
            asyncio.create_task(stop.wait(), name="stop"),
        ]
        bot: AssistantBot | None = None
        if tg is not None and key is not None:
            bot = AssistantBot(engine, settings, tg)
            poller = run_poller(engine, settings, tg, key, bot)
            tasks.append(asyncio.create_task(poller, name="poller"))
        try:
            done, _ = await asyncio.wait(tasks, return_when=asyncio.FIRST_COMPLETED)
            for t in done:
                if t.get_name() != "stop" and (exc := t.exception()):
                    if isinstance(exc, LockLost):
                        log.error("lost the advisory-lock connection; exiting")
                        code = EXIT_LOCK_LOST
                    else:
                        raise exc
        finally:
            for t in tasks:
                t.cancel()
            for t in tasks:
                with contextlib.suppress(asyncio.CancelledError, LockLost):
                    await t
            if bot is not None:
                await bot.close()
            with contextlib.suppress(Exception):
                await lock_conn.close()
            await dispose_engine()
    log.info("responder stopped")
    return code


def main() -> None:
    logging.basicConfig(
        level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s: %(message)s"
    )
    # httpx logs every request URL at INFO; for Telegram the URL contains the bot token.
    logging.getLogger("httpx").setLevel(logging.WARNING)
    logging.getLogger("httpcore").setLevel(logging.WARNING)
    sys.exit(asyncio.run(amain()))


if __name__ == "__main__":
    main()
