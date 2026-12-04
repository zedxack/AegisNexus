"""Stage 10a: the write API. Approval parity with Telegram, watch-only, kill switch, audit."""

from datetime import timedelta
from typing import Any
from uuid import UUID

import httpx
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncEngine

from app.responder.approvals import derive_key, handle_callback, make_callback_data
from app.responder.engine import tick
from app.responder.telegram import TelegramApi
from tests.api_helpers import audit_rows, logged_in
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

BASE = "/api/v1/actions"


async def pending(engine: AsyncEngine, hostname: str, s: Any) -> UUID:
    """Drive one L3 action to `pending_approval` / phase approval through the real responder."""
    async with engine.begin() as conn:
        sid = await add_server(conn, hostname)
        await add_alert(conn, sid, "cpu_high", "", "warning", now=utcnow())
    await tick(engine, s, utcnow())
    a = await one_action(engine, server_id=sid)
    await agent_finishes(engine, a.id, output=DRY)
    await tick(engine, s, utcnow())
    a = await one_action(engine, server_id=sid)
    assert (a.status, a.phase) == ("pending_approval", "approval")
    return UUID(str(a.id))


async def snapshot(engine: AsyncEngine, action_id: UUID) -> dict[str, Any]:
    """Everything about an action that must not depend on WHO approved it."""
    a = await one_action(engine, id=action_id)
    cmds = await commands_of(engine, action_id)
    return {
        "status": a.status, "phase": a.phase, "steps": a.steps, "steps_issued": a.steps_issued,
        "approved_set": a.approved_at is not None, "reason": a.reason,
        "commands": [(c.type, c.params, c.dry_run) for c in cmds],
        # api.action_decision is the API's own extra row (carries the IP); the rest is shared
        "audit": [x for x in await audit_actions(engine, action_id) if x != "api.action_decision"],
    }  # fmt: skip


async def test_api_approval_is_identical_to_the_telegram_path(
    engine: AsyncEngine, api: httpx.AsyncClient
) -> None:
    s = settings_for()
    await install_playbook(engine, **L3)
    via_api = await pending(engine, "web-01", s)
    via_tg = await pending(engine, "db-01", s)
    username, h = await logged_in(engine, api, "operator")

    r = await api.post(f"{BASE}/{via_api}/approve", headers=h)
    assert r.status_code == 200 and r.json()["status"] == "running"

    with StubTelegram() as stub:
        ts = settings_for(stub)
        key = derive_key(ts)
        cb = stub.callback(make_callback_data(key, "a", via_tg), from_id=int(CHAT_ID))
        async with httpx.AsyncClient(timeout=5) as c:
            decision = await handle_callback(engine, ts, TelegramApi(ts, c), key, cb, utcnow())
    assert decision is not None and decision.ok

    a, t = await snapshot(engine, via_api), await snapshot(engine, via_tg)
    assert a == t  # same state machine, same pinned kill target, same command, same audit trail
    assert a["steps"][0]["params"]["expect_pid"] == 4321  # guard_steps ran on the API path too
    assert a["commands"][-1][0] == "process.kill_top" and a["commands"][-1][2] is False
    # only the actor differs, and it is recorded
    act_api, act_tg = await one_action(engine, id=via_api), await one_action(engine, id=via_tg)
    assert act_api.decided_by == f"user:{username}" and act_api.approved_by is not None
    assert act_tg.decided_by == f"telegram:{CHAT_ID}"


async def test_api_reject_is_identical_to_the_telegram_path(
    engine: AsyncEngine, api: httpx.AsyncClient
) -> None:
    s = settings_for()
    await install_playbook(engine, **L3)
    via_api = await pending(engine, "web-01", s)
    via_tg = await pending(engine, "db-01", s)
    _, h = await logged_in(engine, api, "operator")
    assert (await api.post(f"{BASE}/{via_api}/reject", headers=h)).json()["status"] == "rejected"
    with StubTelegram() as stub:
        ts = settings_for(stub)
        key = derive_key(ts)
        cb = stub.callback(make_callback_data(key, "r", via_tg), from_id=int(CHAT_ID))
        async with httpx.AsyncClient(timeout=5) as c:
            await handle_callback(engine, ts, TelegramApi(ts, c), key, cb, utcnow())
    a, t = await snapshot(engine, via_api), await snapshot(engine, via_tg)
    assert a == t and a["status"] == "rejected" and len(a["commands"]) == 1  # only the dry run


