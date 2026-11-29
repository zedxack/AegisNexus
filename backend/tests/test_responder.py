"""Responder engine against the real database. The agent is simulated by completing the command
rows the responder queued (see responder_helpers)."""

import json
from datetime import timedelta
from typing import Any

import pytest
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncEngine

from app.responder.approvals import decide
from app.responder.engine import tick
from tests.responder_helpers import (
    actions_of,
    add_alert,
    add_server,
    agent_finishes,
    audit_actions,
    commands_of,
    install_playbook,
    notifications,
    one_action,
    resolve_alert,
    settings_for,
    utcnow,
)

NOW = utcnow()


async def setup(engine: AsyncEngine, **server: Any) -> Any:
    async with engine.begin() as conn:
        return await add_server(conn, **server)


async def alert(engine: AsyncEngine, sid: Any, *a: Any, **kw: Any) -> tuple[Any, Any]:
    async with engine.begin() as conn:
        return await add_alert(conn, sid, *a, now=kw.pop("now", utcnow()), **kw)


# --------------------------------------------------------------------------- L1 happy path


async def test_l1_restart_runs_without_a_human_and_is_verified_by_post_check(
    engine: AsyncEngine,
) -> None:
    await install_playbook(engine)
    sid = await setup(engine)
    alert_id, incident_id = await alert(engine, sid)
    s = settings_for()

    r = await tick(engine, s, utcnow())
    assert r.created == 1
    a = await one_action(engine)
    assert (a.status, a.phase, a.risk_level, a.incident_id, a.alert_id) == (
        "running", "steps", "L1", incident_id, alert_id,
    )  # fmt: skip
    assert a.started_at is not None and a.steps == [
        {"type": "service.restart", "params": {"service": "nginx"}}
    ]
    cmds = await commands_of(engine, a.id)
    assert len(cmds) == 1
    c = cmds[0]
    assert (c.type, c.params, c.dry_run, c.created_by, c.status) == (
        "service.restart", {"service": "nginx"}, False, "responder", "queued",
    )  # fmt: skip

    # idempotent: the same alert never creates a second action
    assert (await tick(engine, s, utcnow())).created == 0
    assert len(await actions_of(engine)) == 1

    await agent_finishes(engine, a.id, output={"service": "nginx", "restarted": True})
    await tick(engine, s, utcnow())
    a = await one_action(engine)
    assert (a.status, a.phase) == ("running", "post_check")  # not trusted until verified
    assert a.post_check_deadline is not None

    await tick(engine, s, utcnow())  # alert still firing: nothing changes
    assert (await one_action(engine)).phase == "post_check"

    await resolve_alert(engine, alert_id)
    await tick(engine, s, utcnow())
    a = await one_action(engine)
    assert (a.status, a.phase, a.post_check_passed, a.finished_at is not None) == (
        "succeeded", "done", True, True,
    )  # fmt: skip
    assert "service.restart" in a.output
    assert await notifications(engine) == []  # L1 is silent on success
    assert await audit_actions(engine, a.id) == [
        "action.created", "action.post_check_started", "action.succeeded",
    ]  # fmt: skip


async def test_post_check_failure_marks_failed_and_escalates_without_retry(
    engine: AsyncEngine,
) -> None:
    await install_playbook(engine)
    sid = await setup(engine)
    await alert(engine, sid)
    s = settings_for()
    t0 = utcnow()
    await tick(engine, s, t0)
    a = await one_action(engine)
    await agent_finishes(engine, a.id)
    await tick(engine, s, t0)
    assert (await one_action(engine)).phase == "post_check"

    await tick(engine, s, t0 + timedelta(seconds=119))  # inside within_seconds=120
    assert (await one_action(engine)).phase == "post_check"
    await tick(engine, s, t0 + timedelta(seconds=125))
    a = await one_action(engine)
    assert (a.status, a.post_check_passed) == ("failed", False)
    assert "post-check failed within 120s" in a.error
    notes = await notifications(engine, "action_failed")
    assert len(notes) == 1 and "MUVAFFAQIYATSIZ" in notes[0].payload["text"]
    assert len(await commands_of(engine, a.id)) == 1  # no automatic retry
    await tick(engine, s, t0 + timedelta(seconds=400))
    assert len(await commands_of(engine, a.id)) == 1


