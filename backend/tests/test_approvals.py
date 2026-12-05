"""Approval security + Telegram plumbing. Telegram is a LOCAL stub HTTP server (StubTelegram);
the real httpx client, the real HMAC code and the real database are used."""

import asyncio
from typing import Any
from uuid import UUID

import httpx
import pytest
from pydantic import SecretStr
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncEngine

from app.core.config import Settings
from app.responder.__main__ import run_poller
from app.responder.approvals import (
    derive_key,
    handle_callback,
    make_callback_data,
    parse_callback_data,
    send_approval_messages,
    sync_approval_messages,
)
from app.responder.engine import tick
from app.responder.telegram import TelegramApi, TelegramError
from tests.responder_helpers import (
    CHAT_ID,
    StubTelegram,
    add_alert,
    add_server,
    agent_finishes,
    audit_actions,
    commands_of,
    install_playbook,
    one_action,
    settings_for,
    utcnow,
)
from tests.test_responder import DRY, L3

OPERATOR = 777


def test_callback_data_roundtrip_forgery_and_size() -> None:
    s = settings_for()
    key = derive_key(s)
    aid = UUID("01a22835-e15a-7e5d-85a3-91b7e32ae5ae")
    for verb in ("a", "r"):
        data = make_callback_data(key, verb, aid)
        assert len(data.encode()) <= 64  # Telegram limit
        parsed = parse_callback_data(key, data)
        assert parsed is not None and (parsed.verb, parsed.action_id) == (verb, aid)
    good = make_callback_data(key, "a", aid)
    other_key = derive_key(settings_for(responder_hmac_key=SecretStr("another-secret")))
    assert parse_callback_data(other_key, good) is None  # wrong secret
    verb, hexid, mac = good.split(":")
    assert parse_callback_data(key, f"r:{hexid}:{mac}") is None  # approve MAC reused to reject
    assert parse_callback_data(key, f"a:{UUID(int=5).hex}:{mac}") is None  # other action id
    assert parse_callback_data(key, f"a:{hexid}:{'A' * 22}") is None  # guessed MAC
    for junk in ("", "a", "a:zz:zz", good + "x", good[:-1], "x:" + hexid + ":" + mac):
        assert parse_callback_data(key, junk) is None


async def pending_l3(engine: AsyncEngine, s: Settings) -> Any:
    await install_playbook(engine, **L3)
    async with engine.begin() as conn:
        sid = await add_server(conn)
        await add_alert(conn, sid, "cpu_high", "", "warning", now=utcnow())
    await tick(engine, s, utcnow())
    a = await one_action(engine)
    await agent_finishes(engine, a.id, output=DRY)
    await tick(engine, s, utcnow())
    return await one_action(engine)


async def with_api(s: Settings) -> tuple[httpx.AsyncClient, TelegramApi]:
    client = httpx.AsyncClient(timeout=5)
    return client, TelegramApi(s, client)


async def test_approval_message_has_signed_buttons_and_is_edited_after_the_decision(
    engine: AsyncEngine,
) -> None:
    with StubTelegram() as stub:
        s = settings_for(stub)
        key = derive_key(s)
        a = await pending_l3(engine, s)
        client, tg = await with_api(s)
        async with client:
            assert await send_approval_messages(engine, tg, key) == 1
            assert await send_approval_messages(engine, tg, key) == 0  # sent once only
            msg = stub.of("sendMessage")[0]
            assert msg["chat_id"] == CHAT_ID
            assert "yes (pid 4321" in msg["text"] and "TASDIQ KERAK" in msg["text"]
            row = msg["reply_markup"]["inline_keyboard"][0]
            assert [b["text"] for b in row] == ["✅ Tasdiqlash", "❌ Rad etish"]
            parsed = [parse_callback_data(key, b["callback_data"]) for b in row]
            assert [p.verb for p in parsed if p] == ["a", "r"]
            assert all(p and p.action_id == a.id for p in parsed)
            stored = await one_action(engine)
            assert stored.approval_message_id == 101 and stored.approval_chat_id == CHAT_ID

            cb = stub.callback(row[0]["callback_data"], from_id=int(CHAT_ID))
            d = await handle_callback(engine, s, tg, key, cb, utcnow())
            assert d is not None and d.ok
            assert stub.of("answerCallbackQuery")[-1]["text"] == "✅ Tasdiqlandi"
            await sync_approval_messages(engine, tg, utcnow())
            edit = stub.of("editMessageText")[0]
            assert edit["message_id"] == 101 and edit["reply_markup"] == {"inline_keyboard": []}
            assert "✅ Tasdiqlandi (4242)" in edit["text"]
            assert msg["text"] in edit["text"]  # original request kept, outcome appended
            assert await sync_approval_messages(engine, tg, utcnow()) == 0  # closed
    real = [c for c in await commands_of(engine, a.id) if not c.dry_run]
    assert len(real) == 1 and real[0].params["expect_pid"] == 4321
    assert "action.approved" in await audit_actions(engine, a.id)