async def test_second_decision_is_refused_and_nothing_runs_twice(
    engine: AsyncEngine, api: httpx.AsyncClient
) -> None:
    s = settings_for()
    await install_playbook(engine, **L3)
    aid = await pending(engine, "web-01", s)
    _, h = await logged_in(engine, api, "operator")
    assert (await api.post(f"{BASE}/{aid}/approve", headers=h)).status_code == 200
    again = await api.post(f"{BASE}/{aid}/approve", headers=h)
    other = await api.post(f"{BASE}/{aid}/reject", headers=h)
    assert again.status_code == other.status_code == 409
    assert again.json()["detail"]["status"] == "running"
    assert len(await commands_of(engine, aid)) == 2  # dry run + exactly one real step


async def test_expired_approval_is_refused(engine: AsyncEngine, api: httpx.AsyncClient) -> None:
    s = settings_for()
    await install_playbook(engine, **L3)
    aid = await pending(engine, "web-01", s)
    async with engine.begin() as conn:
        await conn.execute(text("UPDATE actions SET approval_expires_at = :t WHERE id = :i"),
                           {"t": utcnow() - timedelta(seconds=1), "i": aid})  # fmt: skip
    _, h = await logged_in(engine, api, "operator")
    r = await api.post(f"{BASE}/{aid}/approve", headers=h)
    assert r.status_code == 409
    assert (await one_action(engine, id=aid)).status == "pending_approval"  # not run, not approved
    assert len(await commands_of(engine, aid)) == 1


async def test_viewer_cannot_decide_and_the_action_stays_pending(
    engine: AsyncEngine, api: httpx.AsyncClient
) -> None:
    s = settings_for()
    await install_playbook(engine, **L3)
    aid = await pending(engine, "web-01", s)
    _, h = await logged_in(engine, api, "viewer")
    for verb in ("approve", "reject", "watch"):
        assert (await api.post(f"{BASE}/{aid}/{verb}", headers=h)).status_code == 403
    a = await one_action(engine, id=aid)
    assert (a.status, a.phase, a.decided_by) == ("pending_approval", "approval", None)
    assert await audit_rows(engine, "api.action_decision", entity_id=str(aid)) == []


async def test_decisions_are_audited_with_user_and_ip(
    engine: AsyncEngine, api: httpx.AsyncClient
) -> None:
    s = settings_for()
    await install_playbook(engine, **L3)
    aid = await pending(engine, "web-01", s)
    username, h = await logged_in(engine, api, "operator")
    await api.post(f"{BASE}/{aid}/approve", headers=h)
    await api.post(f"{BASE}/{aid}/approve", headers=h)  # refused, still audited
    rows = await audit_rows(engine, "api.action_decision", entity_id=str(aid))
    assert [r.details["ok"] for r in rows] == [True, False]
    assert all(r.actor_id == username and r.actor_type == "user" and r.ip for r in rows)
    shared = await audit_rows(engine, "action.approved", entity_id=str(aid))
    assert len(shared) == 1 and shared[0].details["decided_by"] == f"user:{username}"


async def test_db_kill_switch_stops_a_pending_approval_like_telegram_would(
    engine: AsyncEngine, api: httpx.AsyncClient
) -> None:
    s = settings_for()
    await install_playbook(engine, **L3)
    aid = await pending(engine, "web-01", s)
    _, admin_h = await logged_in(engine, api, "admin")
    assert (
        await api.put("/api/v1/autoremediation", json={"enabled": False}, headers=admin_h)
    ).status_code == 200
    r = await api.post(f"{BASE}/{aid}/approve", headers=admin_h)
    assert r.status_code == 409 and r.json()["detail"]["status"] == "skipped"
    a = await one_action(engine, id=aid)
    assert a.status == "skipped" and "kill_switch" in a.reason
    assert len(await commands_of(engine, aid)) == 1  # the kill step was NEVER queued


# ---------------------------------------------------------------------------- watch only