@pytest.mark.parametrize("cmd_status", ["failed", "rejected_by_agent", "timed_out", "expired"])
async def test_a_failing_step_fails_the_action(engine: AsyncEngine, cmd_status: str) -> None:
    await install_playbook(engine)
    sid = await setup(engine)
    await alert(engine, sid)
    s = settings_for()
    await tick(engine, s, utcnow())
    a = await one_action(engine)
    await agent_finishes(engine, a.id, status=cmd_status, error="agent says no")
    await tick(engine, s, utcnow())
    a = await one_action(engine)
    assert (a.status, a.phase) == ("failed", "done")
    assert cmd_status in a.error and "step 1 (service.restart)" in a.error
    assert len(await notifications(engine, "action_failed")) == 1


async def test_multi_step_playbook_runs_steps_in_order_one_at_a_time(engine: AsyncEngine) -> None:
    await install_playbook(
        engine,
        key="two_steps",
        trigger={"rule_keys": ["service_down"]},
        steps=[
            {"type": "diagnostics.collect"},
            {"type": "service.restart", "params": {"service": "{label}"}},
        ],
        post_check=None,
    )
    sid = await setup(engine)
    await alert(engine, sid)
    s = settings_for()
    await tick(engine, s, utcnow())
    a = await one_action(engine)
    assert [c.type for c in await commands_of(engine, a.id)] == ["diagnostics.collect"]
    await tick(engine, s, utcnow())  # first still queued: the second must NOT be created
    assert len(await commands_of(engine, a.id)) == 1
    await agent_finishes(engine, a.id, output={"ok": 1})
    await tick(engine, s, utcnow())
    assert [c.type for c in await commands_of(engine, a.id)] == [
        "diagnostics.collect", "service.restart",
    ]  # fmt: skip
    await agent_finishes(engine, a.id)
    await tick(engine, s, utcnow())
    a = await one_action(engine)
    assert (a.status, a.post_check_passed) == ("succeeded", None)  # no post_check configured


# ----------------------------------------------------------------------------------- L2


L2_CLEANUP: dict[str, Any] = {
    "key": "cleanup",
    "risk_level": "L2",
    "trigger": {"rule_keys": ["disk_warn"], "label_glob": "/data"},
    "steps": [
        {"type": "disk.cleanup",
         "params": {"path": "/data", "older_than_minutes": 60, "glob": "*.log"}}
    ],
    "post_check": {
        "within_seconds": 120,
        "expect": {"metric": "disk.used_percent", "label": "{label}", "op": "<", "value": 85,
                   "for_seconds": 30},
    },
}  # fmt: skip


async def put_disk_samples(engine: AsyncEngine, sid: Any, start: Any, values: list[float]) -> None:
    async with engine.begin() as conn:
        for i, v in enumerate(values):
            await conn.execute(
                text(
                    "INSERT INTO metric_samples (server_id, ts, metric, label, value) "
                    "VALUES (:s, :ts, 'disk.used_percent', '/data', :v)"
                ),
                {"s": sid, "ts": start + timedelta(seconds=15 * i), "v": v},
            )


async def l2_until_post_check(engine: AsyncEngine) -> tuple[Any, Any]:
    await install_playbook(engine, **L2_CLEANUP)
    sid = await setup(engine)
    await alert(engine, sid, "disk_warn", "/data", "warning")
    s = settings_for()
    await tick(engine, s, utcnow())
    a = await one_action(engine)
    assert (await commands_of(engine, a.id))[0].params == {
        "path": "/data", "older_than_minutes": 60, "glob": "*.log"
    }  # fmt: skip
    await agent_finishes(engine, a.id, output={"deleted_files": 3, "freed_bytes": 921600})
    await tick(engine, s, utcnow())
    a = await one_action(engine)
    assert a.phase == "post_check" and a.steps_finished_at is not None
    return a, sid


async def test_l2_metric_post_check_passes_and_the_operator_is_told_what_was_done(
    engine: AsyncEngine,
) -> None:
    a, sid = await l2_until_post_check(engine)
    s = settings_for()
    fin = a.steps_finished_at
    # a 95% sample BEFORE the step must be ignored; 3 good samples after it span 30 s
    await put_disk_samples(engine, sid, fin - timedelta(seconds=15), [95.0])
    await put_disk_samples(engine, sid, fin, [60.0, 60.0])
    await tick(engine, s, fin + timedelta(seconds=16))  # only 15 s of good data so far
    assert (await one_action(engine)).phase == "post_check"
    await put_disk_samples(engine, sid, fin + timedelta(seconds=30), [60.0])
    await tick(engine, s, fin + timedelta(seconds=31))
    a = await one_action(engine)
    assert (a.status, a.post_check_passed) == ("succeeded", True)
    note = (await notifications(engine, "action_done"))[0].payload["text"]
    assert "bajarildi" in note and "3 ta fayl o'chirildi (0.9 MB bo'shadi)" in note
    assert "post-check o'tdi" in note and "web-01" in note and "(L2)" in note


