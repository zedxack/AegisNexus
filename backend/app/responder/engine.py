"""Responder engine (ADR 0006): alerts -> actions -> commands -> post-check, as a persistent
state machine in the `actions` table. Every function takes the clock (`now`) explicitly, so tests
drive time; every state change is one short transaction and writes `audit_logs`.

    L1/L2:  running(phase steps) -> [post_check] -> succeeded | failed
    L3:     pending_approval(phase dry_run) -> pending_approval(phase approval)
                -> running(steps) -> [post_check] -> succeeded | failed
                -> rejected | expired            (human said no / nobody answered in time)
            a failed dry-run is `skipped` (nothing was executed, nobody was asked)
    any:    skipped (kill switch, maintenance, cooldown, rate limit, circuit breaker, ...)
"""

import json
import logging
from dataclasses import dataclass, field
from datetime import datetime, timedelta
from typing import Any
from uuid import UUID

from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncConnection, AsyncEngine

from app.analyzer.window import should_fire, trailing_run
from app.core.config import Settings
from app.responder import messages
from app.responder.playbooks import (
    STATISTICAL_DETECTORS,
    DbPlaybook,
    MetricExpect,
    enabled_playbooks,
)
from app.services.command_types import CommandValidationError
from app.services.commands import ServerNotFoundError, create_command, truncate_utf8
from app.services.runtime import autoremediation_enabled

log = logging.getLogger("aegisnexus.responder")

TERMINAL_COMMAND = ("succeeded", "failed", "timed_out", "rejected_by_agent", "expired", "cancelled")
OUTPUT_LIMIT = 16384


@dataclass
class TickResult:
    created: int = 0
    skipped: int = 0
    advanced: int = 0
    expired: int = 0
    counters: dict[str, int] = field(default_factory=dict)

    def __bool__(self) -> bool:
        return bool(self.created or self.skipped or self.advanced or self.expired)


# ------------------------------------------------------------------------------ helpers


async def audit(
    conn: AsyncConnection,
    now: datetime,
    actor_type: str,
    actor_id: str,
    action: str,
    entity_id: object,
    details: dict[str, Any],
    entity_type: str = "action",
) -> None:
    await conn.execute(
        text(
            "INSERT INTO audit_logs (ts, actor_type, actor_id, action, entity_type, entity_id, "
            "details) VALUES (:ts, :at, :ai, :a, :et, :eid, CAST(:d AS jsonb))"
        ),
        {
            "ts": now,
            "at": actor_type,
            "ai": actor_id,
            "a": action,
            "et": entity_type,
            "eid": str(entity_id),
            "d": json.dumps(details, default=str),
        },
    )


async def enqueue_notification(
    conn: AsyncConnection,
    settings: Settings,
    now: datetime,
    kind: str,
    body: str,
    extra: dict[str, Any] | None = None,
) -> None:
    """Outbox row; the analyzer's notifier delivers it (retry + backoff, ADR 0004)."""
    await conn.execute(
        text(
            "INSERT INTO notifications (channel, recipient, kind, payload, status, "
            "next_attempt_at, created_at) VALUES ('telegram', :r, :k, CAST(:p AS jsonb), "
            "'pending', :now, :now)"
        ),
        {
            "r": settings.telegram_chat_id,
            "k": kind,
            "p": json.dumps({"text": body} | (extra or {})),
            "now": now,
        },
    )


async def issue_step(
    conn: AsyncConnection,
    settings: Settings,
    now: datetime,
    action_id: UUID,
    server_id: UUID,
    steps: list[dict[str, Any]],
    index: int,
    *,
    dry_run: bool,
) -> bool:
    """Queue the command of steps[index]. False (and the action is failed/skipped) when the
    registry rejects the parameters: nothing is queued then."""
    step = steps[index]
    hostname = await conn.scalar(
        text("SELECT hostname FROM servers WHERE id = :s"), {"s": server_id}
    )
    try:
        await create_command(
            conn,
            hostname=hostname,
            type_=step["type"],
            params=step["params"],
            dry_run=dry_run,
            created_by="responder",
            expires_in_seconds=settings.responder_command_expiry_seconds,
            action_id=action_id,
        )
    except (CommandValidationError, ServerNotFoundError) as e:
        await _finish(
            conn, settings, now, action_id,
            status="skipped" if dry_run else "failed",
            error=f"cannot queue step {index}: {e}",
            trip_breaker=False,
        )  # fmt: skip
        return False
    await conn.execute(
        text("UPDATE actions SET steps_issued = :n WHERE id = :id"),
        {"n": index + 1, "id": action_id},
    )
    return True


