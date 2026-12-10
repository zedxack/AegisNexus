"""The assistant over Telegram (ADR 0011 T4). The responder's poller hands updates to this class;
it is not a second consumer of the bot and it never touches approvals.

Order of checks for a message: is it for us, typed by this sender -> the configured chat -> flood
limit -> linked and active user -> the same gates, limits, queue and orchestrator as the web
(app.assistant.service). A question runs as its own task, so a slow answer never delays an
approval button. This module logs no message text, link code or key; the audit keeps who and why,
not what was typed (except the question itself, which `service.prepare` audits on every channel).
With ASSISTANT_ENABLED=false only /link, /unlink and "<name> is off" work; strangers get silence.
"""

import asyncio
import base64
import contextlib
import hashlib
import hmac
import logging
import re
from collections import deque
from datetime import datetime
from typing import Any
from uuid import UUID

from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncEngine

from app.assistant import service, telegram_link
from app.assistant import telegram_format as fmt
from app.assistant.proposals import Actor
from app.assistant.service import AssistantError
from app.assistant.telegram_link import LinkedUser
from app.auth.audit import audit_event
from app.core.config import Settings
from app.responder.telegram import TelegramApi, TelegramError

log = logging.getLogger("aegisnexus.assistant.telegram")

KEY_CONTEXT = b"aegisnexus/assistant-feedback/v1"
_FEEDBACK = re.compile(r"^f:([ud]):([0-9a-f]{32}):([A-Za-z0-9_-]{22})$")
MAX_QUESTION = 1000  # as the web API


def command_name(settings: Settings) -> str:
    """ "/sardor" follows ASSISTANT_NAME; Telegram commands allow only a-z, 0-9 and _."""
    return re.sub(r"[^a-z0-9_]", "", settings.assistant_name.lower())[:32] or "ask"


def feedback_key(settings: Settings) -> bytes | None:
    if settings.assistant_telegram_key is None:
        return None
    secret = settings.assistant_telegram_key.get_secret_value().encode()
    return hmac.new(secret, KEY_CONTEXT, hashlib.sha256).digest()


def _mac(key: bytes, verb: str, hex_id: str) -> str:
    digest = hmac.new(key, f"{verb}:{hex_id}".encode(), hashlib.sha256).digest()[:16]
    return base64.urlsafe_b64encode(digest).decode().rstrip("=")


def feedback_data(key: bytes, verb: str, message_id: UUID) -> str:
    assert verb in ("u", "d")
    return f"f:{verb}:{message_id.hex}:{_mac(key, verb, message_id.hex)}"  # 59 bytes <= 64


def parse_feedback(key: bytes, data: str) -> tuple[str, UUID] | None:
    """("up"|"down", answer id), or None when malformed or the MAC does not verify."""
    m = _FEEDBACK.match(data)
    if m is None or not hmac.compare_digest(m[3], _mac(key, m[1], m[2])):
        return None
    return ("up" if m[1] == "u" else "down"), UUID(m[2])


def is_feedback(callback: dict[str, Any]) -> bool:
    return str(callback.get("data", "")).startswith("f:")


def refusal_text(settings: Settings, e: AssistantError) -> str:
    name = settings.assistant_name
    return {
        "disabled": f"{name} o'chiq.",
        "experiment": f"{name} band: eksperiment ketmoqda.",
        "not_ready": f"{name} hali sozlanmagan.",
        "in_progress": "Oldingi savolingizga javob hali tayyor emas.",
        "rate_limit": f"Limit: {settings.assistant_rate_limit_window_seconds // 60} daqiqada "
        f"{settings.assistant_rate_limit_count} ta savol. Keyinroq so'rang.",
    }.get(e.code, f"{name} hozir javob bera olmaydi.")