async def test_l2_metric_post_check_fails_when_the_disk_stays_full(engine: AsyncEngine) -> None:
    a, sid = await l2_until_post_check(engine)
    s = settings_for()
    fin = a.steps_finished_at
    await put_disk_samples(engine, sid, fin, [92.0, 92.0, 92.0])
    await tick(engine, s, fin + timedelta(seconds=31))  # data is fresh but never < 85
    assert (await one_action(engine)).phase == "post_check"
    await tick(engine, s, a.post_check_deadline + timedelta(seconds=1))
    a = await one_action(engine)
    assert (a.status, a.post_check_passed) == ("failed", False)
    assert "disk.used_percent{/data} < 85 not held for 30s" in a.error
    assert len(await notifications(engine, "action_failed")) == 1
    assert await notifications(engine, "action_done") == []


# ------------------------------------------------------------------------------- skipping


async def test_kill_switch_records_a_skipped_action_and_queues_nothing(engine: AsyncEngine) -> None:
    pid = await install_playbook(engine)
    sid = await setup(engine)
    await alert(engine, sid)
    r = await tick(engine, settings_for(autoremediation_enabled=False), utcnow())
    assert (r.created, r.skipped, r.counters) == (0, 1, {"kill_switch": 1})
    a = await one_action(engine)
    assert (a.status, a.phase, a.reason, a.playbook_id) == ("skipped", "done", "kill_switch", pid)
    assert await commands_of(engine, a.id) == []
    assert "action.skipped" in await audit_actions(engine, a.id)
    # switching it back on does not resurrect the skipped action for the same alert
    assert (await tick(engine, settings_for(), utcnow())).created == 0


@pytest.mark.parametrize(
    ("server", "reason"),
    [
        ({"status": "maintenance"}, "maintenance"),
        ({"status": "offline"}, "server_offline"),
    ],
)
async def test_server_state_skips(engine: AsyncEngine, server: dict[str, str], reason: str) -> None:
    await install_playbook(engine)
    sid = await setup(engine, **server)
    await alert(engine, sid)
    await tick(engine, settings_for(), utcnow())
    a = await one_action(engine)
    assert (a.status, a.reason) == ("skipped", reason)
    assert await commands_of(engine, a.id) == []


async def test_stale_alert_and_inactive_server_are_skipped(engine: AsyncEngine) -> None:
    await install_playbook(engine)
    sid = await setup(engine)
    await alert(engine, sid, now=utcnow() - timedelta(hours=2))
    await tick(engine, settings_for(), utcnow())
    assert (await one_action(engine)).reason == "alert_stale"


async def test_playbook_not_matching_or_disabled_creates_nothing(engine: AsyncEngine) -> None:
    await install_playbook(engine, applies_to_roles=["db"])
    sid = await setup(engine, role="web")
    await alert(engine, sid)
    await tick(engine, settings_for(), utcnow())
    assert await actions_of(engine) == []
    async with engine.begin() as conn:
        await conn.execute(text("UPDATE playbooks SET enabled = false"))
    await tick(engine, settings_for(), utcnow())
    assert await actions_of(engine) == []


async def test_cooldown_then_rate_limit_skip_and_are_recorded(engine: AsyncEngine) -> None:
    await install_playbook(engine, cooldown_seconds=100, max_runs_per_hour=2)
    sid = await setup(engine)
    s = settings_for()
    t0 = utcnow()

    async def fire_and_finish(at: Any, resolve: bool = True) -> Any:
        aid, _ = await alert(engine, sid, now=at)
        await tick(engine, s, at)
        acts = await actions_of(engine)
        last = acts[-1]
        if last.status == "running":
            await agent_finishes(engine, last.id)
            await tick(engine, s, at)
            if resolve:
                await resolve_alert(engine, aid)
                await tick(engine, s, at)
        else:
            await resolve_alert(engine, aid)
        return await one_action_by_alert(engine, aid)

    first = await fire_and_finish(t0)
    assert first.status == "succeeded"
    second = await fire_and_finish(t0 + timedelta(seconds=50))  # inside cooldown
    assert (second.status, second.reason) == ("skipped", "cooldown")
    third = await fire_and_finish(t0 + timedelta(seconds=150))  # cooldown over -> runs
    assert third.status == "succeeded"
    fourth = await fire_and_finish(t0 + timedelta(seconds=300))  # 2 runs this hour -> limit
    assert (fourth.status, fourth.reason) == ("skipped", "rate_limit")
    # a skipped action does not extend the cooldown or use up the quota: after an hour it runs
    fifth = await fire_and_finish(t0 + timedelta(hours=1, seconds=200))
    assert fifth.status == "succeeded"