async def test_reject_button_rejects_and_edits_the_message(engine: AsyncEngine) -> None:
    with StubTelegram() as stub:
        s = settings_for(stub)
        key = derive_key(s)
        a = await pending_l3(engine, s)
        client, tg = await with_api(s)
        async with client:
            await send_approval_messages(engine, tg, key)
            cb = stub.callback(make_callback_data(key, "r", a.id), from_id=int(CHAT_ID))
            d = await handle_callback(engine, s, tg, key, cb, utcnow())
            assert d is not None and d.status == "rejected"
            await sync_approval_messages(engine, tg, utcnow())
            assert "❌ Rad etildi" in stub.of("editMessageText")[0]["text"]
    assert (await one_action(engine)).status == "rejected"
    assert [c.dry_run for c in await commands_of(engine, a.id)] == [True]  # nothing ran


async def audit_mark(engine: AsyncEngine) -> int:
    async with engine.connect() as conn:
        return int(await conn.scalar(text("SELECT coalesce(max(id), 0) FROM audit_logs")) or 0)


async def ignored_audit(engine: AsyncEngine, after_id: int) -> list[dict[str, Any]]:
    async with engine.connect() as conn:
        rows = await conn.execute(
            text("SELECT actor_type, actor_id, details FROM audit_logs "
                 "WHERE action = 'approval.ignored' AND id > :m ORDER BY id"),
            {"m": after_id},
        )  # fmt: skip
        return [{"actor": r.actor_type, "id": r.actor_id, **r.details} for r in rows]


@pytest.mark.parametrize(
    ("scenario", "reason"),
    [
        ("bad_hmac", "bad_hmac_or_malformed"),
        ("malformed", "bad_hmac_or_malformed"),
        ("foreign_chat", "foreign_chat"),
        ("stranger_in_group", "unauthorized_user"),
        ("viewer_user", "unauthorized_user"),
        ("inactive_operator", "unauthorized_user"),
    ],
)
async def test_forged_or_foreign_callbacks_are_ignored_audited_and_change_nothing(
    engine: AsyncEngine, scenario: str, reason: str
) -> None:
    with StubTelegram() as stub:
        # group chat setup: configured chat is a group (negative id), from.id is a person
        group = (
            "-1001"
            if scenario in ("stranger_in_group", "viewer_user", "inactive_operator")
            else CHAT_ID
        )
        s = settings_for(stub, telegram_chat_id=group)
        key = derive_key(s)
        a = await pending_l3(engine, s)
        async with engine.begin() as conn:
            await conn.execute(
                text(
                    "INSERT INTO users (username, password_hash, role, telegram_chat_id, "
                    "is_active) VALUES ('v', 'x', 'viewer', 901, true), "
                    "('i', 'x', 'operator', 902, false)"
                )
            )
        good = make_callback_data(key, "a", a.id)
        kwargs: dict[str, Any] = {
            "bad_hmac": {"data": good[:-3] + "AAA", "from_id": int(CHAT_ID)},
            "malformed": {"data": "approve-everything", "from_id": int(CHAT_ID)},
            "foreign_chat": {"data": good, "from_id": 31337, "chat_id": "555"},
            "stranger_in_group": {"data": good, "from_id": 31337, "chat_id": group},
            "viewer_user": {"data": good, "from_id": 901, "chat_id": group},
            "inactive_operator": {"data": good, "from_id": 902, "chat_id": group},
        }[scenario]
        mark = await audit_mark(engine)
        cb = stub.callback(**kwargs)
        client, tg = await with_api(s)
        async with client:
            assert await handle_callback(engine, s, tg, key, cb, utcnow()) is None
        assert stub.of("answerCallbackQuery")[-1]["text"] == "Ruxsat yo'q"
    after = await one_action(engine)
    assert (after.status, after.phase) == ("pending_approval", "approval")
    assert [c.dry_run for c in await commands_of(engine, a.id)] == [True]
    log = await ignored_audit(engine, mark)
    assert len(log) == 1 and log[0]["reason"] == reason and log[0]["actor"] == "telegram"