async def test_watch_only_rejects_and_pauses_new_actions_for_30_minutes(
    engine: AsyncEngine, api: httpx.AsyncClient
) -> None:
    s = settings_for()
    await install_playbook(engine, **L3)
    aid = await pending(engine, "web-01", s)
    user, h = await logged_in(engine, api, "operator")
    r = await api.post(f"{BASE}/{aid}/watch", headers=h)
    assert r.status_code == 200 and r.json()["status"] == "rejected" and r.json()["watch_until"]
    a = await one_action(engine, id=aid)
    assert a.status == "rejected" and a.reason == "rejected by operator: watch only"
    async with engine.connect() as conn:
        left = await conn.scalar(
            text("SELECT extract(epoch FROM watch_until - now()) FROM incidents")
        )
    assert 1700 < left <= 1800
    assert len(await audit_rows(engine, "incident.watch_only", actor_id=user)) == 1

    # a NEW matching alert on the same server (new incident impossible: one open per server)
    async with engine.begin() as conn:
        sid = await conn.scalar(text("SELECT server_id FROM actions WHERE id = :i"), {"i": aid})
        await conn.execute(text("UPDATE alerts SET state = 'resolved', resolved_at = now()"))
        await add_alert(conn, sid, "cpu_high", "", "warning", now=utcnow())
    res = await tick(engine, s, utcnow() + timedelta(seconds=600))  # past the playbook cooldown
    assert res.counters.get("watch_only") == 1
    async with engine.connect() as conn:
        skipped = (
            (await conn.execute(text("SELECT reason FROM actions WHERE status = 'skipped'")))
            .scalars()
            .all()
        )
    assert skipped == ["watch_only"]

    # after the pause the responder acts again
    async with engine.begin() as conn:
        await conn.execute(text("UPDATE incidents SET watch_until = now() - interval '1 second'"))
        await conn.execute(text("UPDATE alerts SET state = 'resolved', resolved_at = now()"))
        await add_alert(conn, sid, "cpu_high", "", "warning", now=utcnow())
    res = await tick(engine, s, utcnow() + timedelta(seconds=600))
    assert res.created == 1


# ------------------------------------------------------------------------- kill switch


async def test_admin_kill_switch_is_runtime_audited_and_obeyed_by_the_responder(
    engine: AsyncEngine, api: httpx.AsyncClient
) -> None:
    s = settings_for()
    await install_playbook(engine, **L3)
    admin, h = await logged_in(engine, api, "admin")
    off = await api.put("/api/v1/autoremediation", json={"enabled": False}, headers=h)
    assert off.json() == {"env_enabled": True, "db_enabled": False, "effective": False}
    async with engine.begin() as conn:
        sid = await add_server(conn, "web-01")
        await add_alert(conn, sid, "cpu_high", "", "warning", now=utcnow())
    res = await tick(engine, s, utcnow())  # no restart: the responder reads the DB flag
    assert res.counters == {"kill_switch": 1} and res.created == 0

    on = await api.put("/api/v1/autoremediation", json={"enabled": True}, headers=h)
    assert on.json()["effective"] is True
    async with engine.begin() as conn:
        await conn.execute(text("UPDATE alerts SET state = 'resolved', resolved_at = now()"))
        await add_alert(conn, sid, "cpu_high", "", "warning", now=utcnow())
    assert (await tick(engine, s, utcnow() + timedelta(seconds=600))).created == 1
    rows = await audit_rows(engine, "autoremediation.set", actor_id=admin)
    assert [(r.details["enabled"], r.details["previous"]) for r in rows] == [
        (False, True),
        (True, False),
    ]
    assert all(r.ip for r in rows)


async def test_env_false_always_wins_the_web_may_turn_off_but_never_on(
    engine: AsyncEngine, api: httpx.AsyncClient, monkeypatch: Any
) -> None:
    from app.core.config import get_settings

    monkeypatch.setenv("AUTOREMEDIATION_ENABLED", "false")
    get_settings.cache_clear()
    try:
        admin, h = await logged_in(engine, api, "admin")
        url = "/api/v1/autoremediation"
        # ON is refused with a clear error ...
        r = await api.put(url, json={"enabled": True}, headers=h)
        assert r.status_code == 409
        d = r.json()["detail"]
        assert "AUTOREMEDIATION_ENABLED=false" in d["message"] and d["effective"] is False
        # ... nothing was stored, so the DB layer is unchanged (still its default: enabled)
        async with engine.connect() as conn:
            assert await conn.scalar(text("SELECT count(*) FROM runtime_settings")) == 0
        # ... and the refused attempt is itself audited (who, from where, why)
        (row,) = await audit_rows(engine, "autoremediation.set_refused", actor_id=admin)
        assert (
            row.details["reason"] == "env_disabled" and row.details["requested"] is True and row.ip
        )
        assert await audit_rows(engine, "autoremediation.set", actor_id=admin) == []
        # OFF is always allowed (fail-safe direction), even when env already says false
        off = await api.put(url, json={"enabled": False}, headers=h)
        assert off.status_code == 200 and off.json() == {
            "env_enabled": False, "db_enabled": False, "effective": False}  # fmt: skip
        assert len(await audit_rows(engine, "autoremediation.set", actor_id=admin)) == 1
        # with db=false stored, ON is still refused (env wins) and /protections says so
        assert (await api.put(url, json={"enabled": True}, headers=h)).status_code == 409
        prot = (await api.get("/api/v1/protections")).json()["autoremediation"]
        assert prot == {"env_enabled": False, "db_enabled": False, "effective": False}
        assert len(await audit_rows(engine, "autoremediation.set_refused", actor_id=admin)) == 2
    finally:
        monkeypatch.undo()
        get_settings.cache_clear()