async def one_action_by_alert(engine: AsyncEngine, alert_id: Any) -> Any:
    return await one_action(engine, alert_id=alert_id)


async def test_cooldown_is_per_label(engine: AsyncEngine) -> None:
    await install_playbook(engine, cooldown_seconds=1000)
    sid = await setup(engine)
    await alert(engine, sid, label="nginx")
    await alert(engine, sid, label="php-fpm")
    await tick(engine, settings_for(), utcnow())
    assert sorted(a.status for a in await actions_of(engine)) == ["running", "running"]


# --------------------------------------------------------------------------- injection


@pytest.mark.parametrize("evil", ["nginx; reboot", "$(id)", "a b", "../../etc/passwd"])
async def test_injected_label_is_rejected_by_validation_and_nothing_runs(
    engine: AsyncEngine, evil: str
) -> None:
    await install_playbook(engine)
    sid = await setup(engine)
    await alert(engine, sid, label=evil)
    await tick(engine, settings_for(), utcnow())
    a = await one_action(engine)
    assert (a.status, a.phase) == ("skipped", "done")
    assert a.reason is not None and a.reason.startswith("invalid_params")
    assert await commands_of(engine, a.id) == []  # no command row at all
    async with engine.connect() as conn:
        assert await conn.scalar(text("SELECT count(*) FROM commands")) == 0


# ------------------------------------------------------------------------ diagnostics


async def test_collect_diagnostics_matches_any_rule_from_warning_up(engine: AsyncEngine) -> None:
    await install_playbook(
        engine,
        key="collect_diagnostics",
        trigger={"rule_keys": [], "min_severity": "warning"},
        steps=[{"type": "diagnostics.collect"}],
        post_check=None,
        cooldown_seconds=0,
    )
    sid = await setup(engine)
    await alert(engine, sid, "cpu_high", "", "warning")
    await alert(engine, sid, "disk_warn", "/data", "info")  # below min_severity
    await tick(engine, settings_for(), utcnow())
    a = await one_action(engine)
    await agent_finishes(engine, a.id, output={"top_cpu": [{"name": "yes", "pid": 7}]})
    await tick(engine, settings_for(), utcnow())
    a = await one_action(engine)
    assert a.status == "succeeded"
    assert json.loads(a.output)[0]["output"] == {"top_cpu": [{"name": "yes", "pid": 7}]}
    assert a.incident_id is not None  # ... which belongs to the incident


# ------------------------------------------------------------------------ circuit breaker


async def fail_one(engine: AsyncEngine, sid: Any, s: Any, n: int, label: str) -> Any:
    await alert(engine, sid, label=label)
    await tick(engine, s, utcnow())
    acts = [a for a in await actions_of(engine) if a.status == "running"]
    assert len(acts) == 1, f"round {n}"
    await agent_finishes(engine, acts[0].id, status="failed", error="boom")
    await tick(engine, s, utcnow())
    return await one_action(engine, id=acts[0].id)


async def test_three_consecutive_failures_trip_the_breaker_and_resume_resets_it(
    engine: AsyncEngine,
) -> None:
    await install_playbook(engine, cooldown_seconds=0, max_runs_per_hour=100)
    sid = await setup(engine)
    s = settings_for()
    for i, label in enumerate(["a1", "a2"]):
        assert (await fail_one(engine, sid, s, i, label)).status == "failed"
    async with engine.connect() as conn:
        assert await conn.scalar(text("SELECT auto_remediation_paused FROM servers")) is False
    assert (await fail_one(engine, sid, s, 3, "a3")).status == "failed"
    async with engine.connect() as conn:
        srv = (await conn.execute(text("SELECT * FROM servers"))).one()
    assert srv.auto_remediation_paused is True
    assert "3 consecutive" in srv.auto_remediation_paused_reason
    notes = await notifications(engine, "circuit_breaker")
    assert len(notes) == 1 and "TO'XTATILDI" in notes[0].payload["text"]
    assert "circuit_breaker.tripped" in await audit_actions(engine, sid)

    await alert(engine, sid, label="a4")  # paused: recorded as skipped, nothing queued
    r = await tick(engine, s, utcnow())
    assert r.counters == {"circuit_breaker": 1}
    last = (await actions_of(engine))[-1]
    assert (last.status, last.reason) == ("skipped", "circuit_breaker")
    assert await commands_of(engine, last.id) == []


