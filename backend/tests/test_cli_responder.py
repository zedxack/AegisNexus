"""CLI for Stage 6: commands cancel, playbooks, actions approve/reject, resume-auto, timeline."""

from datetime import timedelta
from typing import Any

import pytest
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncEngine

from app.responder.engine import tick
from app.services.commands import create_command
from tests.responder_helpers import (
    add_alert,
    add_server,
    agent_finishes,
    audit_actions,
    commands_of,
    install_playbook,
    one_action,
    resolve_alert,
    settings_for,
    utcnow,
)
from tests.test_cli import run_cli
from tests.test_responder import DRY, L3


async def queue(engine: AsyncEngine, hostname: str = "web-01") -> Any:
    async with engine.begin() as conn:
        await add_server(conn, hostname)
        cmd = await create_command(
            conn, hostname=hostname, type_="diagnostics.collect", params={}, dry_run=False,
            created_by="t", expires_in_seconds=300,
        )  # fmt: skip
    return cmd.id


async def status(engine: AsyncEngine, cid: Any) -> str:
    async with engine.connect() as conn:
        return str(await conn.scalar(text("SELECT status FROM commands WHERE id = :i"), {"i": cid}))


async def test_commands_cancel_only_queued_and_cancelled_is_never_leased(
    engine: AsyncEngine, capsys: pytest.CaptureFixture[str]
) -> None:
    cid = await queue(engine)
    assert await run_cli("commands", "cancel", str(cid)) == 0
    assert await status(engine, cid) == "cancelled"
    assert "command.cancelled" in await audit_actions(engine, cid)
    async with engine.connect() as conn:  # the poll query must not hand it out
        n = await conn.scalar(
            text("SELECT count(*) FROM commands WHERE status = 'queued' AND id = :i"), {"i": cid}
        )
    assert n == 0
    capsys.readouterr()
    assert await run_cli("commands", "cancel", str(cid)) == 2  # already cancelled
    assert "only a queued command" in capsys.readouterr().err

    cid2 = await queue(engine, "web-02")  # a dispatched one cannot be recalled
    async with engine.begin() as conn:
        await conn.execute(
            text("UPDATE commands SET status = 'dispatched', "
                 "lease_until = now() + interval '1 min' WHERE id = :i"),
            {"i": cid2},
        )  # fmt: skip
    assert await run_cli("commands", "cancel", str(cid2)[-8:]) == 2
    assert await status(engine, cid2) == "dispatched"
    assert await run_cli("commands", "cancel", "ffffffff") == 3


async def l3_pending(engine: AsyncEngine) -> Any:
    await install_playbook(engine, **L3)
    async with engine.begin() as conn:
        sid = await add_server(conn)
        aid, _ = await add_alert(conn, sid, "cpu_high", "", "warning", now=utcnow())
    s = settings_for()
    await tick(engine, s, utcnow())
    a = await one_action(engine)
    await agent_finishes(engine, a.id, output=DRY)
    await tick(engine, s, utcnow())
    return await one_action(engine), aid, sid


async def test_cli_approve_and_reject_fallback(
    engine: AsyncEngine, capsys: pytest.CaptureFixture[str]
) -> None:
    a, _, _ = await l3_pending(engine)
    assert await run_cli("actions", "reject", str(a.id)[-8:]) == 0
    assert (await one_action(engine)).status == "rejected"
    assert await run_cli("actions", "approve", str(a.id)) == 2  # too late
    out = capsys.readouterr().out
    assert "Rad etildi" in out and "Allaqachon" in out
    assert [c.dry_run for c in await commands_of(engine, a.id)] == [True]
    assert await run_cli("actions", "approve", "ffffffff") == 3


async def test_cli_approve_queues_the_guarded_real_command(engine: AsyncEngine) -> None:
    a, _, _ = await l3_pending(engine)
    assert await run_cli("actions", "approve", str(a.id)) == 0
    real = [c for c in await commands_of(engine, a.id) if not c.dry_run]
    assert real[0].params == {"by": "cpu", "expect_pid": 4321, "expect_name": "yes"}
    assert (await one_action(engine)).decided_by == "system:cli"