# ------------------------------------------------------------------------------ matching


@dataclass
class _AlertRow:
    id: UUID
    server_id: UUID
    rule_key: str
    detector: str
    label: str
    severity: str
    message: str
    started_at: datetime
    incident_id: UUID
    hostname: str
    role: str | None


async def firing_alerts(conn: AsyncConnection, server_id: UUID | None = None) -> list[_AlertRow]:
    """Firing alerts that belong to an incident (only those can be remediated), oldest first."""
    rows = await conn.execute(
        text(
            "SELECT a.id, a.server_id, a.rule_key, a.detector, a.label, a.severity, a.message, "
            "a.started_at, a.incident_id, s.hostname, s.role FROM alerts a "
            "JOIN servers s ON s.id = a.server_id "
            "WHERE a.state = 'firing' AND a.incident_id IS NOT NULL "
            "AND (CAST(:srv AS uuid) IS NULL OR a.server_id = CAST(:srv AS uuid)) "
            "ORDER BY a.started_at"
        ),
        {"srv": server_id},
    )
    return [_AlertRow(**dict(r._mapping)) for r in rows]


def playbook_eligible(alert: _AlertRow, pb: DbPlaybook) -> bool:
    """May this playbook act on this alert at all? The single place for these rules: the
    automatic matcher and an accepted assistant proposal (ADR 0011 s.5) both go through it."""
    p = pb.playbook
    if not p.trigger.matches(alert.rule_key, alert.label, alert.severity):
        return False
    # Statistical alerts may be false positives: read-only playbooks only (ADR 0008).
    if alert.detector in STATISTICAL_DETECTORS and not p.statistically_safe:
        return False
    return p.applies_to(alert.role)


async def match_alerts(engine: AsyncEngine, settings: Settings, now: datetime) -> TickResult:
    """Create an action (or a recorded `skipped` one) for every (firing alert, matching enabled
    playbook) that has none yet. Idempotent: unique index on (alert_id, playbook_id)."""
    result = TickResult()
    async with engine.connect() as conn:
        playbooks = await enabled_playbooks(conn)
        alerts = await firing_alerts(conn)
        have = {
            (r.alert_id, r.playbook_id)
            for r in await conn.execute(
                text("SELECT alert_id, playbook_id FROM actions WHERE alert_id IS NOT NULL")
            )
        }
        await conn.commit()
    for alert in alerts:
        for pb in playbooks:
            p = pb.playbook
            if (alert.id, pb.id) in have:
                continue
            if not playbook_eligible(alert, pb):
                continue
            try:
                async with engine.begin() as conn:
                    outcome = await _create_action(conn, settings, now, alert, pb)
            except Exception:
                log.exception("matching alert %s with playbook %s failed", alert.id, p.key)
                continue
            if outcome == "created":
                result.created += 1
            elif outcome is not None:
                result.skipped += 1
                result.counters[outcome] = result.counters.get(outcome, 0) + 1
    return result


async def watch_only_active(conn: AsyncConnection, server_id: UUID, now: datetime | None) -> bool:
    """An operator chose "watch only" (ADR 0010) on this server's open incident and it has not
    run out. `now=None` uses the database clock."""
    return bool(
        await conn.scalar(
            text(
                "SELECT EXISTS (SELECT 1 FROM incidents WHERE server_id = :s AND "
                "status IN ('open', 'acknowledged', 'mitigating') "
                "AND watch_until > COALESCE(CAST(:now AS timestamptz), now()))"
            ),
            {"s": server_id, "now": now},
        )
    )


async def blocked_reason(conn: AsyncConnection, settings: Settings, server_id: UUID) -> str | None:
    """Conditions that must stop an action EVEN AFTER it was created (kill switch pulled,
    server put into maintenance / deactivated / paused while an approval or a later step was
    pending). Checked again before every real step and before an approval is honoured."""
    if not await autoremediation_enabled(conn, settings):
        return "kill_switch"
    srv = (
        await conn.execute(
            text("SELECT status, is_active, auto_remediation_paused FROM servers WHERE id = :id"),
            {"id": server_id},
        )
    ).one()
    if not srv.is_active:
        return "server_inactive"
    if srv.status == "maintenance":
        return "maintenance"
    if srv.auto_remediation_paused:
        return "circuit_breaker"
    if await watch_only_active(conn, server_id, None):
        return "watch_only"
    return None