async def test_operator_user_in_a_group_chat_may_approve_by_telegram_id(
    engine: AsyncEngine,
) -> None:
    with StubTelegram() as stub:
        s = settings_for(stub, telegram_chat_id="-1001")
        key = derive_key(s)
        a = await pending_l3(engine, s)
        async with engine.begin() as conn:
            uid = await conn.scalar(
                text("INSERT INTO users (username, password_hash, role, telegram_chat_id) "
                     "VALUES ('op', 'x', 'operator', :t) RETURNING id"),
                {"t": OPERATOR},
            )  # fmt: skip
        cb = stub.callback(make_callback_data(key, "a", a.id), from_id=OPERATOR, chat_id="-1001")
        client, tg = await with_api(s)
        async with client:
            d = await handle_callback(engine, s, tg, key, cb, utcnow())
    assert d is not None and d.ok
    after = await one_action(engine)
    assert (after.status, after.approved_by, after.decided_by) == (
        "running", uid, f"telegram:{OPERATOR}",
    )  # fmt: skip


async def test_double_click_and_click_after_expiry_do_not_run_anything_twice(
    engine: AsyncEngine,
) -> None:
    with StubTelegram() as stub:
        s = settings_for(stub)
        key = derive_key(s)
        a = await pending_l3(engine, s)
        client, tg = await with_api(s)
        async with client:
            data = make_callback_data(key, "a", a.id)
            d1 = await handle_callback(
                engine, s, tg, key, stub.callback(data, from_id=4242), utcnow()
            )
            d2 = await handle_callback(
                engine, s, tg, key, stub.callback(data, from_id=4242), utcnow()
            )
        assert d1 is not None and d1.ok and d2 is not None and not d2.ok
        assert "Allaqachon" in stub.of("answerCallbackQuery")[-1]["text"]
    assert len([c for c in await commands_of(engine, a.id) if not c.dry_run]) == 1


async def test_poller_end_to_end_with_getupdates_long_polling(engine: AsyncEngine) -> None:
    with StubTelegram() as stub:
        s = settings_for(stub, telegram_poll_timeout_seconds=1)
        key = derive_key(s)
        a = await pending_l3(engine, s)
        stub.callback(make_callback_data(key, "a", a.id), from_id=4242)
        client, tg = await with_api(s)
        async with client:
            task = asyncio.create_task(run_poller(engine, s, tg, key))
            try:
                for _ in range(100):
                    # Wait for BOTH effects: the decision, and the next poll that confirms the
                    # update (offset 2). Cancelling between the two was a load-dependent race.
                    offsets_now = [p.get("offset") for p in stub.of("getUpdates")]
                    if (await one_action(engine)).status == "running" and 2 in offsets_now:
                        break
                    await asyncio.sleep(0.1)
            finally:
                task.cancel()
                with pytest.raises(asyncio.CancelledError):
                    await task
        assert (await one_action(engine)).status == "running"
        offsets = [p.get("offset") for p in stub.of("getUpdates")]
        assert offsets[0] is None and 2 in offsets  # confirmed: next poll asks for update_id + 1


async def test_telegram_errors_never_leak_the_bot_token(engine: AsyncEngine) -> None:
    with StubTelegram() as stub:
        s = settings_for(stub)
        stub.fail = True  # the stub's error body even echoes the token
        client, tg = await with_api(s)
        async with client:
            with pytest.raises(TelegramError) as e:
                await tg.send_message("hi")
        assert "TEST-TOKEN-123" not in str(e.value) and "<token>" in str(e.value)
    # connection refused: httpx puts the URL (with token) in some messages
    s2 = settings_for(stub, telegram_api_base="http://127.0.0.1:1")
    client, tg = await with_api(s2)
    async with client:
        with pytest.raises(TelegramError) as e2:
            await tg.send_message("hi")
    assert "TEST-TOKEN-123" not in str(e2.value)


async def test_failed_send_is_retried_and_telegram_unconfigured_means_cli_only(
    engine: AsyncEngine,
) -> None:
    with StubTelegram() as stub:
        s = settings_for(stub)
        key = derive_key(s)
        a = await pending_l3(engine, s)
        client, tg = await with_api(s)
        async with client:
            stub.fail = True
            assert await send_approval_messages(engine, tg, key) == 0
            assert (await one_action(engine)).approval_message_id is None
            stub.fail = False
            assert await send_approval_messages(engine, tg, key) == 1
    assert await send_approval_messages(engine, None, None) == 0  # no Telegram: nothing, no crash
    assert (await one_action(engine)).id == a.id
