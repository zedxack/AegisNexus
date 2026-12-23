"""Assistant over Telegram (ADR 0011 T4), at handler level on the real PostgreSQL. The Bot API is
the local stub server of the responder tests; the model URL is a closed port, so a question runs
the real path and ends with the real `llm_unavailable` outcome (no fake model).

audit_logs is append-only and the throttles read it: every test uses its own Telegram ids."""

import asyncio
import contextlib
import json
import random
from collections.abc import AsyncIterator
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from typing import Any
from uuid import UUID, uuid4

import httpx
import pytest
import pytest_asyncio
from pydantic import SecretStr
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncEngine

from app.assistant import telegram_bot, telegram_link
from app.assistant import telegram_format as fmt
from app.assistant.service import GLOBAL_KEY, LOCK_CLASS
from app.assistant.telegram_bot import AssistantBot, command_name, feedback_data, parse_feedback
from app.core.config import Settings, get_settings
from app.responder.__main__ import dispatch
from app.responder.approvals import (
    _authorize,
    derive_key,
    make_callback_data,
    parse_callback_data,
)
from app.responder.telegram import TelegramApi
from app.services.runtime import set_telegram_available
from tests.api_helpers import audit_rows, logged_in, make_user
from tests.assistant_helpers import playbooks, seed
from tests.responder_helpers import BOT_NAME, TOKEN, StubTelegram, settings_for

GROUP = "-1009000"
KEY = SecretStr("assistant-feedback-test-key")


def tg_id() -> int:
    return random.randint(10**8, 10**10)


@dataclass
class World:
    engine: AsyncEngine
    stub: StubTelegram
    settings: Settings
    bot: AssistantBot
    tg: TelegramApi

    def sent(self) -> list[dict[str, Any]]:
        return [p for m, p in self.stub.calls if m == "sendMessage"]

    def edits(self) -> list[dict[str, Any]]:
        return [p for m, p in self.stub.calls if m == "editMessageText"]

    async def say(
        self,
        sender: int,
        body: str,
        *,
        chat: str = GROUP,
        kind: str = "supergroup",
        at: datetime | None = None,
        bot_sender: bool = False,
        extra: dict[str, Any] | None = None,
    ) -> str:
        at = at or datetime.now(UTC)
        msg = {
            "message_id": random.randint(1, 10**6),
            "date": int(at.timestamp()),
            "chat": {"id": int(chat), "type": kind},
            "from": {"id": sender, "username": f"tg{sender}", "is_bot": bot_sender},
            "text": body,
        } | (extra or {})
        return await self.bot.handle_message(msg, datetime.now(UTC))

    async def drain(self) -> None:
        await asyncio.wait_for(asyncio.gather(*self.bot.tasks), timeout=60)

    async def code(self, user_id: UUID, username: str, at: datetime | None = None) -> str:
        async with self.engine.begin() as conn:
            code, _ = await telegram_link.create_code(
                conn, self.settings, at or datetime.now(UTC), user_id, username, None
            )
        return code

    async def linked(self, role: str = "operator") -> tuple[int, UUID, str]:
        user_id, username = await make_user(self.engine, role)
        sender = tg_id()
        assert await self.say(sender, f"/link {await self.code(user_id, username)}") == "linked"
        return sender, user_id, username

    async def one(self, sql: str, **params: Any) -> Any:
        async with self.engine.connect() as conn:
            return await conn.scalar(text(sql), params)


@contextlib.asynccontextmanager
async def world(engine: AsyncEngine, **update: Any) -> AsyncIterator[World]:
    base: dict[str, Any] = {
        "telegram_chat_id": GROUP,
        "assistant_enabled": True,
        "assistant_name": "Jarvis",  # not whatever the local .env says
        "assistant_llm_url": "http://127.0.0.1:9",
        "assistant_embed_url": "http://127.0.0.1:9",
        "assistant_telegram_key": KEY,
        "assistant_queue_wait_seconds": 1,
        "dashboard_url": "http://dash.example",
    }
    with StubTelegram() as stub:
        settings = settings_for(stub, **(base | update))
        async with httpx.AsyncClient() as client:
            tg = TelegramApi(settings, client)
            bot = AssistantBot(engine, settings, tg)
            try:
                yield World(engine, stub, settings, bot, tg)
            finally:
                await bot.close()


