"""Proposals (ADR 0011 s.5): only a row in assistant_proposals; acceptance goes through the
responder's own path (playbook_eligible + _create_action/_skip_reason); L3 only via decide()."""

from datetime import timedelta
from typing import Any
from uuid import UUID

import pytest
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncEngine

from app.assistant import proposals
from app.assistant.proposals import ProposalError
from app.assistant.tools import ProposeAction, ToolRefused, load_enums
from app.responder.approvals import decide
from app.responder.engine import match_alerts
from tests.assistant_helpers import ADMIN_CLI, NOW, OPERATOR, VIEWER, playbooks, ro_conn, seed
from tests.responder_helpers import audit_actions, resolve_alert, settings_for

T1 = NOW + timedelta(seconds=60)


async def session(engine: AsyncEngine) -> UUID:
    async with engine.begin() as conn:
        sid = await conn.scalar(
            text(
                "INSERT INTO assistant_sessions (actor, role, channel) "
                "VALUES ('user:op-test', 'operator', 'cli') RETURNING id"
            )
        )
    assert isinstance(sid, UUID)
    return sid


async def propose(engine: AsyncEngine, actor: Any = OPERATOR, **args: Any) -> dict[str, Any]:
    sid = await session(engine)
    async with ro_conn() as ro:
        enums = await load_enums(ro)
        a = ProposeAction.model_validate(
            {"playbook_key": "kill_cpu_hog", "hostname": "web-01", "reason": "CPU 97%"} | args,
            context={"enums": enums},
        )
        header, _ = await proposals.create(engine, ro, settings_for(), NOW, actor, sid, a)
    return header


async def proposal_rows(engine: AsyncEngine) -> list[Any]:
    async with engine.connect() as conn:
        return list(
            await conn.execute(
                text(
                    "SELECT id, status, outcome, action_id, alert_id, decided_by, expires_at "
                    "FROM assistant_proposals ORDER BY created_at"
                )
            )
        )


async def actions_count(engine: AsyncEngine) -> int:
    async with engine.connect() as conn:
        n = await conn.scalar(text("SELECT count(*) FROM actions"))
    return int(n or 0)


async def test_viewer_cannot_propose(engine: AsyncEngine) -> None:
    await seed(engine)
    await playbooks(engine)
    with pytest.raises(ToolRefused, match="viewer"):
        await propose(engine, VIEWER)
    assert await proposal_rows(engine) == []


async def test_no_eligible_firing_alert_means_no_proposal(engine: AsyncEngine) -> None:
    await seed(engine)
    await playbooks(engine)
    # cleanup_old_logs applies to role web only; db-01 is role db
    h = await propose(engine, playbook_key="cleanup_old_logs", hostname="db-01")
    assert h["natija"] == "taklif yaratilmadi"
    assert await proposal_rows(engine) == []


async def test_statistical_alert_never_gets_a_destructive_proposal(engine: AsyncEngine) -> None:
    s = await seed(engine)
    await playbooks(engine)
    async with engine.begin() as conn:
        await conn.execute(
            text("UPDATE alerts SET detector = 'adaptive' WHERE id = :a"), {"a": s.alert_cpu}
        )
    assert (await propose(engine))["natija"] == "taklif yaratilmadi"


