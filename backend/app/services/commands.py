"""Command queue operations (ADR 0005). Every function runs inside the caller's transaction.

State machine:  queued -> dispatched -> succeeded | failed | rejected_by_agent
                queued -> expired            (expires_at passed, never dispatched)
                dispatched -> timed_out      (lease_until passed without a result)
A `timed_out` command is never dispatched again; a late result is recorded but the status stays.
"""

import json
from dataclasses import dataclass
from datetime import datetime
from typing import Any
from uuid import UUID

from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncConnection, AsyncSession

from app.models.command import MAX_OUTPUT_BYTES
from app.services.command_types import CommandValidationError, validate_command

Executor = AsyncSession | AsyncConnection

TRUNCATION_MARK = "\n...[truncated]"


class ServerNotFoundError(Exception):
    pass


def truncate_utf8(value: str | None, limit: int = MAX_OUTPUT_BYTES) -> str | None:
    """Cut to at most `limit` BYTES (the DB constraint counts bytes), keeping valid UTF-8."""
    if value is None:
        return None
    value = value.replace("\x00", "")  # PostgreSQL text cannot hold NUL
    raw = value.encode()
    if len(raw) <= limit:
        return value
    keep = limit - len(TRUNCATION_MARK.encode())
    return raw[:keep].decode(errors="ignore") + TRUNCATION_MARK


async def audit(
    ex: Executor,
    *,
    actor_type: str,
    actor_id: str,
    action: str,
    command_id: UUID | str,
    details: dict[str, Any],
) -> None:
    await ex.execute(
        text(
            "INSERT INTO audit_logs (actor_type, actor_id, action, entity_type, entity_id, "
            "details) VALUES (:t, :a, :act, 'command', :id, CAST(:d AS jsonb))"
        ),
        {
            "t": actor_type,
            "a": actor_id,
            "act": action,
            "id": str(command_id),
            "d": json.dumps(details, default=str),
        },
    )


@dataclass(frozen=True)
class CreatedCommand:
    id: UUID
    hostname: str
    type: str
    expires_at: datetime
    timeout_seconds: int


async def create_command(
    ex: Executor,
    *,
    hostname: str,
    type_: str,
    params: dict[str, Any],
    dry_run: bool,
    created_by: str,
    expires_in_seconds: int,
    timeout_seconds: int | None = None,
    action_id: UUID | None = None,
) -> CreatedCommand:
    """Validate against the registry and queue. Raises CommandValidationError (unknown type /
    bad params) or ServerNotFoundError; nothing is stored in either case."""
    ctype, clean = validate_command(type_, params)
    timeout = timeout_seconds if timeout_seconds is not None else ctype.timeout_seconds
    if not 1 <= timeout <= 3600:
        raise CommandValidationError("timeout_seconds must be between 1 and 3600")
    server_id = await ex.scalar(text("SELECT id FROM servers WHERE hostname = :h"), {"h": hostname})
    if server_id is None:
        raise ServerNotFoundError(hostname)
    row = (
        await ex.execute(
            text(
                "INSERT INTO commands (server_id, action_id, type, params, dry_run, "
                "timeout_seconds, created_by, expires_at) VALUES (:s, :a, :t, CAST(:p AS jsonb), "
                ":d, :to, :cb, now() + make_interval(secs => :exp)) "
                "RETURNING id, expires_at"
            ),
            {
                "s": server_id,
                "a": action_id,
                "t": ctype.name,
                "p": json.dumps(clean),
                "d": dry_run,
                "to": timeout,
                "cb": created_by,
                "exp": expires_in_seconds,
            },
        )
    ).one()
    await audit(
        ex,
        actor_type="system",
        actor_id=created_by,
        action="command.created",
        command_id=row.id,
        details={
            "hostname": hostname,
            "type": ctype.name,
            "params": clean,
            "dry_run": dry_run,
            "timeout_seconds": timeout,
            "expires_at": row.expires_at,
        },
    )
    return CreatedCommand(row.id, hostname, ctype.name, row.expires_at, timeout)


async def expire_commands(ex: Executor, server_id: UUID | None = None) -> dict[str, int]:
    """queued past expires_at -> expired; dispatched past lease_until -> timed_out.
    One audit row per transition. `server_id=None` = all servers (maintenance loop)."""
    rows = (
        await ex.execute(
            text(
                """
                WITH expired AS (
                    UPDATE commands
                       SET status = 'expired', finished_at = now()
                     WHERE status = 'queued' AND expires_at <= now()
                       AND (CAST(:sid AS uuid) IS NULL OR server_id = :sid)
                    RETURNING id, type, expires_at
                ), timed AS (
                    UPDATE commands
                       SET status = 'timed_out', finished_at = now()
                     WHERE status = 'dispatched' AND lease_until <= now()
                       AND (CAST(:sid AS uuid) IS NULL OR server_id = :sid)
                    RETURNING id, type, lease_until
                ), a1 AS (
                    INSERT INTO audit_logs (actor_type, actor_id, action, entity_type, entity_id,
                                            details)
                    SELECT 'system', 'maintenance', 'command.expired', 'command', id::text,
                           jsonb_build_object('type', type, 'expires_at', expires_at)
                      FROM expired
                ), a2 AS (
                    INSERT INTO audit_logs (actor_type, actor_id, action, entity_type, entity_id,
                                            details)
                    SELECT 'system', 'maintenance', 'command.timed_out', 'command', id::text,
                           jsonb_build_object('type', type, 'lease_until', lease_until)
                      FROM timed
                )
                SELECT (SELECT count(*) FROM expired) AS expired,
                       (SELECT count(*) FROM timed) AS timed_out
                """
            ),
            {"sid": server_id},
        )
    ).one()
    return {"expired": rows.expired, "timed_out": rows.timed_out}