async def _skip_reason(
    conn: AsyncConnection, settings: Settings, now: datetime, alert: _AlertRow, pb: DbPlaybook
) -> str | None:
    """First reason (in a fixed order) why this playbook must not run now, or None."""
    p = pb.playbook
    srv = (
        await conn.execute(
            text(
                "SELECT status, is_active, auto_remediation_paused FROM servers "
                "WHERE id = :id FOR UPDATE"
            ),
            {"id": alert.server_id},
        )
    ).one()
    if not await autoremediation_enabled(conn, settings):
        return "kill_switch"
    if (now - alert.started_at).total_seconds() > settings.responder_alert_max_age_seconds:
        return "alert_stale"
    if not srv.is_active:
        return "server_inactive"
    if srv.status == "maintenance":
        return "maintenance"
    if srv.auto_remediation_paused:
        return "circuit_breaker"
    if srv.status == "offline":
        return "server_offline"  # no agent to deliver the command to
    if await watch_only_active(conn, alert.server_id, now):
        return "watch_only"
    last = await conn.scalar(
        text(
            "SELECT max(x.requested_at) FROM actions x JOIN alerts al ON al.id = x.alert_id "
            "WHERE x.playbook_id = :p AND x.server_id = :s AND al.label = :l "
            "AND x.status NOT IN ('skipped', 'rejected', 'expired')"
        ),
        {"p": pb.id, "s": alert.server_id, "l": alert.label},
    )
    if last is not None and (now - last).total_seconds() < p.cooldown_seconds:
        return "cooldown"
    runs = await conn.scalar(
        text(
            "SELECT count(*) FROM actions WHERE playbook_id = :p AND server_id = :s "
            "AND status NOT IN ('skipped', 'rejected', 'expired') AND requested_at > :since"
        ),
        {"p": pb.id, "s": alert.server_id, "since": now - timedelta(hours=1)},
    )
    if runs is not None and runs >= p.max_runs_per_hour:
        return "rate_limit"
    return None


async def _create_action(
    conn: AsyncConnection, settings: Settings, now: datetime, alert: _AlertRow, pb: DbPlaybook
) -> str | None:
    """'created', a skip reason, or None when another action for this pair already exists."""
    p = pb.playbook
    reason = await _skip_reason(conn, settings, now, alert, pb)
    steps = p.render_steps(label=alert.label, hostname=alert.hostname)
    post_check = p.render_post_check(label=alert.label, hostname=alert.hostname)
    if reason is None:
        # Substituted values are DATA: they must pass the same strict validation as any command.
        from app.services.command_types import validate_command

        try:
            for s in steps:
                validate_command(s["type"], s["params"])
        except CommandValidationError as e:
            reason = f"invalid_params: {e}"
    skipped = reason is not None
    l3 = p.risk_level == "L3"
    row = (
        await conn.execute(
            text(
                "INSERT INTO actions (incident_id, playbook_id, server_id, alert_id, status, "
                "phase, "
                "risk_level, playbook_version, steps, post_check, requested_at, started_at, "
                "finished_at, reason) VALUES (:inc, :pb, :srv, :al, :st, :ph, :risk, :ver, "
                "CAST(:steps AS jsonb), CAST(:pc AS jsonb), :now, :started, :fin, :reason) "
                "ON CONFLICT (alert_id, playbook_id) WHERE alert_id IS NOT NULL DO NOTHING "
                "RETURNING id"
            ),
            {
                "inc": alert.incident_id,
                "pb": pb.id,
                "srv": alert.server_id,
                "al": alert.id,
                "st": "skipped" if skipped else ("pending_approval" if l3 else "running"),
                "ph": "done" if skipped else ("dry_run" if l3 else "steps"),
                "risk": p.risk_level,
                "ver": pb.version,
                "steps": json.dumps(steps),
                "pc": json.dumps(post_check) if post_check else None,
                "now": now,
                "started": None if skipped or l3 else now,
                "fin": now if skipped else None,
                "reason": reason,
            },
        )
    ).first()
    if row is None:
        return None
    base = {
        "playbook": p.key,
        "version": pb.version,
        "risk": p.risk_level,
        "hostname": alert.hostname,
        "alert_id": str(alert.id),
        "rule": alert.rule_key,
        "label": alert.label,
    }
    if skipped:
        assert reason is not None
        await audit(conn, now, "system", "responder", "action.skipped", row.id,
                    base | {"reason": reason})  # fmt: skip
        return reason.split(":")[0]
    await audit(conn, now, "system", "responder", "action.created", row.id, base | {"steps": steps})
    await issue_step(conn, settings, now, row.id, alert.server_id, steps, 0, dry_run=l3)
    return "created"