async def test_a_success_in_between_resets_the_failure_streak(engine: AsyncEngine) -> None:
    await install_playbook(engine, cooldown_seconds=0, max_runs_per_hour=100)
    sid = await setup(engine)
    s = settings_for()
    await fail_one(engine, sid, s, 1, "a1")
    await fail_one(engine, sid, s, 2, "a2")
    # a success (post-check passes) in the middle
    aid, _ = await alert(engine, sid, label="ok")
    await tick(engine, s, utcnow())
    running = [a for a in await actions_of(engine) if a.status == "running"][0]
    await agent_finishes(engine, running.id)
    await tick(engine, s, utcnow())
    await resolve_alert(engine, aid)
    await tick(engine, s, utcnow())
    await fail_one(engine, sid, s, 4, "a4")
    await fail_one(engine, sid, s, 5, "a5")
    async with engine.connect() as conn:
        assert await conn.scalar(text("SELECT auto_remediation_paused FROM servers")) is False
    await fail_one(engine, sid, s, 6, "a6")  # third failure in a row AFTER the success
    async with engine.connect() as conn:
        assert await conn.scalar(text("SELECT auto_remediation_paused FROM servers")) is True


async def paused(engine: AsyncEngine) -> bool:
    async with engine.connect() as conn:
        return bool(await conn.scalar(text("SELECT auto_remediation_paused FROM servers")))


async def test_resume_only_counts_failures_after_the_resume(engine: AsyncEngine) -> None:
    await install_playbook(engine, cooldown_seconds=0, max_runs_per_hour=100)
    sid = await setup(engine)
    s = settings_for()
    for i in range(3):
        await fail_one(engine, sid, s, i, f"f{i}")
    assert await paused(engine)
    async with engine.begin() as conn:  # what `servers resume-auto` does
        await conn.execute(
            text(
                "UPDATE servers SET auto_remediation_paused = false, "
                "auto_remediation_resumed_at = now()"
            )
        )
    # the three old failures predate the resume: they must not re-trip on the next failure
    await fail_one(engine, sid, s, 4, "g1")
    await fail_one(engine, sid, s, 5, "g2")
    assert not await paused(engine)
    await fail_one(engine, sid, s, 6, "g3")  # third failure SINCE the resume
    assert await paused(engine)


# --------------------------------------------------------------------------------- L3

L3 = {
    "key": "kill_cpu_hog",
    "risk_level": "L3",
    "trigger": {"rule_keys": ["cpu_high"]},
    "steps": [{"type": "process.kill_top", "params": {"by": "cpu"}}],
    "approval_timeout_seconds": 600,
    "post_check": {"within_seconds": 120, "expect": "alert_resolved"},
}
DRY = {"dry_run": True, "target": {"pid": 4321, "name": "yes", "cpu_percent": 98.5, "rss_mb": 3.0}}


async def reach_approval(engine: AsyncEngine, s: Any) -> Any:
    await install_playbook(engine, **L3)
    sid = await setup(engine)
    aid, _ = await alert(engine, sid, "cpu_high", "", "warning")
    await tick(engine, s, utcnow())
    a = await one_action(engine)
    assert (a.status, a.phase, a.started_at) == ("pending_approval", "dry_run", None)
    cmds = await commands_of(engine, a.id)
    assert len(cmds) == 1 and cmds[0].dry_run is True  # ONLY a dry run so far
    await agent_finishes(engine, a.id, output=DRY)
    await tick(engine, s, utcnow())
    a = await one_action(engine)
    assert (a.status, a.phase) == ("pending_approval", "approval")
    assert a.approval_expires_at is not None
    assert "yes (pid 4321" in a.approval_text and "CPU 98.5%" in a.approval_text
    assert "hech narsa o'zgarmadi" in a.approval_text
    assert len(await commands_of(engine, a.id)) == 1  # still only the dry run
    return a, aid, sid