async def channel_up(engine: AsyncEngine, available: bool = True) -> None:
    """What the responder writes at start (it alone knows whether the bot token is set)."""
    async with engine.begin() as conn:
        await set_telegram_available(conn, available, datetime.now(UTC))


@pytest_asyncio.fixture
async def seeded(engine: AsyncEngine) -> None:
    await seed(engine)
    await playbooks(engine)


# --------------------------------------------------------------------------------- linking


async def test_link_code_is_hashed_single_use_and_shown_once(
    api: httpx.AsyncClient, engine: AsyncEngine
) -> None:
    await channel_up(engine)
    username, h = await logged_in(engine, api, "viewer")
    assert (await api.get("/api/v1/telegram-link")).json()["linked"] is False
    made = (await api.post("/api/v1/telegram-link/code", headers=h)).json()
    code = made["code"]
    assert len(code) == 10 and set(code) <= set(telegram_link.ALPHABET)
    left = datetime.fromisoformat(made["expires_at"]) - datetime.now(UTC)
    assert timedelta(minutes=9) < left <= timedelta(minutes=10)

    async with world(engine) as w:
        stored = await w.one("SELECT code_hash FROM telegram_link_codes")
        assert code not in stored and len(stored) == 64
        sender = tg_id()
        # typed by hand: lower case with a dash still works
        assert await w.say(sender, f"/link {code[:5].lower()}-{code[5:].lower()}") == "linked"
        assert username in w.sent()[-1]["text"] and "viewer" in w.sent()[-1]["text"]
        assert await w.say(tg_id(), f"/link {code}") == "bad_code"  # single use

    got = (await api.get("/api/v1/telegram-link")).json()
    assert got["linked"] is True and got["telegram_username"] == f"tg{sender}"
    assert got["command"] == command_name(get_settings())
    for action in ("assistant.telegram_code", "assistant.telegram_linked"):
        rows = await audit_rows(engine, action)
        assert rows and code not in json.dumps(rows[-1].details or {})
    # the approval column is untouched
    assert await w.one("SELECT telegram_chat_id FROM users WHERE username = :u", u=username) is None


async def test_expired_replaced_and_inactive_codes_are_refused(engine: AsyncEngine) -> None:
    async with world(engine) as w:
        user_id, username = await make_user(engine, "operator")
        old = await w.code(user_id, username, at=datetime.now(UTC) - timedelta(minutes=11))
        assert await w.say(tg_id(), f"/link {old}") == "bad_code"
        first = await w.code(user_id, username)
        second = await w.code(user_id, username)
        assert await w.say(tg_id(), f"/link {first}") == "bad_code"  # replaced
        async with engine.begin() as conn:
            await conn.execute(
                text("UPDATE users SET is_active = false WHERE id = :u"), {"u": user_id}
            )
        assert await w.say(tg_id(), f"/link {second}") == "bad_code"
        assert await w.one("SELECT count(*) FROM telegram_links") == 0


async def test_guessing_codes_is_throttled(engine: AsyncEngine) -> None:
    async with world(engine) as w:
        user_id, username = await make_user(engine, "operator")
        good = await w.code(user_id, username)
        sender = tg_id()
        for _ in range(w.settings.telegram_link_max_failures):
            assert await w.say(sender, "/link AAAAAAAAAA") == "bad_code"
        assert await w.say(sender, f"/link {good}") == "throttled"
        assert await w.say(tg_id(), f"/link {good}") == "bad_code"  # posted once => burned
        fresh = await w.code(user_id, username)
        assert await w.say(tg_id(), f"/link {fresh}") == "linked"  # others are not throttled


async def test_unlink_from_the_bot_and_from_the_web(
    api: httpx.AsyncClient, engine: AsyncEngine, seeded: None
) -> None:
    await channel_up(engine)
    username, h = await logged_in(engine, api, "operator")
    async with world(engine) as w:
        sender = tg_id()
        for revoke in ("bot", "web"):
            code = (await api.post("/api/v1/telegram-link/code", headers=h)).json()["code"]
            assert await w.say(sender, f"/link {code}") == "linked"
            if revoke == "bot":
                assert await w.say(sender, "/unlink") == "unlinked"
                assert await w.say(sender, "/unlink") == "not_linked"
            else:
                assert (await api.delete("/api/v1/telegram-link")).status_code == 403  # CSRF
                r = await api.delete("/api/v1/telegram-link", headers=h)
                assert r.json() == {"linked": False, "revoked": True}
            assert await w.say(sender, "/jarvis holat?") == "unlinked"
        assert not w.bot.tasks
    assert len(await audit_rows(engine, "assistant.telegram_unlinked", actor_id=str(sender))) == 1
    assert await audit_rows(engine, "assistant.telegram_unlinked", actor_id=username)