async def lease_next(ex: Executor, server_id: UUID, hostname: str, grace_seconds: int) -> Any:
    """Atomically lease the oldest queued, unexpired command of this server (or None).

    The caller holds the server row lock (FOR UPDATE), so polls of one server are serialized;
    SKIP LOCKED + the partial UNIQUE index uq_commands_one_dispatched_per_server are the
    additional guarantees that one command is never handed out twice."""
    row = (
        await ex.execute(
            text(
                """
                UPDATE commands c
                   SET status = 'dispatched', dispatched_at = now(),
                       lease_until = now() + make_interval(secs => c.timeout_seconds + :grace)
                 WHERE c.id = (
                        SELECT q.id FROM commands q
                         WHERE q.server_id = :sid AND q.status = 'queued' AND q.expires_at > now()
                           AND NOT EXISTS (SELECT 1 FROM commands d
                                            WHERE d.server_id = :sid AND d.status = 'dispatched')
                         ORDER BY q.id
                         LIMIT 1
                           FOR UPDATE SKIP LOCKED)
                RETURNING c.id, c.type, c.params, c.dry_run, c.timeout_seconds, c.lease_until
                """
            ),
            {"sid": server_id, "grace": grace_seconds},
        )
    ).first()
    if row is not None:
        await audit(
            ex,
            actor_type="agent",
            actor_id=hostname,
            action="command.dispatched",
            command_id=row.id,
            details={"type": row.type, "lease_until": row.lease_until},
        )
    return row


@dataclass(frozen=True)
class ResultOutcome:
    found: bool
    recorded: bool
    status: str | None
    late: bool = False
    conflict: bool = False


async def record_result(
    ex: Executor,
    *,
    server_id: UUID,
    hostname: str,
    command_id: UUID,
    status: str,
    exit_code: int | None,
    output: str | None,
    error: str | None,
    started_at: datetime | None,
    finished_at: datetime | None,
) -> ResultOutcome:
    """Record the agent's result once. Idempotent; a result for a timed_out command is recorded
    as a *late result* (status stays timed_out). Commands of other servers look "not found"."""
    await expire_commands(ex, server_id)  # decide on-time vs late by the clock, not by loop timing
    row = (
        await ex.execute(
            text(
                "SELECT id, status, result_received_at FROM commands "
                "WHERE id = :id AND server_id = :sid FOR UPDATE"
            ),
            {"id": command_id, "sid": server_id},
        )
    ).first()
    if row is None:
        return ResultOutcome(found=False, recorded=False, status=None)
    if row.result_received_at is not None:
        return ResultOutcome(found=True, recorded=False, status=row.status)
    if row.status not in ("dispatched", "timed_out"):
        return ResultOutcome(found=True, recorded=False, status=row.status, conflict=True)

    late = row.status == "timed_out"
    await ex.execute(
        text(
            "UPDATE commands SET status = :st, exit_code = :ec, output = :o, error = :e, "
            "started_at = :sa, finished_at = :fa, result_received_at = now(), "
            "late_result = :late WHERE id = :id"
        ),
        {
            "st": row.status if late else status,
            "ec": exit_code,
            "o": truncate_utf8(output),
            "e": truncate_utf8(error, 2048),
            "sa": started_at,
            "fa": finished_at,
            "late": late,
            "id": command_id,
        },
    )
    await audit(
        ex,
        actor_type="agent",
        actor_id=hostname,
        action="command.late_result" if late else "command.result",
        command_id=command_id,
        details={"reported_status": status, "exit_code": exit_code, "late": late},
    )
    return ResultOutcome(
        found=True, recorded=True, status="timed_out" if late else status, late=late
    )


async def cancel_command(ex: Executor, command_id: UUID, actor_id: str = "cli") -> str | None:
    """Cancel a command that has NOT been handed to an agent yet (status `queued`).

    Returns None on success, or the current status when it cannot be cancelled (a dispatched
    command is already running on the agent and cannot be recalled), or "missing"."""
    row = (
        await ex.execute(
            text(
                "UPDATE commands SET status = 'cancelled', finished_at = now() "
                "WHERE id = :id AND status = 'queued' RETURNING id, type"
            ),
            {"id": command_id},
        )
    ).first()
    if row is None:
        current = await ex.scalar(
            text("SELECT status FROM commands WHERE id = :id"), {"id": command_id}
        )
        return current or "missing"
    await audit(
        ex,
        actor_type="system",
        actor_id=actor_id,
        action="command.cancelled",
        command_id=row.id,
        details={"type": row.type},
    )
    return None