class AssistantBot:
    def __init__(self, engine: AsyncEngine, settings: Settings, tg: TelegramApi) -> None:
        self.engine = engine
        self.settings = settings
        self.tg = tg
        self.key = feedback_key(settings)
        self.tasks: set[asyncio.Task[None]] = set()
        self.asking: set[int] = set()  # senders with a question in flight
        self.warned: set[int] = set()  # ... already told so once
        self.recent: dict[int, deque[float]] = {}

    # ------------------------------------------------------------------------- messages

    async def handle_message(self, msg: dict[str, Any], now: datetime) -> str:
        """Returns what happened (for the log and the tests); never the message text."""
        chat = msg.get("chat") or {}
        sender = msg.get("from") or {}
        body = msg.get("text")
        if not isinstance(body, str) or not isinstance(sender.get("id"), int):
            return "ignored"
        private = chat.get("type") == "private"
        command, argument, elsewhere = None, body.strip(), False
        if argument.startswith("/"):
            head, *rest = argument.split(maxsplit=1)
            command, _, addressee = head[1:].partition("@")
            command = command.lower()
            argument = rest[0].strip() if rest else ""
            if addressee and not await self._is_us(addressee):
                elsewhere = True
        ask = command_name(self.settings)
        if command not in (ask, "link", "unlink", "start", "help") and not (
            command is None and private
        ):
            return "ignored"  # other commands and group chatter are none of our business
        chat_id = str(chat.get("id", ""))
        user_id = int(sender["id"])
        sent = msg.get("date")
        stale = (
            isinstance(sent, int)
            and now.timestamp() - sent > self.settings.telegram_question_max_age_seconds
        )
        # forwarded, inline-bot and "on behalf of a chat" messages were not typed by `from`
        relayed = any(
            k in msg for k in ("forward_origin", "forward_date", "via_bot", "sender_chat")
        )
        foreign = chat_id != self.settings.telegram_chat_id
        flooding = self._flooding(user_id, now)
        if sender.get("is_bot") or relayed or elsewhere or foreign or stale or flooding:
            if command == "link" and argument:
                async with self.engine.begin() as conn:
                    await telegram_link.burn_code(conn, argument)
        if sender.get("is_bot") or relayed or elsewhere:
            return "ignored"
        if flooding:
            return "dropped"
        enabled = self.settings.assistant_enabled
        if foreign:
            if not enabled:
                return "ignored"
            return await self._reject(msg, now, "foreign_chat", "Ruxsat yo'q.", private)
        if stale:
            return "stale"
        if not enabled and command not in ("link", "unlink"):
            if command != ask:
                return "ignored"
            await self._say(msg, f"{self.settings.assistant_name} o'chiq.")
            return "disabled"
        if command in ("start", "help"):
            await self._say(msg, self._help())
            return "help"
        if command == "link":
            return await self._link(msg, now, user_id, sender.get("username"), argument)
        async with self.engine.begin() as conn:
            if command == "unlink":
                gone = await telegram_link.unlink(
                    conn, now, sender=user_id, actor_type="telegram", actor_id=str(user_id)
                )
                user = None
            else:
                user = await telegram_link.linked_user(conn, user_id)
        if command == "unlink":
            await self._say(msg, "Bog'lanish bekor qilindi." if gone else "Akkaunt bog'lanmagan.")
            return "unlinked" if gone else "not_linked"
        if user is None:
            hint = (
                f"Bu Telegram akkaunt bog'lanmagan. Veb panelda {self.settings.assistant_name} "
                "sahifasidan kod oling va /link KOD yuboring."
            )
            return await self._reject(msg, now, "unlinked", hint, True)
        if not argument:
            await self._say(msg, self._help())
            return "help"
        if len(argument) > MAX_QUESTION:
            await self._say(msg, f"Savol juda uzun ({MAX_QUESTION} belgigacha).")
            return "too_long"
        if user_id in self.asking:
            if user_id not in self.warned:  # say it once, then stay quiet
                self.warned.add(user_id)
                await self._say(msg, "Oldingi savolingizga javob hali tayyor emas.")
            return "in_progress"
        if len(self.tasks) >= self.settings.telegram_max_running_questions:
            await self._say(msg, f"{self.settings.assistant_name} band: keyinroq so'rang.")
            return "busy"
        self.asking.add(user_id)
        task = asyncio.create_task(self._answer(msg, user, user_id, argument, now))
        self.tasks.add(task)
        task.add_done_callback(lambda t: self._finished(t, user_id))
        return "asked"

    def _finished(self, task: asyncio.Task[None], sender: int) -> None:
        self.tasks.discard(task)
        self.asking.discard(sender)
        self.warned.discard(sender)

    def _flooding(self, sender: int, now: datetime) -> bool:
        if len(self.recent) > 1000:  # strangers must not grow this without end
            self.recent.clear()
        seen = self.recent.setdefault(sender, deque())
        while seen and now.timestamp() - seen[0] > 60:
            seen.popleft()
        if len(seen) >= self.settings.telegram_messages_per_minute:
            return True
        seen.append(now.timestamp())
        return False

    async def _is_us(self, addressee: str) -> bool:
        """`/cmd@name` is ours only when name is this bot; unknown => not ours (fail closed)."""
        try:
            own = await self.tg.bot_username()
        except TelegramError as e:
            log.warning("getMe failed: %s", e)
            return False
        return own is not None and own.lower() == addressee.lower()

    def _help(self) -> str:
        ask = command_name(self.settings)
        return (
            f"{self.settings.assistant_name} — eksperimental yordamchi.\n"
            f"/{ask} savol — savol berish\n/link KOD — akkauntni bog'lash "
            "(kod veb paneldan)\n/unlink — bog'lanishni bekor qilish"
        )

    async def _link(
        self,
        msg: dict[str, Any],
        now: datetime,
        user_id: int,
        username: str | None,
        code: str,
    ) -> str:
        if not code:
            await self._say(msg, "Kod yozing: /link KOD (kod veb paneldan olinadi).")
            return "help"
        async with self.engine.begin() as conn:
            result = await telegram_link.consume_code(
                conn, self.settings, now, code, user_id, username
            )
        if result == "throttled":
            await self._say(msg, "Juda ko'p noto'g'ri urinish. Keyinroq qayta urining.")
            return "throttled"
        if not isinstance(result, LinkedUser):
            await self._say(msg, "Kod noto'g'ri yoki muddati o'tgan. Veb paneldan yangisini oling.")
            return "bad_code"
        await self._say(msg, f"Bog'landi: {result.username} ({result.role}).")
        return "linked"

    async def _reject(
        self, msg: dict[str, Any], now: datetime, reason: str, reply: str, answer: bool
    ) -> str:
        """Audit + a short refusal; a sender who keeps trying is dropped silently."""
        user_id = int(msg["from"]["id"])
        chat = msg.get("chat") or {}
        async with self.engine.begin() as conn:
            action = "assistant.telegram_rejected"
            if await telegram_link.too_many(conn, self.settings, now, action, user_id):
                return "dropped"
            if await telegram_link.too_many(
                conn, self.settings, now, action, None, self.settings.telegram_rejections_per_window
            ):
                return "dropped"
            await audit_event(
                conn, now, actor_type="telegram", actor_id=str(user_id),
                action="assistant.telegram_rejected",
                details={"reason": reason, "chat_id": str(chat.get("id")),
                         "chat_type": chat.get("type")},
            )  # fmt: skip
        if answer:
            await self._say(msg, reply)
        return reason

    async def _say(self, msg: dict[str, Any], text_: str) -> int | None:
        try:
            return await self.tg.send_message(
                text_, chat_id=str(msg["chat"]["id"]), reply_to=msg.get("message_id")
            )
        except TelegramError as e:  # already redacted
            log.warning("message not sent: %s", e)
            return None

    # ------------------------------------------------------------------------ questions

    async def _answer(
        self,
        msg: dict[str, Any],
        user: LinkedUser,
        sender: int,
        question: str,
        now: datetime,
    ) -> None:
        name = self.settings.assistant_name
        chat_id = str(msg["chat"]["id"])
        placeholder = await self._say(msg, f"{name} o'ylayapti… (~1 daqiqa)")
        if placeholder is None:
            return  # nothing was prepared, nothing to release
        try:
            # the SAME actor key as the web: one rate limit and one running question per user
            actor = Actor("user", user.username, user.role, user.user_id)
            try:
                prepared = await service.prepare(
                    self.engine, self.settings, now, actor, question, None, "telegram"
                )
            except AssistantError as e:
                await self._finish(msg, placeholder, refusal_text(self.settings, e))
                return
            done: dict[str, Any] | None = None
            async with contextlib.aclosing(service.run(prepared, now)) as stream:
                async for event in stream:
                    if event.kind == "done":
                        done = event.data
            assert done is not None
            async with self.engine.connect() as conn:
                still = await telegram_link.linked_user(conn, sender)
                incidents = (
                    await conn.execute(
                        text(
                            "SELECT a.incident_id FROM assistant_proposals p LEFT JOIN alerts a "
                            "ON a.id = p.alert_id WHERE p.message_id = CAST(:m AS uuid) "
                            "AND p.status = 'pending'"
                        ),
                        {"m": done["message_id"]},
                    )
                ).scalars().all()  # fmt: skip
            if still is None or still.user_id != user.user_id:
                await self._finish(
                    msg, placeholder, "Bog'lanish bekor qilingan: javob yuborilmadi."
                )
                return
            reply = fmt.answer_message(
                name, done, self.settings.dashboard_url,
                [str(i) if i else None for i in incidents],
            )  # fmt: skip
            buttons = None
            if self.key is not None and done["message_id"]:
                mid = UUID(done["message_id"])
                buttons = [
                    ("Foydali", feedback_data(self.key, "u", mid)),
                    ("Noto'g'ri", feedback_data(self.key, "d", mid)),
                ]
            await self._finish(msg, placeholder, reply, buttons)
            log.info("answered chat %s: status=%s", chat_id, done["status"])
        except asyncio.CancelledError:
            await self._finish(msg, placeholder, "Javob yakunlanmadi (xizmat to'xtatildi).")
            raise
        except Exception as e:  # no traceback: a database error would carry the question
            log.error("assistant question over Telegram failed: %s", type(e).__name__)
            await self._finish(msg, placeholder, "Javob bera olmadim: ichki xato.")

    async def _finish(
        self,
        msg: dict[str, Any],
        placeholder: int,
        text_: str,
        buttons: list[tuple[str, str]] | None = None,
    ) -> None:
        """Edit the "thinking" message; if that fails, send the text as a new message."""
        chat_id = str(msg["chat"]["id"])
        try:
            await self.tg.edit_message(chat_id, placeholder, text_, buttons)
        except TelegramError as e:
            log.warning("answer not edited in place: %s", e)
            with contextlib.suppress(TelegramError):
                await self.tg.send_message(text_, buttons, chat_id=chat_id)

    async def close(self) -> None:
        """On shutdown: cancel running questions. `service.run` stores the unfinished answer."""
        for task in self.tasks:
            task.cancel()
        await asyncio.gather(*self.tasks, return_exceptions=True)

    # ------------------------------------------------------------------------- feedback

    async def handle_feedback(self, cb: dict[str, Any], now: datetime) -> str:
        message = cb.get("message") or {}
        chat_id = str((message.get("chat") or {}).get("id", ""))
        sender = (cb.get("from") or {}).get("id")
        parsed = parse_feedback(self.key, str(cb.get("data", ""))) if self.key else None
        outcome, reply = "saved", "Bahoingiz saqlandi."
        correct_at = ""  # ADR 0011 T5: a correction is written on the web, never over Telegram
        if chat_id != self.settings.telegram_chat_id or not isinstance(sender, int):
            outcome, reply = "foreign_chat", "Ruxsat yo'q."
        elif parsed is None:
            outcome, reply = "bad_signature", "Ruxsat yo'q."
        else:
            try:
                await service.gate(self.engine, self.settings)
            except AssistantError as e:
                outcome, reply = e.code, refusal_text(self.settings, e)
        async with self.engine.begin() as conn:
            if outcome == "saved":
                assert parsed is not None and isinstance(sender, int)
                user = await telegram_link.linked_user(conn, sender)
                saved = user and await service.save_feedback(
                    conn, now, Actor("user", user.username, user.role, user.user_id),
                    parsed[1], parsed[0], None, "telegram",
                )  # fmt: skip
                if not saved:
                    outcome, reply = "not_yours", "Ruxsat yo'q."
                elif parsed[0] == "down":
                    sid = await conn.scalar(
                        text("SELECT session_id FROM assistant_messages WHERE id = :m"),
                        {"m": parsed[1]},
                    )
                    base = self.settings.dashboard_url.rstrip("/")
                    reply = "Bahoingiz saqlandi. Tuzatishni veb'da yozing."
                    correct_at = f"{base}/assistant?s={sid}" if base else ""
            refused = outcome in ("foreign_chat", "bad_signature", "not_yours")
            if refused and isinstance(sender, int):
                if not await telegram_link.too_many(
                    conn, self.settings, now, "assistant.telegram_rejected", sender
                ):
                    await audit_event(
                        conn, now, actor_type="telegram", actor_id=str(sender),
                        action="assistant.telegram_rejected",
                        details={"reason": f"feedback_{outcome}", "chat_id": chat_id},
                    )  # fmt: skip
        with contextlib.suppress(TelegramError):
            await self.tg.answer_callback(str(cb.get("id", "")), reply, alert=outcome != "saved")
        if correct_at:
            with contextlib.suppress(TelegramError):
                await self.tg.send_message(
                    f"Tuzatishni veb'da yozing (Telegram orqali qabul qilinmaydi): {correct_at}",
                    chat_id=chat_id,
                )
        return outcome