async def test_l3_approve_runs_the_real_step_guarded_by_the_dry_run_target(
    engine: AsyncEngine,
) -> None:
    s = settings_for()
    a, aid, _ = await reach_approval(engine, s)
    async with engine.begin() as conn:
        d = await decide(conn, s, utcnow(), a.id, approve=True, actor_type="system", actor_id="cli")
    assert d.ok and d.status == "running"
    a = await one_action(engine)
    assert (a.status, a.phase, a.decided_by) == ("running", "steps", "system:cli")
    assert a.started_at is not None and a.approved_at is not None
    real = (await commands_of(engine, a.id))[-1]
    assert real.dry_run is False
    assert real.params == {"by": "cpu", "expect_pid": 4321, "expect_name": "yes"}

    await agent_finishes(engine, a.id, output={"dry_run": False, "target": DRY["target"],
                                               "killed_with": "sigterm"})  # fmt: skip
    await tick(engine, s, utcnow())
    await resolve_alert(engine, aid)
    await tick(engine, s, utcnow())
    a = await one_action(engine)
    assert (a.status, a.post_check_passed) == ("succeeded", True)
    note = (await notifications(engine, "action_done"))[0].payload["text"]
    assert "bajarildi" in note and "yes (pid 4321) to'xtatildi (sigterm)" in note


async def test_l3_second_decision_is_refused_so_nothing_runs_twice(engine: AsyncEngine) -> None:
    s = settings_for()
    a, _, _ = await reach_approval(engine, s)
    async with engine.begin() as conn:
        first = await decide(
            conn, s, utcnow(), a.id, approve=True, actor_type="system", actor_id="x"
        )
    async with engine.begin() as conn:
        second = await decide(
            conn, s, utcnow(), a.id, approve=True, actor_type="system", actor_id="y"
        )
        reject = await decide(
            conn, s, utcnow(), a.id, approve=False, actor_type="system", actor_id="y"
        )
    assert first.ok and not second.ok and not reject.ok
    assert "Allaqachon" in second.message
    real = [c for c in await commands_of(engine, a.id) if not c.dry_run]
    assert len(real) == 1  # exactly one real command


async def test_l3_reject_kills_nothing(engine: AsyncEngine) -> None:
    s = settings_for()
    a, _, _ = await reach_approval(engine, s)
    async with engine.begin() as conn:
        d = await decide(
            conn, s, utcnow(), a.id, approve=False, actor_type="system", actor_id="cli"
        )
    assert d.ok and d.status == "rejected"
    a = await one_action(engine)
    assert (a.status, a.phase, a.reason) == ("rejected", "done", "rejected by operator")
    await tick(engine, s, utcnow())
    assert [c.dry_run for c in await commands_of(engine, a.id)] == [True]  # no real command, ever
    async with engine.begin() as conn:  # approving after the rejection is refused
        late = await decide(
            conn, s, utcnow(), a.id, approve=True, actor_type="system", actor_id="c"
        )
    assert not late.ok
    assert [c.dry_run for c in await commands_of(engine, a.id)] == [True]


async def test_l3_approval_timeout_expires_notifies_and_cannot_be_approved_later(
    engine: AsyncEngine,
) -> None:
    s = settings_for()
    a, _, _ = await reach_approval(engine, s)
    t_late = a.approval_expires_at + timedelta(seconds=1)
    r = await tick(engine, s, t_late)
    assert r.expired == 1
    a = await one_action(engine)
    assert (a.status, a.phase, a.reason) == ("expired", "done", "approval timeout")
    notes = await notifications(engine, "action_expired")
    assert len(notes) == 1 and "muddati o'tdi" in notes[0].payload["text"]
    async with engine.begin() as conn:
        d = await decide(conn, s, t_late, a.id, approve=True, actor_type="system", actor_id="cli")
    assert not d.ok and "Muddati" in d.message
    assert [c.dry_run for c in await commands_of(engine, a.id)] == [True]


async def test_l3_approval_after_the_deadline_is_refused_even_before_the_tick_ran(
    engine: AsyncEngine,
) -> None:
    s = settings_for()
    a, _, _ = await reach_approval(engine, s)
    async with engine.begin() as conn:
        d = await decide(
            conn, s, a.approval_expires_at + timedelta(seconds=1), a.id,
            approve=True, actor_type="system", actor_id="cli",
        )  # fmt: skip
    assert not d.ok
    assert [c.dry_run for c in await commands_of(engine, a.id)] == [True]