# ----------------------------------------------------------------------------- advancing


async def advance_actions(engine: AsyncEngine, settings: Settings, now: datetime) -> TickResult:
    result = TickResult()
    async with engine.connect() as conn:
        ids = [
            r.id
            for r in await conn.execute(
                text(
                    "SELECT id FROM actions WHERE phase IN ('dry_run', 'steps', 'post_check') "
                    "ORDER BY requested_at"
                )
            )
        ]
        await conn.commit()
    for action_id in ids:
        try:
            await _advance_isolated(engine, settings, now, action_id, result)
        except Exception:
            log.exception("advancing action %s failed; others continue", action_id)
    return result


async def _advance_isolated(
    engine: AsyncEngine, settings: Settings, now: datetime, action_id: UUID, result: TickResult
) -> None:
    async with engine.begin() as conn:
        row = (
            await conn.execute(
                text(
                    "SELECT a.*, s.hostname, al.message AS alert_message, "
                    "al.state AS alert_state, al.metric AS alert_metric, "
                    "p.name AS playbook_name FROM actions a "
                    "JOIN servers s ON s.id = a.server_id "
                    "JOIN playbooks p ON p.id = a.playbook_id "
                    "LEFT JOIN alerts al ON al.id = a.alert_id "
                    "WHERE a.id = :id AND a.phase IN ('dry_run', 'steps', 'post_check') "
                    "FOR UPDATE OF a SKIP LOCKED"
                ),
                {"id": action_id},
            )
        ).first()
        if row is not None and await _advance_one(conn, settings, now, row):
            result.advanced += 1


async def _latest_command(conn: AsyncConnection, action_id: UUID) -> Any:
    return (
        await conn.execute(
            text(
                "SELECT id, type, status, output, error, exit_code, finished_at FROM commands "
                "WHERE action_id = :id ORDER BY created_at DESC, id DESC LIMIT 1"
            ),
            {"id": action_id},
        )
    ).first()


def _cmd_error(cmd: Any, index: int) -> str:
    detail = f": {cmd.error}" if cmd.error else ""
    return f"step {index + 1} ({cmd.type}) {cmd.status}{detail}"