async def test_one_telegram_account_belongs_to_one_user(engine: AsyncEngine) -> None:
    async with world(engine) as w:
        sender, _, _ = await w.linked("admin")
        other, name = await make_user(engine, "viewer")
        assert await w.say(sender, f"/link {await w.code(other, name)}") == "linked"
        async with engine.connect() as conn:
            user = await telegram_link.linked_user(conn, sender)
        assert user is not None and (user.username, user.role) == (name, "viewer")
        assert await w.one("SELECT count(*) FROM telegram_links") == 1


async def test_a_link_gives_no_approval_rights(engine: AsyncEngine) -> None:
    async with world(engine) as w:
        sender, _, _ = await w.linked("admin")
        cb = {"message": {"chat": {"id": int(GROUP)}}, "from": {"id": sender}}
        async with engine.connect() as conn:
            assert await _authorize(conn, w.settings, cb) == (False, "unauthorized_user", None)


# -------------------------------------------------------------------------------- refusals


async def test_foreign_chat_and_unlinked_users_are_refused_and_audited(
    engine: AsyncEngine, seeded: None
) -> None:
    async with world(engine) as w:
        linked, _, _ = await w.linked()
        w.stub.calls.clear()
        stranger = tg_id()
        # the linked account in another chat, a private message from a stranger, and a stranger
        # inside the configured group
        assert await w.say(linked, "/jarvis sir", chat="-1001234") == "foreign_chat"
        assert (
            await w.say(stranger, "salom sir", chat=str(stranger), kind="private") == "foreign_chat"
        )
        assert await w.say(stranger, "/jarvis sir") == "unlinked"
        assert not w.bot.tasks and await w.one("SELECT count(*) FROM assistant_messages") == 0
        # a foreign GROUP is not answered; a stranger in a private chat and ours are
        assert [p["chat_id"] for p in w.sent()] == [str(stranger), GROUP]

        rows = await audit_rows(engine, "assistant.telegram_rejected", actor_id=str(stranger))
        assert [r.details["reason"] for r in rows] == ["foreign_chat", "unlinked"]
        assert all("sir" not in json.dumps(r.details) for r in rows)  # no message text

        # a flood is answered and audited only a few times
        outcomes = [await w.say(stranger, "/jarvis x") for _ in range(8)]
        assert outcomes[-1] == "dropped"
        rows = await audit_rows(engine, "assistant.telegram_rejected", actor_id=str(stranger))
        assert len(rows) == w.settings.telegram_link_max_failures


async def test_chatter_bots_and_stale_messages_are_not_acted_on(engine: AsyncEngine) -> None:
    async with world(engine) as w:
        sender, _, _ = await w.linked()
        w.stub.calls.clear()
        assert await w.say(sender, "web-01 sekin ishlayapti") == "ignored"  # group chatter
        assert await w.say(sender, "/weather") == "ignored"
        assert await w.say(sender, "/jarvis holat?", bot_sender=True) == "ignored"
        old = datetime.now(UTC) - timedelta(hours=1)
        assert await w.say(sender, "/jarvis holat?", at=old) == "stale"
        assert not w.bot.tasks and w.stub.calls == []


async def test_command_name_follows_the_configured_name(engine: AsyncEngine) -> None:
    async with world(engine, assistant_name="Posbon 2") as w:
        sender, _, _ = await w.linked()
        assert await w.say(sender, "/jarvis holat?") == "ignored"
        assert await w.say(sender, f"/posbon2@{BOT_NAME}") == "help"
        assert "/posbon2 savol" in w.sent()[-1]["text"] and "Posbon 2" in w.sent()[-1]["text"]


# ------------------------------------------------------------------------------- questions