async def test_responder_obeys_env_false_even_if_the_db_flag_says_enabled(
    engine: AsyncEngine,
) -> None:
    await install_playbook(engine, **L3)
    async with engine.begin() as conn:
        sid = await add_server(conn, "web-01")
        await add_alert(conn, sid, "cpu_high", "", "warning", now=utcnow())
    res = await tick(engine, settings_for(autoremediation_enabled=False), utcnow())
    assert res.counters == {"kill_switch": 1} and res.created == 0  # db row absent = enabled


async def test_viewer_and_operator_cannot_reach_the_kill_switch_refusal_path(
    engine: AsyncEngine, api: httpx.AsyncClient
) -> None:
    for role in ("viewer", "operator"):
        api.cookies.clear()
        _, h = await logged_in(engine, api, role)
        r = await api.put("/api/v1/autoremediation", json={"enabled": False}, headers=h)
        assert r.status_code == 403
    async with engine.connect() as conn:
        assert await conn.scalar(text("SELECT count(*) FROM runtime_settings")) == 0


async def test_watch_only_audit_row_names_who_what_and_until_when(
    engine: AsyncEngine, api: httpx.AsyncClient
) -> None:
    s = settings_for()
    await install_playbook(engine, **L3)
    aid = await pending(engine, "web-01", s)
    user, h = await logged_in(engine, api, "operator")
    r = await api.post(f"{BASE}/{aid}/watch", headers=h)
    until = r.json()["watch_until"]
    (row,) = await audit_rows(engine, "incident.watch_only", actor_id=user)
    assert row.actor_type == "user" and row.entity_type == "incident" and row.ip
    assert row.details["action_id"] == str(aid)
    assert row.details["watch_until"].replace("+00:00", "") == until.replace("+00:00", "")
    # the decision itself is audited as well, through the shared path and by the API
    assert "action.rejected" in await audit_actions(engine, aid)
    (dec,) = await audit_rows(engine, "api.action_decision", entity_id=str(aid))
    assert dec.details["verb"] == "watch" and dec.details["ok"] is True


async def test_watch_only_expires_with_time_not_only_by_hand(
    engine: AsyncEngine, api: httpx.AsyncClient
) -> None:
    s = settings_for()
    await install_playbook(engine, **L3)
    aid = await pending(engine, "web-01", s)
    _, h = await logged_in(engine, api, "operator")
    await api.post(f"{BASE}/{aid}/watch", headers=h)
    async with engine.connect() as conn:
        sid = await conn.scalar(text("SELECT server_id FROM actions WHERE id = :i"), {"i": aid})
    pause = get_watch_seconds()

    async def probe(offset_seconds: float) -> Any:
        """A FRESH matching alert (started at the probe's own time, so it is not stale) and a
        responder tick at that time; the playbook cooldown (120 s) is long over."""
        when = utcnow() + timedelta(seconds=offset_seconds)
        async with engine.begin() as conn:
            await conn.execute(text("UPDATE alerts SET state = 'resolved', resolved_at = now()"))
            await add_alert(conn, sid, "cpu_high", "", "warning", now=when)
        return await tick(engine, s, when)

    early = await probe(600)  # 10 min in
    assert early.counters.get("watch_only") == 1 and early.created == 0
    late = await probe(pause - 5)  # 5 s before the end
    assert late.counters.get("watch_only") == 1 and late.created == 0
    over = await probe(pause + 5)  # 5 s after the end: the same alert pattern now creates an action
    assert over.created == 1 and not over.counters.get("watch_only")


async def test_a_pending_approval_is_refused_while_watch_only_is_active(
    engine: AsyncEngine, api: httpx.AsyncClient
) -> None:
    s = settings_for()
    await install_playbook(engine, **L3)
    aid = await pending(engine, "web-01", s)
    async with engine.begin() as conn:  # an operator pressed "watch" on the incident meanwhile
        await conn.execute(text("UPDATE incidents SET watch_until = now() + interval '10 minutes'"))
    _, h = await logged_in(engine, api, "operator")
    r = await api.post(f"{BASE}/{aid}/approve", headers=h)
    assert r.status_code == 409 and r.json()["detail"]["status"] == "skipped"
    assert "watch_only" in (await one_action(engine, id=aid)).reason
    assert len(await commands_of(engine, aid)) == 1  # the kill step was never queued


def get_watch_seconds() -> int:
    from app.core.config import get_settings

    return get_settings().watch_only_seconds