async def _advance_one(conn: AsyncConnection, settings: Settings, now: datetime, a: Any) -> bool:
    """One transition attempt for a locked action row. True if something changed."""
    if a.phase == "post_check":
        return await _advance_post_check(conn, settings, now, a)
    dry = a.phase == "dry_run"
    cmd = await _latest_command(conn, a.id)
    if cmd is None:  # cannot happen (the first command is queued with the action); fail safe
        await _finish(conn, settings, now, a.id, status="skipped" if dry else "failed",
                      error="no command was queued")  # fmt: skip
        return True
    if cmd.status not in TERMINAL_COMMAND:
        return False  # queued / dispatched: the agent has it
    index = a.steps_issued - 1
    if cmd.status != "succeeded":
        await _finish(
            conn, settings, now, a.id,
            status="skipped" if dry else "failed",
            error=("dry-run: " if dry else "") + _cmd_error(cmd, index),
        )  # fmt: skip
        return True

    if dry:
        entry = {"step": index, "type": cmd.type, "status": cmd.status, "output": cmd.output}
        plan = [*(a.plan or []), entry]
        await conn.execute(
            text("UPDATE actions SET plan = CAST(:p AS jsonb) WHERE id = :id"),
            {"p": json.dumps(plan), "id": a.id},
        )
        if a.steps_issued < len(a.steps):
            await issue_step(conn, settings, now, a.id, a.server_id, a.steps, a.steps_issued,
                             dry_run=True)  # fmt: skip
            return True
        await _enter_approval(conn, settings, now, a, plan)
        return True

    if a.steps_issued < len(a.steps):
        why = await blocked_reason(conn, settings, a.server_id)
        if why is not None:
            await _finish(conn, settings, now, a.id, status="failed", trip_breaker=False,
                          error=f"aborted before step {a.steps_issued + 1}: {why}")  # fmt: skip
            return True
        await issue_step(conn, settings, now, a.id, a.server_id, a.steps, a.steps_issued,
                         dry_run=False)  # fmt: skip
        return True
    finished = cmd.finished_at or now
    if a.post_check is None:
        await conn.execute(
            text("UPDATE actions SET steps_finished_at = :f WHERE id = :id"),
            {"f": finished, "id": a.id},
        )
        await _finish(conn, settings, now, a.id, status="succeeded", post_check_passed=None)
        return True
    deadline = now + timedelta(seconds=a.post_check["within_seconds"])
    await conn.execute(
        text(
            "UPDATE actions SET phase = 'post_check', steps_finished_at = :f, "
            "post_check_deadline = :d WHERE id = :id"
        ),
        {"f": finished, "d": deadline, "id": a.id},
    )
    await audit(conn, now, "system", "responder", "action.post_check_started", a.id,
                {"deadline": deadline, "expect": a.post_check["expect"]})  # fmt: skip
    return True


async def _enter_approval(
    conn: AsyncConnection, settings: Settings, now: datetime, a: Any, plan: list[dict[str, Any]]
) -> None:
    timeout = await conn.scalar(
        text(
            "SELECT (definition ->> 'approval_timeout_seconds')::int FROM playbooks WHERE id = :p"
        ),
        {"p": a.playbook_id},
    )
    timeout = int(timeout or 600)
    from app.responder.approvals import GuardError, guard_steps

    try:
        guard_steps(a.steps, plan)  # fail closed: no pinned target => nobody is asked
    except GuardError as e:
        await _finish(conn, settings, now, a.id, status="skipped", trip_breaker=False,
                      error=f"dry-run gave no usable target: {e}")  # fmt: skip
        return
    lines = [messages.step_summary(e["type"], e["output"]) for e in plan]
    body = messages.approval_request(
        a.hostname, a.alert_message or "-", a.playbook_name, lines, timeout, messages.short(a.id)
    )
    await conn.execute(
        text(
            "UPDATE actions SET phase = 'approval', approval_expires_at = :exp, "
            "approval_text = :t WHERE id = :id"
        ),
        {"exp": now + timedelta(seconds=timeout), "t": body, "id": a.id},
    )
    await audit(conn, now, "system", "responder", "action.awaiting_approval", a.id,
                {"timeout_seconds": timeout, "plan": lines})  # fmt: skip


async def _advance_post_check(
    conn: AsyncConnection, settings: Settings, now: datetime, a: Any
) -> bool:
    expect = a.post_check["expect"]
    passed = False
    detail = ""
    if expect == "alert_resolved":
        passed = a.alert_state == "resolved"
        detail = "alert still firing"
    else:
        me = MetricExpect.model_validate(expect)
        rows = (
            await conn.execute(
                text(
                    "SELECT ts, value FROM metric_samples WHERE server_id = :s AND metric = :m "
                    "AND label = :l AND ts >= :since ORDER BY ts"
                ),
                {"s": a.server_id, "m": me.metric, "l": me.label, "since": a.steps_finished_at},
            )
        ).all()
        run = trailing_run([(r.ts, r.value) for r in rows], me.holds, now,
                           settings.sample_gap_seconds)  # fmt: skip
        passed = should_fire(run, me.for_seconds, settings.window_tolerance_seconds)
        detail = (
            f"{me.metric}{{{me.label}}} {me.op} {me.value:g} not held for {me.for_seconds}s "
            f"(last={run.last_value if run else 'no fresh data'})"
        )
    if passed:
        await _finish(conn, settings, now, a.id, status="succeeded", post_check_passed=True)
        return True
    if now >= a.post_check_deadline:
        await _finish(
            conn, settings, now, a.id, status="failed", post_check_passed=False,
            error=f"post-check failed within {a.post_check['within_seconds']}s: {detail}",
        )  # fmt: skip
        return True
    return False