async def test_question_is_answered_in_place_like_on_the_web(
    api: httpx.AsyncClient, engine: AsyncEngine, seeded: None, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("ASSISTANT_ENABLED", "true")  # for the web API reading the session back
    get_settings.cache_clear()
    await channel_up(engine)
    username, h = await logged_in(engine, api, "viewer")
    async with world(engine) as w:
        sender = tg_id()
        code = (await api.post("/api/v1/telegram-link/code", headers=h)).json()["code"]
        await w.say(sender, f"/link {code}")
        w.stub.calls.clear()
        assert await w.say(sender, "/jarvis web-01 holati?") == "asked"
        await w.drain()

    thinking = w.sent()[0]
    assert thinking["text"] == "Jarvis o'ylayapti… (~1 daqiqa)" and "parse_mode" not in thinking
    (edit,) = w.edits()
    assert edit["message_id"] == 102  # the "thinking" message (101 answered /link)
    assert "Model xizmati javob bermadi" in edit["text"] and "parse_mode" not in edit
    session = await w.one("SELECT id FROM assistant_sessions WHERE channel = 'telegram'")
    assert f"http://dash.example/assistant?s={session}" in edit["text"]
    buttons = edit["reply_markup"]["inline_keyboard"][0]
    assert [b["text"] for b in buttons] == ["Foydali", "Noto'g'ri"]
    assert all(len(b["callback_data"].encode()) <= 64 for b in buttons)

    # visible in the web, audited with its channel, as the same user
    got = await api.get(f"/api/v1/assistant/sessions/{session}")
    monkeypatch.undo()
    get_settings.cache_clear()
    assert got.status_code == 200 and got.json()["channel"] == "telegram"
    assert got.json()["messages"][0]["content"] == "web-01 holati?"
    assert await w.one("SELECT actor FROM assistant_sessions WHERE id = :s", s=session) == (
        f"user:{username}"
    )
    for action in ("assistant.ask", "assistant.answer"):
        (row,) = await audit_rows(engine, action, actor_id=username)
        assert row.details["channel"] == "telegram"


async def test_switched_off_and_experiment_are_said_in_words(
    engine: AsyncEngine, seeded: None
) -> None:
    async with world(engine, assistant_enabled=False) as w:
        sender, _, _ = await w.linked()  # linking (and unlinking) works while switched off
        w.stub.calls.clear()
        stranger = tg_id()
        assert await w.say(stranger, "salom", chat=str(stranger), kind="private") == "ignored"
        assert await w.say(sender, "/help") == "ignored"
        assert w.stub.calls == []  # strangers and chatter get silence
        assert await w.say(sender, "/jarvis holat?") == "disabled"
        assert w.sent()[-1]["text"] == "Jarvis o'chiq." and not w.bot.tasks
    assert not await audit_rows(engine, "assistant.telegram_rejected", actor_id=str(stranger))
    async with engine.begin() as conn:
        await conn.execute(
            text("INSERT INTO experiment_runs (name, mode, plan_sha256) VALUES ('t', 'full', 'x')")
        )
    async with world(engine) as w:
        await w.say(sender, "/jarvis holat?")
        await w.drain()
        assert w.edits()[-1]["text"] == "Jarvis band: eksperiment ketmoqda."
    assert await w.one("SELECT count(*) FROM assistant_messages") == 0


async def test_rate_limit_is_shared_with_the_web_user(engine: AsyncEngine, seeded: None) -> None:
    async with world(engine, assistant_rate_limit_count=1) as w:
        sender, user_id, username = await w.linked()
        async with engine.begin() as conn:  # one question already asked in the web
            sid = await conn.scalar(
                text(
                    "INSERT INTO assistant_sessions (user_id, actor, role, channel) VALUES "
                    "(:u, :a, 'operator', 'api') RETURNING id"
                ),
                {"u": user_id, "a": f"user:{username}"},
            )
            await conn.execute(
                text(
                    "INSERT INTO assistant_messages (session_id, role, content) "
                    "VALUES (:s, 'user', 'q')"
                ),
                {"s": sid},
            )
        await w.say(sender, "/jarvis holat?")
        await w.drain()
        assert w.edits()[-1]["text"].startswith("Limit: 10 daqiqada 1 ta savol")


async def test_a_waiting_question_blocks_nothing_and_only_one_per_user(
    engine: AsyncEngine, seeded: None
) -> None:
    async with world(engine, assistant_queue_wait_seconds=30) as w, engine.connect() as holder:
        sender, _, _ = await w.linked()
        lock = {"c": LOCK_CLASS, "k": GLOBAL_KEY}
        await holder.execute(text("SELECT pg_advisory_lock(:c, :k)"), lock)  # the model is busy
        try:
            # the handler returns at once: the poller stays free for approval buttons
            assert await asyncio.wait_for(w.say(sender, "/jarvis birinchi?"), 5) == "asked"
            for _ in range(100):
                if await w.one("SELECT count(*) FROM assistant_messages") == 1:
                    break
                await asyncio.sleep(0.05)
            before = len(w.sent())
            assert await w.say(sender, "/jarvis ikkinchi?") == "in_progress"
            assert await w.say(sender, "/jarvis uchinchi?") == "in_progress"
            assert len(w.bot.tasks) == 1 and len(w.sent()) == before + 1  # told once only
            assert w.sent()[-1]["text"] == "Oldingi savolingizga javob hali tayyor emas."
        finally:
            await w.bot.close()  # shutdown while waiting
            await holder.execute(text("SELECT pg_advisory_unlock(:c, :k)"), lock)
        assert w.edits()[-1]["text"] == "Javob yakunlanmadi (xizmat to'xtatildi)."
        assert (
            await w.one("SELECT status FROM assistant_messages WHERE role = 'assistant'") == "error"
        )


async def test_answer_is_not_delivered_after_the_link_is_revoked(
    engine: AsyncEngine, seeded: None
) -> None:
    async with world(engine, assistant_queue_wait_seconds=1) as w, engine.connect() as holder:
        sender, user_id, username = await w.linked()
        lock = {"c": LOCK_CLASS, "k": GLOBAL_KEY}
        await holder.execute(text("SELECT pg_advisory_lock(:c, :k)"), lock)
        try:
            await w.say(sender, "/jarvis holat?")
            async with engine.begin() as conn:
                await telegram_link.unlink(
                    conn, datetime.now(UTC), user_id=user_id, actor_type="user", actor_id=username
                )
            await w.drain()
        finally:
            await holder.execute(text("SELECT pg_advisory_unlock(:c, :k)"), lock)
        assert w.edits()[-1]["text"] == "Bog'lanish bekor qilingan: javob yuborilmadi."


# ------------------------------------------------------------------- feedback and routing


def test_feedback_signature() -> None:
    settings = settings_for(assistant_telegram_key=KEY)
    key = telegram_bot.feedback_key(settings)
    assert (
        key is not None
        and telegram_bot.feedback_key(settings_for(assistant_telegram_key=None)) is None
    )
    mid = uuid4()
    data = feedback_data(key, "u", mid)
    assert parse_feedback(key, data) == ("up", mid) and len(data.encode()) <= 64
    assert parse_feedback(key, data.replace("f:u:", "f:d:")) is None  # verb is signed
    assert parse_feedback(key, data[:-1] + ("A" if data[-1] != "A" else "B")) is None
    assert parse_feedback(b"another key" * 3, data) is None
    # not the approval key, and neither kind of button is accepted as the other
    approval = derive_key(settings)
    assert approval != key
    assert parse_callback_data(approval, data) is None
    assert parse_feedback(key, make_callback_data(approval, "a", mid)) is None


async def test_feedback_only_from_the_owner(engine: AsyncEngine, seeded: None) -> None:
    async with world(engine) as w:
        owner, _, _ = await w.linked()
        other, _, _ = await w.linked()
        await w.say(owner, "/jarvis holat?")
        await w.drain()
        data = w.edits()[-1]["reply_markup"]["inline_keyboard"][0][1]["callback_data"]

        async def press(sender: int, payload: str = data, chat: str = GROUP) -> str:
            cb = {"id": "c", "data": payload, "from": {"id": sender},
                  "message": {"chat": {"id": int(chat)}}}  # fmt: skip
            return await w.bot.handle_feedback(cb, datetime.now(UTC))

        assert await press(other) == "not_yours"
        assert await press(tg_id()) == "not_yours"
        assert await press(owner, chat="-1001234") == "foreign_chat"
        assert await press(owner, data[:-2] + "zz") == "bad_signature"
        assert await w.one("SELECT count(*) FROM assistant_feedback") == 0
        assert await press(owner) == "saved"
        assert await w.one("SELECT rating FROM assistant_feedback") == "down"
        answers = [p for m, p in w.stub.calls if m == "answerCallbackQuery"]
        assert answers[-1]["text"] == "Bahoingiz saqlandi. Tuzatishni veb'da yozing."
        assert answers[0]["show_alert"] is True
        # ADR 0011 T5: a correction is written on the web: the chat gets the link, no text is taken
        link = w.sent()[-1]["text"]
        assert "Tuzatishni veb'da yozing" in link and "/assistant?s=" in link
        assert await w.one("SELECT correction FROM assistant_feedback") is None
        assert await w.one("SELECT count(*) FROM assistant_knowledge") == 0


async def test_poller_routes_messages_feedback_and_approvals(engine: AsyncEngine) -> None:
    async with world(engine) as w:
        key = derive_key(w.settings)
        sender = tg_id()
        chat = {"id": int(GROUP), "type": "supergroup"}
        sent_at = int(datetime.now(UTC).timestamp())
        message = {"message_id": 1, "date": sent_at, "text": "/help", "chat": chat,
                   "from": {"id": sender}}  # fmt: skip

        async def route(update: dict[str, Any]) -> None:
            await dispatch(engine, w.settings, w.tg, key, w.bot, update)

        await route({"message": message})
        assert "/jarvis savol" in w.sent()[-1]["text"]
        cb = {"id": "1", "from": {"id": sender}, "message": {"chat": {"id": int(GROUP)}}}
        await route({"callback_query": cb | {"data": "f:u:" + "0" * 32 + ":" + "x" * 22}})
        await route({"callback_query": cb | {"data": make_callback_data(key, "a", uuid4())}})
        assert (await audit_rows(engine, "approval.ignored", actor_id=str(sender)))[-1]
        (rejected,) = await audit_rows(engine, "assistant.telegram_rejected", actor_id=str(sender))
        assert rejected.details["reason"] == "feedback_bad_signature"


# ------------------------------------------------------------------------------ formatting


def done(**update: Any) -> dict[str, Any]:
    base: dict[str, Any] = {
        "session_id": "s-1",
        "status": "ok",
        "answer": "web-01 da mem_high (93.5%) yonmoqda.",
        "citations": ["d1", "d9"],
        "flags": [],
        "hypotheses": None,
        "missing_data": None,
        "blocks": {"d1": "..."},
        "steps": [{"tool": "list_alerts", "block": "d1"}],
    }
    return base | update


def test_message_has_sources_check_line_and_link() -> None:
    text_ = fmt.answer_message("Jarvis", done(), "http://dash.example/", [])
    assert text_.startswith("Jarvis · eksperimental\n\nweb-01 da mem_high (93.5%) yonmoqda.")
    assert "Manbalar: d1 · list_alerts" in text_ and "d9" not in text_
    assert f"✓ {fmt.VERIFIED}" in text_
    assert text_.endswith("To'liq javob: http://dash.example/assistant?s=s-1")
    assert "Taklif" not in text_
    assert "http" not in fmt.answer_message("Jarvis", done(), "", [])


def test_flags_replace_the_check_line() -> None:
    flags = [{"flag": "value_threshold_confusion", "values": ["12 (mem_drift)"]}]
    text_ = fmt.answer_message("Jarvis", done(flags=flags), "", [])
    assert "⚠️ Chegara qiymat deb aytilgan bo'lishi mumkin: 12 (mem_drift)." in text_
    assert fmt.VERIFIED not in text_
    assert fmt.NO_DATA in fmt.answer_message("Jarvis", done(blocks={}), "", [])


def test_hypotheses_and_proposals_are_information_only() -> None:
    hyp = [{"cause_class": "memory_pressure", "confidence": "high",
            "evidence": [{"block": "d1", "fact": "xotira 93%"}]}]  # fmt: skip
    text_ = fmt.answer_message(
        "Jarvis", done(hypotheses=hyp, missing_data=["jarayonlar"]), "http://dash.example",
        ["inc-1", None, "inc-1"],
    )  # fmt: skip
    assert "1. Xotira bosimi (ishonch: yuqori)" in text_ and "• xotira 93% [d1]" in text_
    assert "Yetishmayotgan ma'lumot: jarayonlar" in text_
    assert "Telegram'dan qabul qilinmaydi" in text_
    assert text_.count("Insident: http://dash.example/incidents/inc-1") == 1


def test_model_and_data_text_cannot_become_markup_links_or_commands() -> None:
    hostile = (
        "<b>qalin</b> *x* [bos](http://evil.com/a) www.evil.uz @admin /unlink "
        "10.0.0.7 disk /var/log 93.5% 15.1"
    )
    flags = [{"flag": "unknown_host", "hosts": ["evil.com"]}]
    text_ = fmt.answer_message("Jarvis", done(answer=hostile, flags=flags), "", [])
    assert "<b>qalin</b> *x*" in text_  # literal: no parse_mode is ever sent
    for live in ("://", "evil.com", "evil.uz", "@admin", " /unlink", "10.0.0.7", " /var"):
        assert live not in text_, live
    assert "93.5% 15.1" in text_  # numbers are untouched


def test_message_fits_telegram_and_keeps_its_footer() -> None:
    for answer in ("so'z " * 3000, "🚨" * 4000):
        flags = [{"flag": "truncated"}]
        text_ = fmt.answer_message(
            "Jarvis", done(answer=answer, flags=flags), "http://dash.example", ["inc-1"]
        )
        assert fmt.length(text_) <= fmt.LIMIT
        assert fmt.CUT in text_ and "Manbalar: d1 · list_alerts" in text_
        assert text_.endswith("To'liq javob: http://dash.example/assistant?s=s-1")
    assert len(text_) < len("🚨" * 4000)


async def test_errors_never_carry_the_bot_token(engine: AsyncEngine, caplog: Any) -> None:
    async with world(engine) as w:
        w.stub.fail = True  # the stub's error body echoes the token
        assert await w.say(tg_id(), "/help") == "help"
    assert TOKEN not in caplog.text and "message not sent" in caplog.text


# ------------------------------------------------------------------------------- hardening


@pytest.mark.parametrize("why", ["stale", "throttled", "foreign_chat", "forwarded", "flooding"])
async def test_a_posted_but_unused_code_is_burned(engine: AsyncEngine, why: str) -> None:
    """In a group others can read the message: the code in it must not stay valid."""
    async with world(engine) as w:
        user_id, username = await make_user(engine, "admin")
        sender = tg_id()
        extra: dict[str, Any] = {}
        if why == "throttled":
            for _ in range(w.settings.telegram_link_max_failures):
                await w.say(sender, "/link AAAAAAAAAA")
        if why == "flooding":
            for _ in range(w.settings.telegram_messages_per_minute):
                await w.say(sender, "/help")
        code = await w.code(user_id, username)
        if why == "stale":
            extra = {"date": int((datetime.now(UTC) - timedelta(hours=1)).timestamp())}
        if why == "forwarded":
            extra = {"forward_origin": {"type": "user"}}
        chat = "-1001234" if why == "foreign_chat" else GROUP
        assert await w.say(sender, f"/link {code}", chat=chat, extra=extra) != "linked"
        assert await w.say(tg_id(), f"/link {code}") == "bad_code"  # the copycat
        assert await w.one("SELECT count(*) FROM telegram_links") == 0


async def test_relayed_messages_are_not_questions(engine: AsyncEngine, seeded: None) -> None:
    async with world(engine) as w:
        sender, _, _ = await w.linked()
        w.stub.calls.clear()
        for field in ("forward_origin", "forward_date", "via_bot", "sender_chat"):
            assert await w.say(sender, "/jarvis holat?", extra={field: 1}) == "ignored"
        assert not w.bot.tasks and w.stub.calls == []


async def test_floods_stop_and_running_questions_are_capped(
    engine: AsyncEngine, seeded: None
) -> None:
    async with (
        world(engine, telegram_max_running_questions=1, assistant_queue_wait_seconds=30) as w,
        engine.connect() as holder,
    ):
        first, _, _ = await w.linked()
        second, _, _ = await w.linked()
        w.stub.calls.clear()
        outcomes = [await w.say(first, "/help") for _ in range(15)]
        assert outcomes.count("help") == w.settings.telegram_messages_per_minute - 1  # + /link
        assert outcomes[-1] == "dropped" and len(w.sent()) == outcomes.count("help")
        lock = {"c": LOCK_CLASS, "k": GLOBAL_KEY}
        await holder.execute(text("SELECT pg_advisory_lock(:c, :k)"), lock)
        try:
            third, _, _ = await w.linked()
            assert await w.say(second, "/jarvis holat?") == "asked"
            assert await w.say(third, "/jarvis holat?") == "busy"
        finally:
            await w.bot.close()
            await holder.execute(text("SELECT pg_advisory_unlock(:c, :k)"), lock)


def test_defang_covers_tags_phones_and_odd_spellings() -> None:
    for live in ("+998901234567", "#tag", " /1abc", " /_x", "cafe\u0301.com", "...10.0.0.7"):
        out = fmt.defang(f"matn {live}")
        for bad in ("+998", "#", " /", ".com", "10.0.0.7"):
            assert bad not in out, (live, out)
    assert fmt.defang("xotira +5% 93.5 10/12") == "xotira +5% 93.5 10/12"


def test_a_long_check_list_never_pushes_out_the_proposal_and_link() -> None:
    flags = [{"flag": "unverified_number", "values": ["9" * 900]} for _ in range(8)]
    text_ = fmt.answer_message(
        "Jarvis", done(flags=flags), "http://dash.example", [f"inc-{i}" for i in range(50)]
    )
    assert fmt.length(text_) <= fmt.LIMIT
    assert "Telegram'dan qabul qilinmaydi" in text_
    assert text_.endswith("To'liq javob: http://dash.example/assistant?s=s-1")


# ----------------------------------------------------------- the bot's own name, and the channel


async def test_commands_addressed_to_another_bot_are_not_ours(engine: AsyncEngine) -> None:
    async with world(engine) as w:
        sender, user_id, username = await w.linked()
        w.stub.calls.clear()
        assert await w.say(sender, "/help@SomeoneElseBot") == "ignored"
        assert await w.say(sender, "/unlink@SomeoneElseBot") == "ignored"
        assert await w.say(sender, "/jarvis@SomeoneElseBot holat?") == "ignored"
        assert not w.sent() and not w.bot.tasks
        assert await w.one("SELECT count(*) FROM telegram_links") == 1  # still linked
        # ours: any case; and a command without a name
        assert await w.say(sender, f"/help@{BOT_NAME.lower()}") == "help"
        assert await w.say(sender, "/help") == "help"
        # a code posted for another bot is exposed all the same
        code = await w.code(user_id, username)
        assert await w.say(tg_id(), f"/link@SomeoneElseBot {code}") == "ignored"
        assert await w.say(tg_id(), f"/link {code}") == "bad_code"


async def test_an_unknown_bot_name_fails_closed(engine: AsyncEngine) -> None:
    async with world(engine) as w:
        sender, _, _ = await w.linked()
        w.stub.fail = True  # getMe cannot be answered: do not guess
        assert await w.say(sender, f"/help@{BOT_NAME}") == "ignored"
        w.stub.fail = False
        assert await w.say(sender, f"/help@{BOT_NAME}") == "help"  # and recovers


async def test_dashboard_offers_linking_only_when_the_channel_exists(
    api: httpx.AsyncClient, engine: AsyncEngine
) -> None:
    _, h = await logged_in(engine, api, "viewer")
    expected = [(None, "unknown"), (False, "not_configured"), (True, None)]
    for flag, reason in expected:
        if flag is not None:
            await channel_up(engine, flag)
        got = (await api.get("/api/v1/telegram-link")).json()
        assert (got["available"], got["reason"]) == (reason is None, reason)
        r = await api.post("/api/v1/telegram-link/code", headers=h)
        assert (r.status_code == 200) == (reason is None), r.text
        if reason:
            assert reason in r.json()["detail"]
    assert await w_codes(engine) == 1  # only the one issued while the channel was up


async def w_codes(engine: AsyncEngine) -> int:
    async with engine.connect() as conn:
        return int(await conn.scalar(text("SELECT count(*) FROM telegram_link_codes")) or 0)