async def test_cli_listing_commands_run_and_playbook_toggle(
    engine: AsyncEngine, capsys: pytest.CaptureFixture[str]
) -> None:
    a, _, _ = await l3_pending(engine)
    capsys.readouterr()
    assert await run_cli("playbooks", "list") == 0
    assert "kill_cpu_hog" in capsys.readouterr().out
    assert await run_cli("playbooks", "show", "kill_cpu_hog") == 0
    assert '"approval_timeout_seconds": 600' in capsys.readouterr().out
    assert await run_cli("playbooks", "disable", "kill_cpu_hog") == 0
    async with engine.connect() as conn:
        assert await conn.scalar(text("SELECT enabled FROM playbooks")) is False
    assert await run_cli("playbooks", "enable", "kill_cpu_hog") == 0
    assert await run_cli("playbooks", "enable", "nope") == 3
    capsys.readouterr()
    assert await run_cli("actions", "list") == 0
    assert "kill_cpu_hog" in capsys.readouterr().out
    assert await run_cli("actions", "list", "--status", "pending_approval") == 0
    assert await run_cli("actions", "show", str(a.id)[-8:]) == 0
    shown = capsys.readouterr().out
    assert "plan (dry-run)" in shown and "action.awaiting_approval" in shown
    assert await run_cli("incidents", "show", "ffffffff") == 3


async def test_resume_auto_clears_the_breaker_and_audits(
    engine: AsyncEngine, capsys: pytest.CaptureFixture[str]
) -> None:
    async with engine.begin() as conn:
        sid = await add_server(conn)
        await conn.execute(
            text("UPDATE servers SET auto_remediation_paused = true, "
                 "auto_remediation_paused_reason = 'x'")
        )  # fmt: skip
    assert await run_cli("servers", "resume-auto", "--hostname", "web-01") == 0
    assert "was paused: True" in capsys.readouterr().out
    async with engine.connect() as conn:
        row = (await conn.execute(text("SELECT * FROM servers"))).one()
    assert row.auto_remediation_paused is False and row.auto_remediation_resumed_at is not None
    assert "server.auto_remediation_resumed" in await audit_actions(engine, sid)
    assert await run_cli("servers", "resume-auto", "--hostname", "ghost") == 3


async def test_incident_timeline_view_gives_the_thesis_metrics(
    engine: AsyncEngine, capsys: pytest.CaptureFixture[str]
) -> None:
    await install_playbook(engine)  # restart_failed_service, L1 with post-check
    t0 = utcnow().replace(microsecond=0)
    async with engine.begin() as conn:
        sid = await add_server(conn)
        aid, iid = await add_alert(conn, sid, now=t0)  # first_breach = t0 - 30 s, detected = t0
    s = settings_for()
    await tick(engine, s, t0 + timedelta(seconds=2))  # action starts at t0 + 2
    a = await one_action(engine)
    await agent_finishes(engine, a.id)
    await tick(engine, s, t0 + timedelta(seconds=5))  # -> post_check
    await resolve_alert(engine, aid)
    await tick(engine, s, t0 + timedelta(seconds=40))  # post-check passes: finished at t0 + 40
    async with engine.begin() as conn:
        await conn.execute(
            text("UPDATE incidents SET status = 'resolved', resolved_at = :r WHERE id = :i"),
            {"r": t0 + timedelta(seconds=90), "i": iid},
        )
    async with engine.connect() as conn:
        v = (await conn.execute(text("SELECT * FROM v_incident_timeline"))).one()
    assert v.first_breach_at == t0 - timedelta(seconds=30) and v.detected_at == t0
    assert v.first_action_at == t0 + timedelta(seconds=2)
    assert v.first_fix_attempt_at == t0 + timedelta(seconds=2)
    assert v.action_succeeded_at == t0 + timedelta(seconds=40)
    assert v.resolved_at == t0 + timedelta(seconds=90)
    assert (v.detection_latency_s, v.response_latency_s) == (30, 2)
    assert (v.fix_latency_s, v.mttr_s) == (40, 90)
    capsys.readouterr()
    assert await run_cli("incidents", "timeline") == 0
    assert "30s/2s/40s/90s" in capsys.readouterr().out
    assert await run_cli("incidents", "timeline", str(iid)[-8:]) == 0
    assert await run_cli("incidents", "show", str(iid)[-8:]) == 0
    assert "restart_failed_service" in capsys.readouterr().out