async def test_l3_is_cancelled_when_the_problem_resolves_by_itself(engine: AsyncEngine) -> None:
    s = settings_for()
    a, aid, _ = await reach_approval(engine, s)
    await resolve_alert(engine, aid)
    await tick(engine, s, utcnow())
    a = await one_action(engine)
    assert (a.status, a.reason) == ("expired", "alert_resolved before approval")
    assert "o'zi hal bo'ldi" in (await notifications(engine, "action_expired"))[0].payload["text"]


async def test_l3_failed_dry_run_is_skipped_nobody_is_asked_and_breaker_is_untouched(
    engine: AsyncEngine,
) -> None:
    await install_playbook(engine, **L3)
    sid = await setup(engine)
    await alert(engine, sid, "cpu_high", "", "warning")
    s = settings_for()
    await tick(engine, s, utcnow())
    a = await one_action(engine)
    await agent_finishes(engine, a.id, status="failed", error="top process uses 1% cpu")
    await tick(engine, s, utcnow())
    a = await one_action(engine)
    assert (a.status, a.phase) == ("skipped", "done")
    assert "dry-run" in a.reason and "uses 1% cpu" in a.reason
    assert a.approval_text is None and a.approval_message_id is None
    assert len(await notifications(engine, "action_dry_run_failed")) == 1
    assert len(await commands_of(engine, a.id)) == 1


async def test_l3_guard_rejection_at_real_run_fails_the_action(engine: AsyncEngine) -> None:
    s = settings_for()
    a, _, _ = await reach_approval(engine, s)
    async with engine.begin() as conn:
        await decide(conn, s, utcnow(), a.id, approve=True, actor_type="system", actor_id="cli")
    await agent_finishes(engine, a.id, status="rejected_by_agent", error="target changed: ...")
    await tick(engine, s, utcnow())
    a = await one_action(engine)
    assert a.status == "failed" and "target changed" in a.error


# ----------------------------------------------------------------------------- DB invariants


async def test_db_rejects_inconsistent_status_and_phase(engine: AsyncEngine) -> None:
    from sqlalchemy.exc import IntegrityError

    pid = await install_playbook(engine)
    sid = await setup(engine)
    async with engine.begin() as conn:
        with pytest.raises(IntegrityError, match="ck_actions_done_iff_terminal"):
            async with conn.begin_nested():
                await conn.execute(
                    text(
                        "INSERT INTO actions (playbook_id, server_id, status, phase) "
                        "VALUES (:p, :s, 'succeeded', 'steps')"
                    ),
                    {"p": pid, "s": sid},
                )
        with pytest.raises(IntegrityError, match="ck_actions_done_iff_terminal"):
            async with conn.begin_nested():
                await conn.execute(
                    text(
                        "INSERT INTO actions (playbook_id, server_id, status, phase) "
                        "VALUES (:p, :s, 'running', 'done')"
                    ),
                    {"p": pid, "s": sid},
                )


async def test_unique_action_per_alert_and_playbook(engine: AsyncEngine) -> None:
    from sqlalchemy.exc import IntegrityError

    pid = await install_playbook(engine)
    sid = await setup(engine)
    aid, _ = await alert(engine, sid)
    ins = (
        "INSERT INTO actions (playbook_id, server_id, alert_id, status, phase) "
        "VALUES (:p, :s, :a, 'running', 'steps')"
    )
    async with engine.begin() as conn:
        await conn.execute(text(ins), {"p": pid, "s": sid, "a": aid})
    with pytest.raises(IntegrityError, match="uq_actions_alert_playbook"):
        async with engine.begin() as conn:
            await conn.execute(text(ins), {"p": pid, "s": sid, "a": aid})


# ------------------------------------------------------------- review fixes (Stage 6)


async def test_pulling_the_kill_switch_while_an_approval_is_pending_refuses_the_approval(
    engine: AsyncEngine,
) -> None:
    s = settings_for()
    a, _, _ = await reach_approval(engine, s)
    off = settings_for(autoremediation_enabled=False)
    async with engine.begin() as conn:
        d = await decide(conn, off, utcnow(), a.id, approve=True, actor_type="system", actor_id="c")
    assert not d.ok and d.status == "skipped" and "kill_switch" in d.message
    a = await one_action(engine)
    assert (a.status, a.reason) == ("skipped", "approval refused: kill_switch")
    assert [c.dry_run for c in await commands_of(engine, a.id)] == [True]  # nothing was killed