async def test_l3_proposal_accept_goes_to_pending_approval_without_shortcut(
    engine: AsyncEngine,
) -> None:
    s = await seed(engine)
    await playbooks(engine)
    h = await propose(engine)
    assert h["natija"].startswith("taklif yaratildi") and h["xavf"] == "L3"
    (p,) = await proposal_rows(engine)
    assert p.status == "pending" and p.alert_id == s.alert_cpu
    assert p.expires_at == NOW + timedelta(minutes=30)
    assert await actions_count(engine) == 0  # a proposal creates NO action
    assert "assistant.proposal.created" in await audit_actions(engine, p.id)

    res = await proposals.accept(engine, settings_for(), T1, p.id, OPERATOR)
    assert (res.outcome, res.action_status, res.risk_level) == ("created", "pending_approval", "L3")
    async with engine.connect() as conn:
        act = (
            await conn.execute(
                text("SELECT risk_level, status, alert_id FROM actions WHERE id = :i"),
                {"i": res.action_id},
            )
        ).one()
    assert (act.risk_level, act.status, act.alert_id) == ("L3", "pending_approval", s.alert_cpu)
    (p,) = await proposal_rows(engine)
    assert (p.status, p.outcome, p.action_id, p.decided_by) == (
        "accepted",
        "created",
        res.action_id,
        "op-test",
    )
    assert "assistant.proposal.accepted" in await audit_actions(engine, p.id)
    # No shortcut: the action is in the responder's normal L3 state (dry run first, approval only
    # through decide() afterwards, as covered by test_responder.py); approving now is refused.
    async with engine.connect() as conn:
        phase = await conn.scalar(
            text("SELECT phase FROM actions WHERE id = :i"), {"i": res.action_id}
        )
        cmds = (
            (
                await conn.execute(
                    text("SELECT dry_run FROM commands WHERE action_id = :i"), {"i": res.action_id}
                )
            )
            .scalars()
            .all()
        )
    assert phase == "dry_run" and cmds == [True]
    assert res.action_id is not None
    async with engine.begin() as conn:
        d = await decide(
            conn,
            settings_for(),
            T1,
            res.action_id,
            approve=True,
            actor_type="user",
            actor_id="op-test",
        )
    assert not d.ok


async def test_accept_reports_the_action_the_responder_already_created(engine: AsyncEngine) -> None:
    await seed(engine)
    await playbooks(engine)
    await propose(engine)
    tick = await match_alerts(engine, settings_for(), T1)  # the responder got there first
    assert tick.created == 1
    async with engine.connect() as conn:
        existing = await conn.scalar(text("SELECT id FROM actions"))
    (p,) = await proposal_rows(engine)
    res = await proposals.accept(engine, settings_for(), T1, p.id, OPERATOR)
    assert (res.outcome, res.action_id) == ("already_exists", existing)
    assert await actions_count(engine) == 1  # no second action, never a bypass


async def test_accept_runs_the_skip_checks(engine: AsyncEngine) -> None:
    await seed(engine)
    await playbooks(engine)
    await propose(engine)
    (p,) = await proposal_rows(engine)
    res = await proposals.accept(
        engine, settings_for(autoremediation_enabled=False), T1, p.id, ADMIN_CLI
    )
    assert res.outcome == "kill_switch" and res.action_status == "skipped"


async def test_viewer_cannot_accept_and_decisions_are_final(engine: AsyncEngine) -> None:
    await seed(engine)
    await playbooks(engine)
    await propose(engine)
    (p,) = await proposal_rows(engine)
    with pytest.raises(ProposalError) as e:
        await proposals.accept(engine, settings_for(), T1, p.id, VIEWER)
    assert e.value.status == 403
    await proposals.reject(engine, T1, p.id, OPERATOR)
    for fn in (
        proposals.accept(engine, settings_for(), T1, p.id, OPERATOR),
        proposals.reject(engine, T1, p.id, OPERATOR),
    ):
        with pytest.raises(ProposalError) as e:
            await fn
        assert e.value.status == 409
    assert "assistant.proposal.rejected" in await audit_actions(engine, p.id)
    assert await actions_count(engine) == 0


async def test_proposal_expires_after_30_minutes(engine: AsyncEngine) -> None:
    await seed(engine)
    await playbooks(engine)
    await propose(engine)
    (p,) = await proposal_rows(engine)
    with pytest.raises(ProposalError) as e:
        await proposals.accept(engine, settings_for(), NOW + timedelta(minutes=31), p.id, OPERATOR)
    assert e.value.status == 409
    (p,) = await proposal_rows(engine)
    assert p.status == "expired"
    assert "assistant.proposal.expired" in await audit_actions(engine, p.id)


async def test_alert_gone_before_accept(engine: AsyncEngine) -> None:
    s = await seed(engine)
    await playbooks(engine)
    await propose(engine)
    await resolve_alert(engine, s.alert_cpu)
    (p,) = await proposal_rows(engine)
    with pytest.raises(ProposalError, match="alert") as e:
        await proposals.accept(engine, settings_for(), T1, p.id, OPERATOR)
    assert e.value.status == 409
    assert (await proposal_rows(engine))[0].status == "pending"
    assert await actions_count(engine) == 0