# --------------------------------------------------------------------------------- finish


async def _collect_output(conn: AsyncConnection, action_id: UUID) -> str | None:
    rows = (
        await conn.execute(
            text(
                "SELECT type, status, exit_code, output, error FROM commands "
                "WHERE action_id = :id AND NOT dry_run ORDER BY created_at, id"
            ),
            {"id": action_id},
        )
    ).all()
    if not rows:
        return None
    return truncate_utf8(
        json.dumps(
            [
                {
                    "type": r.type,
                    "status": r.status,
                    "exit_code": r.exit_code,
                    "output": _maybe_json(r.output),
                    "error": r.error,
                }
                for r in rows
            ]
        ),
        OUTPUT_LIMIT,
    )


def _maybe_json(value: str | None) -> Any:
    """Agent output is a JSON document in a text column; keep it structured when it parses."""
    if value is None:
        return None
    try:
        return json.loads(value)
    except ValueError:
        return value


async def _finish(
    conn: AsyncConnection,
    settings: Settings,
    now: datetime,
    action_id: UUID,
    *,
    status: str,
    error: str | None = None,
    post_check_passed: bool | None = None,
    trip_breaker: bool = True,
) -> None:
    """Terminal transition (succeeded | failed | skipped) + audit + notification + breaker."""
    assert status in ("succeeded", "failed", "skipped")
    a = (
        await conn.execute(
            text(
                "UPDATE actions SET status = CAST(:st AS text), phase = 'done', "
                "finished_at = :now, "
                "error = CAST(:err AS text), "
                "reason = CASE WHEN CAST(:st AS text) = 'skipped' THEN CAST(:err AS text) "
                "ELSE reason END, "
                "post_check_passed = :pcp WHERE id = :id AND phase <> 'done' "
                "RETURNING id, server_id, risk_level, post_check, incident_id, steps, "
                "(SELECT hostname FROM servers WHERE id = actions.server_id) AS hostname, "
                "(SELECT name FROM playbooks WHERE id = actions.playbook_id) AS pname"
            ),
            {"st": status, "now": now, "err": error, "pcp": post_check_passed, "id": action_id},
        )
    ).first()
    if a is None:
        return
    output = await _collect_output(conn, action_id)
    await conn.execute(
        text("UPDATE actions SET output = :o WHERE id = :id"), {"o": output, "id": action_id}
    )
    sid = messages.short(action_id)
    await audit(conn, now, "system", "responder", f"action.{status}", action_id,
                {"error": error, "post_check_passed": post_check_passed})  # fmt: skip
    if status == "succeeded":
        if a.risk_level in ("L2", "L3"):
            lines = await _step_lines(conn, action_id)
            await enqueue_notification(
                conn, settings, now, "action_done",
                messages.action_done(
                    a.hostname, a.pname, a.risk_level, lines, post_check_passed, sid
                ),
                {"action_id": str(action_id)},
            )  # fmt: skip
    elif status == "failed":
        await enqueue_notification(
            conn, settings, now, "action_failed",
            messages.action_failed(a.hostname, a.pname, a.risk_level, error or "?", sid),
            {"action_id": str(action_id)},
        )  # fmt: skip
        if trip_breaker and a.post_check is not None:  # only goal-directed actions count
            await _maybe_trip_breaker(conn, settings, now, a.server_id, a.hostname)
    else:
        await enqueue_notification(
            conn, settings, now, "action_dry_run_failed",
            messages.action_dry_run_failed(a.hostname, a.pname, error or "?", sid),
            {"action_id": str(action_id)},
        )  # fmt: skip


async def _step_lines(conn: AsyncConnection, action_id: UUID) -> list[str]:
    rows = await conn.execute(
        text(
            "SELECT type, output FROM commands WHERE action_id = :id AND NOT dry_run "
            "AND status = 'succeeded' ORDER BY created_at, id"
        ),
        {"id": action_id},
    )
    return [messages.step_summary(r.type, r.output) for r in rows]