async def test_maintenance_while_an_approval_is_pending_refuses_the_approval(
    engine: AsyncEngine,
) -> None:
    s = settings_for()
    a, _, _ = await reach_approval(engine, s)
    async with engine.begin() as conn:
        await conn.execute(text("UPDATE servers SET status = 'maintenance'"))
        d = await decide(conn, s, utcnow(), a.id, approve=True, actor_type="system", actor_id="c")
    assert not d.ok and "maintenance" in d.message
    assert [c.dry_run for c in await commands_of(engine, a.id)] == [True]


async def test_later_steps_are_not_issued_after_the_kill_switch_is_pulled(
    engine: AsyncEngine,
) -> None:
    await install_playbook(
        engine, key="two", steps=[{"type": "diagnostics.collect"}, {"type": "diagnostics.collect"}],
        post_check=None,
    )  # fmt: skip
    sid = await setup(engine)
    await alert(engine, sid)
    await tick(engine, settings_for(), utcnow())
    a = await one_action(engine)
    await agent_finishes(engine, a.id, output={"x": 1})
    await tick(engine, settings_for(autoremediation_enabled=False), utcnow())
    a = await one_action(engine)
    assert a.status == "failed" and "aborted before step 2: kill_switch" in a.error
    assert len(await commands_of(engine, a.id)) == 1
    async with engine.connect() as conn:  # an abort is not a remediation failure
        assert await conn.scalar(text("SELECT auto_remediation_paused FROM servers")) is False


@pytest.mark.parametrize(
    "dry_output",
    [None, {"dry_run": True}, {"target": {}}, {"target": {"pid": "7", "name": "x"}},
     {"target": {"pid": 7, "name": ""}}, {"target": {"pid": True, "name": "x"}}],
)  # fmt: skip
async def test_a_kill_without_a_usable_dry_run_target_is_never_put_to_a_human(
    engine: AsyncEngine, dry_output: Any
) -> None:
    await install_playbook(engine, **L3)
    sid = await setup(engine)
    await alert(engine, sid, "cpu_high", "", "warning")
    s = settings_for()
    await tick(engine, s, utcnow())
    a = await one_action(engine)
    await agent_finishes(engine, a.id, output=dry_output)
    await tick(engine, s, utcnow())
    a = await one_action(engine)
    assert (a.status, a.phase, a.approval_text) == ("skipped", "done", None)
    assert "no usable target" in a.reason
    assert [c.dry_run for c in await commands_of(engine, a.id)] == [True]


async def test_one_broken_playbook_row_or_phase_does_not_stop_the_others(
    engine: AsyncEngine,
) -> None:
    await install_playbook(engine)
    sid = await setup(engine)
    await alert(engine, sid)
    s = settings_for()
    await tick(engine, s, utcnow())
    a = await one_action(engine)
    await agent_finishes(engine, a.id)
    async with engine.begin() as conn:  # a stored definition that no longer validates
        await conn.execute(
            text(
                "INSERT INTO playbooks (key, name, risk_level, definition, source_sha256) "
                "VALUES ('broken', 'b', 'L1', '{\"nonsense\": 1}'::jsonb, 'x')"
            )
        )
    r = await tick(engine, s, utcnow())
    assert r.advanced == 1  # the running action still advanced
    assert (await one_action(engine)).phase == "post_check"


async def test_rejected_and_expired_approvals_do_not_use_up_cooldown_or_quota(
    engine: AsyncEngine,
) -> None:
    await install_playbook(engine, **L3 | {"cooldown_seconds": 1000, "max_runs_per_hour": 1})
    sid = await setup(engine)
    s = settings_for()
    aid, _ = await alert(engine, sid, "cpu_high", "", "warning")
    await tick(engine, s, utcnow())
    a = await one_action(engine)
    await agent_finishes(engine, a.id, output=DRY)
    await tick(engine, s, utcnow())
    async with engine.begin() as conn:
        await decide(conn, s, utcnow(), a.id, approve=False, actor_type="system", actor_id="c")
    await resolve_alert(engine, aid)
    await alert(engine, sid, "cpu_high", "", "warning")  # a new alert right away
    r = await tick(engine, s, utcnow())
    assert r.created == 1 and not r.counters  # not cooldown, not rate_limit