async def _maybe_trip_breaker(
    conn: AsyncConnection, settings: Settings, now: datetime, server_id: UUID, hostname: str
) -> None:
    """N consecutive failed goal-directed actions (since the last resume) pause auto-remediation
    for this server until an operator runs `servers resume-auto`."""
    n = settings.circuit_breaker_threshold
    srv = (
        await conn.execute(
            text(
                "SELECT auto_remediation_paused AS paused, auto_remediation_resumed_at AS since "
                "FROM servers WHERE id = :id FOR UPDATE"
            ),
            {"id": server_id},
        )
    ).one()
    if srv.paused:
        return
    recent = (
        await conn.execute(
            text(
                "SELECT status FROM actions WHERE server_id = :s AND post_check IS NOT NULL "
                "AND status IN ('succeeded', 'failed') "
                "AND (CAST(:since AS timestamptz) IS NULL OR finished_at > :since) "
                "ORDER BY finished_at DESC, id DESC LIMIT :n"
            ),
            {"s": server_id, "since": srv.since, "n": n},
        )
    ).all()
    if len(recent) == n and all(r.status == "failed" for r in recent):
        reason = f"{n} consecutive failed actions"
        await conn.execute(
            text(
                "UPDATE servers SET auto_remediation_paused = true, "
                "auto_remediation_paused_at = :now, auto_remediation_paused_reason = :r "
                "WHERE id = :id"
            ),
            {"now": now, "r": reason, "id": server_id},
        )
        await audit(conn, now, "system", "responder", "circuit_breaker.tripped", server_id,
                    {"hostname": hostname, "reason": reason}, entity_type="server")  # fmt: skip
        await enqueue_notification(
            conn, settings, now, "circuit_breaker", messages.circuit_breaker(hostname, n),
            {"hostname": hostname},
        )  # fmt: skip


# ---------------------------------------------------------------------------- expiry


async def expire_approvals(engine: AsyncEngine, settings: Settings, now: datetime) -> TickResult:
    """L3 actions nobody answered in time (or whose problem went away) -> expired, never run."""
    result = TickResult()
    async with engine.begin() as conn:
        rows = (
            await conn.execute(
                text(
                    "UPDATE actions a SET status = 'expired', phase = 'done', finished_at = :now, "
                    "reason = CASE WHEN a.approval_expires_at <= :now THEN 'approval timeout' "
                    "ELSE 'alert_resolved before approval' END "
                    "FROM servers s, playbooks p WHERE s.id = a.server_id AND p.id = a.playbook_id "
                    "AND a.status = 'pending_approval' AND a.phase = 'approval' "
                    "AND (a.approval_expires_at <= :now OR EXISTS ("
                    "  SELECT 1 FROM alerts al WHERE al.id = a.alert_id "
                    "  AND al.state = 'resolved')) "
                    "RETURNING a.id, a.reason, s.hostname, p.name AS pname"
                ),
                {"now": now},
            )
        ).all()
        for r in rows:
            await audit(conn, now, "system", "responder", "action.expired", r.id,
                        {"reason": r.reason})  # fmt: skip
            body = (
                f"⌛ Tasdiqlash muddati o'tdi | {r.hostname} | {r.pname} | "
                f"hech narsa bajarilmadi | "
                f"#{messages.short(r.id)}"
                if r.reason == "approval timeout"
                else f"ℹ️ Muammo o'zi hal bo'ldi | {r.hostname} | {r.pname} | tasdiq kerak emas, "
                f"hech narsa bajarilmadi | #{messages.short(r.id)}"
            )
            await enqueue_notification(conn, settings, now, "action_expired", body,
                                       {"action_id": str(r.id)})  # fmt: skip
        result.expired = len(rows)
    return result


async def tick(engine: AsyncEngine, settings: Settings, now: datetime) -> TickResult:
    """One pass of everything that needs no network (Telegram sending is separate). The three
    phases are isolated: a failure in matching must not stop running actions from advancing or
    pending approvals from expiring."""
    total = TickResult()
    for phase in (match_alerts, advance_actions, expire_approvals):
        try:
            part = await phase(engine, settings, now)
        except Exception:
            log.exception("responder phase %s failed; continuing with the next one", phase.__name__)
            continue
        total.created += part.created
        total.skipped += part.skipped
        total.advanced += part.advanced
        total.expired += part.expired
        for k, v in part.counters.items():
            total.counters[k] = total.counters.get(k, 0) + v
    return total


finish_action = _finish
