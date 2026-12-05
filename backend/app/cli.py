"""Operator CLI:

    uv run python -m app.cli servers add --hostname web-01 --role web [--display-name ..]
    uv run python -m app.cli servers list
    uv run python -m app.cli servers rotate-token --hostname web-01
    uv run python -m app.cli servers deactivate --hostname web-01

    uv run python -m app.cli alerts list [--state firing|resolved] [--limit N]
    uv run python -m app.cli incidents list [--status open|resolved|...] [--limit N]
    uv run python -m app.cli incidents show <id>      (full UUID or the short id, e.g. 1a2b3c4d)

    uv run python -m app.cli commands send --hostname H --type T [--params JSON] [--dry-run]
                                           [--timeout S] [--expires-in S]
    uv run python -m app.cli commands list [--hostname H] [--status S] [--limit N]
    uv run python -m app.cli commands show <id>
    uv run python -m app.cli commands cancel <id>      (only a still-queued command)

    uv run python -m app.cli playbooks list | show <key> | enable <key> | disable <key>
    uv run python -m app.cli actions list [--status S] [--hostname H] [--limit N]
    uv run python -m app.cli actions show <id>
    uv run python -m app.cli actions approve <id> | reject <id>   (CLI fallback for Telegram)
    uv run python -m app.cli servers resume-auto --hostname H     (reset the circuit breaker)
    uv run python -m app.cli incidents timeline [<id>]            (thesis metrics view)

    uv run python -m app.cli detectors show [--detector KEY] [--hostname H]    (adaptive baselines)
    uv run python -m app.cli detectors rebuild [--hours H] [--detector KEY]   (stop analyzer)

    uv run python -m app.cli users add --username U --role viewer|operator|admin [--password-stdin]
    uv run python -m app.cli users list
    uv run python -m app.cli users set-role --username U --role R
    uv run python -m app.cli users disable --username U           (also ends its sessions)

Tokens are printed once; only their SHA-256 hash is stored. Every change writes audit_logs.
"""

import argparse
import asyncio
import getpass
import json
import secrets
import sys
from datetime import UTC, datetime
from uuid import UUID

from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncConnection

from app.analyzer.messages import fmt_duration, short_id
from app.api.v1.ingest import hash_token
from app.assistant.cli import register as register_assistant
from app.auth.passwords import hash_password
from app.auth.sessions import delete_user_sessions
from app.core.config import get_settings
from app.db.session import dispose_engine, get_engine
from app.models.action import ACTION_STATUSES
from app.models.alert import ALERT_STATES
from app.models.command import COMMAND_STATUSES
from app.models.incident import INCIDENT_STATUSES
from app.models.user import USER_ROLES
from app.responder.approvals import decide
from app.responder.playbooks import Playbook
from app.services.command_types import REGISTRY, CommandValidationError
from app.services.commands import ServerNotFoundError, cancel_command, create_command

EXIT_NOT_FOUND = 3
EXIT_EXISTS = 2
EXIT_INVALID = 4  # unknown command type / bad params (the HTTP 422 equivalent)


async def _audit(
    conn: AsyncConnection, action: str, server_id: str, details: dict[str, object]
) -> None:
    await conn.execute(
        text(
            "INSERT INTO audit_logs "
            "(actor_type, actor_id, action, entity_type, entity_id, details) "
            "VALUES ('system', 'cli', :a, 'server', :id, CAST(:d AS jsonb))"
        ),
        {"a": action, "id": server_id, "d": json.dumps(details)},
    )


def _new_token() -> str:
    return secrets.token_urlsafe(32)


async def cmd_add(args: argparse.Namespace) -> int:
    token = _new_token()
    async with get_engine().begin() as conn:
        exists = await conn.scalar(
            text("SELECT 1 FROM servers WHERE hostname = :h"), {"h": args.hostname}
        )
        if exists:
            print(f"error: server {args.hostname!r} already exists", file=sys.stderr)
            return EXIT_EXISTS
        sid = await conn.scalar(
            text(
                "INSERT INTO servers (hostname, display_name, role, agent_token_hash) "
                "VALUES (:h, :d, :r, :t) RETURNING id::text"
            ),
            {"h": args.hostname, "d": args.display_name, "r": args.role, "t": hash_token(token)},
        )
        await _audit(conn, "server.created", sid, {"hostname": args.hostname, "role": args.role})
    _print_token(args, f"server created: {args.hostname}", token)
    return 0


async def cmd_list(_: argparse.Namespace) -> int:
    async with get_engine().connect() as conn:
        rows = await conn.execute(
            text(
                "SELECT hostname, role, status, is_active, last_seen_at, agent_version "
                "FROM servers ORDER BY hostname"
            )
        )
        print(
            f"{'HOSTNAME':<20} {'ROLE':<8} {'STATUS':<12} {'ACTIVE':<7} {'LAST SEEN':<32} VERSION"
        )
        for r in rows:
            seen = r.last_seen_at.isoformat() if r.last_seen_at else "-"
            print(
                f"{r.hostname:<20} {r.role or '-':<8} {r.status:<12} {r.is_active!s:<7} "
                f"{seen:<32} {r.agent_version or '-'}"
            )
    return 0


async def cmd_rotate(args: argparse.Namespace) -> int:
    token = _new_token()
    async with get_engine().begin() as conn:
        sid = await conn.scalar(
            text(
                "UPDATE servers SET agent_token_hash = :t, updated_at = now() "
                "WHERE hostname = :h RETURNING id::text"
            ),
            {"t": hash_token(token), "h": args.hostname},
        )
        if sid is None:
            print(f"error: no such server {args.hostname!r}", file=sys.stderr)
            return EXIT_NOT_FOUND
        await _audit(conn, "server.token_rotated", sid, {"hostname": args.hostname})
    _print_token(args, f"token rotated: {args.hostname}", token)
    return 0


async def cmd_deactivate(args: argparse.Namespace) -> int:
    async with get_engine().begin() as conn:
        sid = await conn.scalar(
            text(
                "UPDATE servers SET is_active = false, updated_at = now() "
                "WHERE hostname = :h RETURNING id::text"
            ),
            {"h": args.hostname},
        )
        if sid is None:
            print(f"error: no such server {args.hostname!r}", file=sys.stderr)
            return EXIT_NOT_FOUND
        await _audit(conn, "server.deactivated", sid, {"hostname": args.hostname})
    print(f"server deactivated: {args.hostname}")
    return 0


def _ts(value: object) -> str:
    return value.strftime("%Y-%m-%d %H:%M:%S") if value else "-"  # type: ignore[attr-defined]


async def cmd_alerts_list(args: argparse.Namespace) -> int:
    async with get_engine().connect() as conn:
        rows = await conn.execute(
            text(
                "SELECT a.id, s.hostname, a.rule_key, a.label, a.severity, a.state, "
                "a.first_breach_at, a.started_at, a.resolved_at, a.incident_id "
                "FROM alerts a JOIN servers s ON s.id = a.server_id "
                "WHERE (CAST(:st AS text) IS NULL OR a.state = :st) "
                "ORDER BY a.started_at DESC LIMIT :n"
            ),
            {"st": args.state, "n": args.limit},
        )
        print(
            f"{'ID':<9} {'SERVER':<10} {'RULE':<14} {'LABEL':<12} {'SEV':<9} {'STATE':<9} "
            f"{'FIRST BREACH (UTC)':<20} {'STARTED (UTC)':<20} {'RESOLVED (UTC)':<20} INCIDENT"
        )
        for r in rows:
            print(
                f"{short_id(r.id):<9} {r.hostname:<10} {r.rule_key:<14} {r.label or '-':<12} "
                f"{r.severity:<9} {r.state:<9} {_ts(r.first_breach_at):<20} "
                f"{_ts(r.started_at):<20} {_ts(r.resolved_at):<20} "
                f"{short_id(r.incident_id) if r.incident_id else '-'}"
            )
    return 0


async def cmd_incidents_list(args: argparse.Namespace) -> int:
    async with get_engine().connect() as conn:
        rows = await conn.execute(
            text(
                "SELECT i.id, s.hostname, i.severity, i.status, i.detected_at, i.resolved_at, "
                "i.title, (SELECT count(*) FROM alerts a WHERE a.incident_id = i.id) AS n_alerts "
                "FROM incidents i JOIN servers s ON s.id = i.server_id "
                "WHERE (CAST(:st AS text) IS NULL OR i.status = :st) "
                "ORDER BY i.detected_at DESC LIMIT :n"
            ),
            {"st": args.status, "n": args.limit},
        )
        print(
            f"{'ID':<9} {'SERVER':<10} {'SEV':<9} {'STATUS':<9} {'DETECTED (UTC)':<20} "
            f"{'RESOLVED (UTC)':<20} {'ALERTS':<6} TITLE"
        )
        for r in rows:
            print(
                f"{short_id(r.id):<9} {r.hostname:<10} {r.severity:<9} {r.status:<9} "
                f"{_ts(r.detected_at):<20} {_ts(r.resolved_at):<20} {r.n_alerts:<6} {r.title}"
            )
    return 0


async def cmd_incidents_show(args: argparse.Namespace) -> int:
    wanted = args.id.lower().replace("-", "")
    async with get_engine().connect() as conn:
        matches = (
            await conn.execute(
                text(
                    "SELECT id FROM incidents "
                    "WHERE replace(id::text, '-', '') LIKE :p ORDER BY detected_at"
                ),
                {"p": f"%{wanted}"},
            )
        ).all()
        if not matches:
            print(f"error: no incident matches {args.id!r}", file=sys.stderr)
            return EXIT_NOT_FOUND
        if len(matches) > 1:
            print(f"error: {args.id!r} is ambiguous ({len(matches)} incidents)", file=sys.stderr)
            return EXIT_EXISTS
        iid = matches[0].id
        inc = (
            await conn.execute(
                text(
                    "SELECT i.*, s.hostname FROM incidents i JOIN servers s ON s.id = i.server_id "
                    "WHERE i.id = :id"
                ),
                {"id": iid},
            )
        ).one()
        print(f"incident   {inc.id}  (short #{short_id(inc.id)})")
        print(f"server     {inc.hostname}")
        print(f"title      {inc.title}")
        print(f"severity   {inc.severity}")
        print(f"status     {inc.status}")
        print(f"detected   {_ts(inc.detected_at)} UTC")
        if inc.resolved_at:
            dur = fmt_duration((inc.resolved_at - inc.detected_at).total_seconds())
            print(f"resolved   {_ts(inc.resolved_at)} UTC  (duration {dur})")
        alerts = await conn.execute(
            text(
                "SELECT rule_key, label, severity, state, first_breach_at, started_at, "
                "resolved_at, message FROM alerts WHERE incident_id = :id ORDER BY started_at"
            ),
            {"id": iid},
        )
        print("\nalerts:")
        for a in alerts:
            print(
                f"  {a.rule_key:<14} {a.label or '-':<12} {a.severity:<9} {a.state:<9} "
                f"first_breach={_ts(a.first_breach_at)} started={_ts(a.started_at)} "
                f"resolved={_ts(a.resolved_at)}  {a.message}"
            )
        trail = await conn.execute(
            text(
                "SELECT ts, action, details FROM audit_logs WHERE "
                "(entity_type = 'incident' AND entity_id = :ids) OR "
                "(entity_type = 'alert' AND entity_id IN "
                "(SELECT id::text FROM alerts WHERE incident_id = :id)) ORDER BY id"
            ),
            {"id": iid, "ids": str(iid)},
        )
        print("\naudit trail:")
        for t in trail:
            print(f"  {_ts(t.ts)}  {t.action:<18} {json.dumps(t.details, default=str)}")
        acts = await conn.execute(
            text(
                "SELECT a.id, p.key, a.risk_level, a.status, a.requested_at, a.finished_at, "
                "a.reason, a.error, a.output FROM actions a "
                "JOIN playbooks p ON p.id = a.playbook_id "
                "WHERE a.incident_id = :id ORDER BY a.requested_at"
            ),
            {"id": iid},
        )
        print("\nactions:")
        for a in acts:
            print(f"  #{short_id(a.id)} {a.key:<24} {a.risk_level} {a.status:<17} "
                  f"requested={_ts(a.requested_at)} finished={_ts(a.finished_at)} "
                  f"{a.reason or a.error or ''}")  # fmt: skip
            if a.output and a.key == "collect_diagnostics":
                print(f"      diagnostics: {a.output[:400]}")
    return 0


async def cmd_commands_send(args: argparse.Namespace) -> int:
    try:
        params = json.loads(args.params)
        if not isinstance(params, dict):
            raise ValueError("params must be a JSON object")
    except ValueError as e:
        print(f"error: --params is not a valid JSON object: {e}", file=sys.stderr)
        return EXIT_INVALID
    expires = args.expires_in or get_settings().command_default_expiry_seconds
    try:
        async with get_engine().begin() as conn:
            cmd = await create_command(
                conn,
                hostname=args.hostname,
                type_=args.type,
                params=params,
                dry_run=args.dry_run,
                created_by=args.created_by,
                expires_in_seconds=expires,
                timeout_seconds=args.timeout,
            )
    except CommandValidationError as e:
        print(f"error (422): {e}", file=sys.stderr)
        return EXIT_INVALID
    except ServerNotFoundError:
        print(f"error: no such server {args.hostname!r}", file=sys.stderr)
        return EXIT_NOT_FOUND
    print(f"command queued: {cmd.id}")
    print(f"  server={cmd.hostname} type={cmd.type} dry_run={args.dry_run} "
          f"timeout={cmd.timeout_seconds}s expires_at={_ts(cmd.expires_at)} UTC")  # fmt: skip
    return 0


async def cmd_commands_list(args: argparse.Namespace) -> int:
    async with get_engine().connect() as conn:
        rows = await conn.execute(
            text(
                "SELECT c.id, s.hostname, c.type, c.status, c.dry_run, c.late_result, "
                "c.created_at, c.dispatched_at, c.finished_at, c.exit_code "
                "FROM commands c JOIN servers s ON s.id = c.server_id "
                "WHERE (CAST(:h AS text) IS NULL OR s.hostname = :h) "
                "AND (CAST(:st AS text) IS NULL OR c.status = :st) "
                "ORDER BY c.created_at DESC LIMIT :n"
            ),
            {"h": args.hostname, "st": args.status, "n": args.limit},
        )
        print(
            f"{'ID':<9} {'SERVER':<10} {'TYPE':<20} {'STATUS':<18} {'DRY':<5} "
            f"{'CREATED (UTC)':<20} {'DISPATCHED (UTC)':<20} {'FINISHED (UTC)':<20} EXIT"
        )
        for r in rows:
            late = " (late)" if r.late_result else ""
            print(
                f"{short_id(r.id):<9} {r.hostname:<10} {r.type:<20} {r.status + late:<18} "
                f"{r.dry_run!s:<5} {_ts(r.created_at):<20} {_ts(r.dispatched_at):<20} "
                f"{_ts(r.finished_at):<20} {r.exit_code if r.exit_code is not None else '-'}"
            )
    return 0


async def cmd_commands_show(args: argparse.Namespace) -> int:
    wanted = args.id.lower().replace("-", "")
    async with get_engine().connect() as conn:
        matches = (
            await conn.execute(
                text("SELECT id FROM commands WHERE replace(id::text, '-', '') LIKE :p"),
                {"p": f"%{wanted}"},
            )
        ).all()
        if not matches:
            print(f"error: no command matches {args.id!r}", file=sys.stderr)
            return EXIT_NOT_FOUND
        if len(matches) > 1:
            print(f"error: {args.id!r} is ambiguous ({len(matches)} commands)", file=sys.stderr)
            return EXIT_EXISTS
        c = (
            await conn.execute(
                text(
                    "SELECT c.*, s.hostname FROM commands c JOIN servers s ON s.id = c.server_id "
                    "WHERE c.id = :id"
                ),
                {"id": matches[0].id},
            )
        ).one()
        print(f"command     {c.id}  (short #{short_id(c.id)})")
        print(f"server      {c.hostname}")
        print(f"type        {c.type}   dry_run={c.dry_run}")
        print(f"params      {json.dumps(c.params)}")
        print(f"status      {c.status}{'  (late result recorded)' if c.late_result else ''}")
        print(f"created     {_ts(c.created_at)} UTC by {c.created_by}")
        print(f"expires     {_ts(c.expires_at)} UTC")
        print(f"dispatched  {_ts(c.dispatched_at)} UTC   lease_until {_ts(c.lease_until)} UTC")
        print(f"agent run   {_ts(c.started_at)} -> {_ts(c.finished_at)} UTC   exit={c.exit_code}")
        print(f"result at   {_ts(c.result_received_at)} UTC")
        if c.error:
            print(f"error       {c.error}")
        if c.output:
            print(f"output      {c.output}")
        trail = await conn.execute(
            text(
                "SELECT ts, action, actor_type, actor_id, details FROM audit_logs "
                "WHERE entity_type = 'command' AND entity_id = :id ORDER BY id"
            ),
            {"id": str(c.id)},
        )
        print("\naudit trail:")
        for t in trail:
            print(f"  {t.ts.strftime('%H:%M:%S.%f')[:-3]}  {t.action:<20} "
                  f"{t.actor_type}:{t.actor_id}  {json.dumps(t.details, default=str)}")  # fmt: skip
    return 0


async def _resolve_id(conn: AsyncConnection, table: str, wanted: str, what: str) -> UUID | None:
    """Full UUID or the short id (last hex chars). Prints the error itself."""
    assert table in ("incidents", "commands", "actions")
    wanted = wanted.lower().replace("-", "")
    matches = (
        await conn.execute(
            text(f"SELECT id FROM {table} WHERE replace(id::text, '-', '') LIKE :p"),
            {"p": f"%{wanted}"},
        )
    ).all()
    if not matches:
        print(f"error: no {what} matches {wanted!r}", file=sys.stderr)
        return None
    if len(matches) > 1:
        print(f"error: {wanted!r} is ambiguous ({len(matches)} {what}s)", file=sys.stderr)
        return None
    found: UUID = matches[0].id
    return found


async def cmd_commands_cancel(args: argparse.Namespace) -> int:
    async with get_engine().begin() as conn:
        cid = await _resolve_id(conn, "commands", args.id, "command")
        if cid is None:
            return EXIT_NOT_FOUND
        current = await cancel_command(conn, cid, actor_id="cli")
    if current is not None:
        print(
            f"error: command {short_id(cid)} is {current!r}; only a queued command can be "
            "cancelled (a dispatched one is already with the agent)",
            file=sys.stderr,
        )
        return EXIT_EXISTS
    print(f"command cancelled: {cid}")
    return 0


async def cmd_resume_auto(args: argparse.Namespace) -> int:
    async with get_engine().begin() as conn:
        row = (
            await conn.execute(
                text(
                    "UPDATE servers SET auto_remediation_paused = false, "
                    "auto_remediation_paused_at = NULL, auto_remediation_paused_reason = NULL, "
                    "auto_remediation_resumed_at = now(), updated_at = now() "
                    "WHERE hostname = :h RETURNING id::text, "
                    "(SELECT auto_remediation_paused FROM servers WHERE hostname = :h) AS was"
                ),
                {"h": args.hostname},
            )
        ).first()
        if row is None:
            print(f"error: no such server {args.hostname!r}", file=sys.stderr)
            return EXIT_NOT_FOUND
        await _audit(conn, "server.auto_remediation_resumed", row.id,
                     {"hostname": args.hostname, "was_paused": bool(row.was)})  # fmt: skip
    print(f"auto-remediation resumed for {args.hostname} (was paused: {bool(row.was)})")
    return 0


async def cmd_playbooks_list(_: argparse.Namespace) -> int:
    async with get_engine().connect() as conn:
        rows = await conn.execute(
            text(
                "SELECT key, risk_level, version, enabled, updated_at, "
                "left(source_sha256, 8) AS sha FROM playbooks ORDER BY key"
            )
        )
        print(f"{'KEY':<26} {'RISK':<5} {'VER':<4} {'ENABLED':<8} {'SHA':<9} UPDATED (UTC)")
        for r in rows:
            print(
                f"{r.key:<26} {r.risk_level:<5} {r.version:<4} {r.enabled!s:<8} {r.sha:<9} "
                f"{_ts(r.updated_at)}"
            )
    return 0


async def cmd_playbooks_show(args: argparse.Namespace) -> int:
    async with get_engine().connect() as conn:
        r = (
            await conn.execute(text("SELECT * FROM playbooks WHERE key = :k"), {"k": args.key})
        ).first()
    if r is None:
        print(f"error: no such playbook {args.key!r}", file=sys.stderr)
        return EXIT_NOT_FOUND
    Playbook.model_validate(r.definition)  # sanity: the stored definition is still valid
    print(f"playbook  {r.key}  v{r.version}  {r.risk_level}  enabled={r.enabled}")
    print(f"name      {r.name}")
    print(f"sha256    {r.source_sha256}")
    print(json.dumps(r.definition, indent=2, ensure_ascii=False))
    return 0


async def cmd_playbooks_toggle(args: argparse.Namespace) -> int:
    enable = args.fn is cmd_playbooks_enable
    async with get_engine().begin() as conn:
        found = await conn.scalar(
            text("UPDATE playbooks SET enabled = :e, updated_at = now() WHERE key = :k "
                 "RETURNING id"),
            {"e": enable, "k": args.key},
        )  # fmt: skip
        if found is None:
            print(f"error: no such playbook {args.key!r}", file=sys.stderr)
            return EXIT_NOT_FOUND
        await conn.execute(
            text(
                "INSERT INTO audit_logs (actor_type, actor_id, action, entity_type, entity_id, "
                "details) VALUES ('system', 'cli', :a, 'playbook', :k, '{}'::jsonb)"
            ),
            {"a": "playbook.enabled" if enable else "playbook.disabled", "k": args.key},
        )
    print(f"playbook {args.key}: enabled={enable}")
    return 0


async def cmd_playbooks_enable(args: argparse.Namespace) -> int:
    return await cmd_playbooks_toggle(args)


async def cmd_playbooks_disable(args: argparse.Namespace) -> int:
    return await cmd_playbooks_toggle(args)


async def cmd_actions_list(args: argparse.Namespace) -> int:
    async with get_engine().connect() as conn:
        rows = await conn.execute(
            text(
                "SELECT a.id, s.hostname, p.key AS pkey, a.risk_level, a.status, a.phase, "
                "a.requested_at, a.started_at, a.finished_at, a.post_check_passed, a.reason, "
                "a.error FROM actions a JOIN servers s ON s.id = a.server_id "
                "JOIN playbooks p ON p.id = a.playbook_id "
                "WHERE (CAST(:st AS text) IS NULL OR a.status = :st) "
                "AND (CAST(:h AS text) IS NULL OR s.hostname = :h) "
                "ORDER BY a.requested_at DESC LIMIT :n"
            ),
            {"st": args.status, "h": args.hostname, "n": args.limit},
        )
        print(
            f"{'ID':<9} {'SERVER':<9} {'PLAYBOOK':<24} {'RISK':<5} {'STATUS':<17} "
            f"{'REQUESTED (UTC)':<20} {'FINISHED (UTC)':<20} {'CHECK':<6} NOTE"
        )
        for r in rows:
            check = {True: "pass", False: "FAIL", None: "-"}[r.post_check_passed]
            print(
                f"{short_id(r.id):<9} {r.hostname:<9} {r.pkey:<24} {r.risk_level:<5} "
                f"{r.status:<17} {_ts(r.requested_at):<20} {_ts(r.finished_at):<20} "
                f"{check:<6} {r.reason or r.error or ''}"
            )
    return 0


async def cmd_actions_show(args: argparse.Namespace) -> int:
    async with get_engine().connect() as conn:
        aid = await _resolve_id(conn, "actions", args.id, "action")
        if aid is None:
            return EXIT_NOT_FOUND
        a = (
            await conn.execute(
                text(
                    "SELECT a.*, s.hostname, p.key AS pkey FROM actions a "
                    "JOIN servers s ON s.id = a.server_id JOIN playbooks p ON p.id = a.playbook_id "
                    "WHERE a.id = :id"
                ),
                {"id": aid},
            )
        ).one()
        print(f"action      {a.id}  (short #{short_id(a.id)})")
        print(
            f"server      {a.hostname}   playbook {a.pkey} v{a.playbook_version} ({a.risk_level})"
        )
        print(f"status      {a.status}   phase {a.phase}   steps_issued {a.steps_issued}")
        if a.incident_id:
            print(f"incident    #{short_id(a.incident_id)}   alert #{short_id(a.alert_id)}")
        print(f"requested   {_ts(a.requested_at)} UTC   started {_ts(a.started_at)}   "
              f"finished {_ts(a.finished_at)}")  # fmt: skip
        if a.decided_by:
            print(f"decided by  {a.decided_by} at {_ts(a.approved_at)}")
        print(f"steps       {json.dumps(a.steps, ensure_ascii=False)}")
        if a.post_check:
            print(f"post_check  {json.dumps(a.post_check)}  passed={a.post_check_passed}")
        for k in ("reason", "error"):
            if getattr(a, k):
                print(f"{k:<11} {getattr(a, k)}")
        if a.plan:
            print("plan (dry-run):")
            for e in a.plan:
                print(f"  step {e['step']} {e['type']}: {e['output']}")
        if a.output:
            print(f"output      {a.output}")
        cmds = await conn.execute(
            text(
                "SELECT id, type, dry_run, status, created_at, dispatched_at, finished_at "
                "FROM commands WHERE action_id = :id ORDER BY created_at, id"
            ),
            {"id": aid},
        )
        print("\ncommands:")
        for c in cmds:
            print(f"  #{short_id(c.id)} {c.type:<20} dry_run={c.dry_run!s:<5} {c.status:<17} "
                  f"created={_ts(c.created_at)} finished={_ts(c.finished_at)}")  # fmt: skip
        trail = await conn.execute(
            text(
                "SELECT ts, action, actor_type, actor_id, details FROM audit_logs "
                "WHERE entity_type = 'action' AND entity_id = :id ORDER BY id"
            ),
            {"id": str(aid)},
        )
        print("\naudit trail:")
        for t in trail:
            print(f"  {t.ts.strftime('%H:%M:%S.%f')[:-3]}  {t.action:<26} "
                  f"{t.actor_type}:{t.actor_id}  "
                  f"{json.dumps(t.details, default=str)[:300]}")  # fmt: skip
    return 0


async def cmd_actions_decide(args: argparse.Namespace) -> int:
    approve = args.fn is cmd_actions_approve
    async with get_engine().begin() as conn:
        aid = await _resolve_id(conn, "actions", args.id, "action")
        if aid is None:
            return EXIT_NOT_FOUND
        d = await decide(
            conn, get_settings(), datetime.now(UTC), aid,
            approve=approve, actor_type="system", actor_id="cli",
        )  # fmt: skip
    print(f"{'approve' if approve else 'reject'} {short_id(aid)}: {d.message}")
    return 0 if d.ok else EXIT_EXISTS


async def cmd_actions_approve(args: argparse.Namespace) -> int:
    return await cmd_actions_decide(args)


async def cmd_actions_reject(args: argparse.Namespace) -> int:
    return await cmd_actions_decide(args)


async def cmd_incidents_timeline(args: argparse.Namespace) -> int:
    async with get_engine().connect() as conn:
        iid: UUID | None = None
        if args.id:
            iid = await _resolve_id(conn, "incidents", args.id, "incident")
            if iid is None:
                return EXIT_NOT_FOUND
        rows = await conn.execute(
            text(
                "SELECT * FROM v_incident_timeline WHERE (CAST(:i AS uuid) IS NULL OR "
                "incident_id = :i) ORDER BY detected_at DESC LIMIT :n"
            ),
            {"i": iid, "n": args.limit},
        )
        print(
            f"{'INCIDENT':<9} {'SERVER':<9} {'STATUS':<9} {'FIRST BREACH':<9} {'DETECTED':<9} "
            f"{'ACTION':<9} {'FIXED':<9} {'RESOLVED':<9}  (UTC time of day; s = seconds)  "
            "detect/response/fix/MTTR"
        )
        for r in rows:

            def hm(v: object) -> str:
                return v.strftime("%H:%M:%S") if v else "-"  # type: ignore[attr-defined]

            def sec(v: object) -> str:
                return f"{float(v):.0f}s" if v is not None else "-"  # type: ignore[arg-type]

            print(
                f"{short_id(r.incident_id):<9} {r.hostname:<9} {r.status:<9} "
                f"{hm(r.first_breach_at):<9} {hm(r.detected_at):<9} {hm(r.first_action_at):<9} "
                f"{hm(r.action_succeeded_at):<9} {hm(r.resolved_at):<9}  "
                f"{sec(r.detection_latency_s)}/{sec(r.response_latency_s)}/"
                f"{sec(r.fix_latency_s)}/{sec(r.mttr_s)}"
            )
    return 0


async def cmd_detectors_show(args: argparse.Namespace) -> int:
    async with get_engine().connect() as conn:
        rows = await conn.execute(
            text(
                "SELECT d.detector, s.hostname, d.label, d.n, d.state, d.updated_at, "
                "(SELECT count(*) FROM detector_state b WHERE b.server_id = d.server_id "
                " AND b.metric = d.metric AND b.label = d.label AND b.detector = d.detector "
                " AND b.bucket >= 0) AS buckets "
                "FROM detector_state d JOIN servers s ON s.id = d.server_id "
                "WHERE d.bucket = -1 AND (CAST(:d AS text) IS NULL OR d.detector = :d) "
                "AND (CAST(:h AS text) IS NULL OR s.hostname = :h) "
                "ORDER BY d.detector, s.hostname, d.label"
            ),
            {"d": args.detector, "h": args.hostname},
        )
        print(
            f"{'DETECTOR':<16} {'SERVER':<10} {'LABEL':<10} {'N':>6} {'MEAN':>9} {'STD':>8} "
            f"{'CUSUM':>7} {'BUCKETS':>7} {'FROZEN':<6} LAST SAMPLE (UTC)"
        )
        for r in rows:
            st = r.state
            std = max(st["main"]["var"], 0.0) ** 0.5
            print(
                f"{r.detector:<16} {r.hostname:<10} {r.label or '-':<10} {r.n:>6} "
                f"{st['main']['mean']:>9.2f} {std:>8.2f} {st['score']:>7.2f} {r.buckets:>7} "
                f"{'yes' if st['frozen_since'] else 'no':<6} {(st['last_ts'] or '-')[:19]}"
            )
    return 0


async def cmd_detectors_rebuild(args: argparse.Namespace) -> int:
    from app.analyzer.adaptive.config import AdaptiveConfigError, load_config
    from app.analyzer.adaptive.runner import rebuild_state
    from app.analyzer.lock import acquire_singleton_lock
    from app.analyzer.rules import load_rules

    settings = get_settings()
    engine = get_engine()
    lock = await acquire_singleton_lock(engine)
    if lock is None:
        print("the analyzer is running (it holds the lock); stop it first, then rebuild.")
        return EXIT_INVALID
    try:
        cfg = load_config(
            settings.adaptive_file, frozenset(r.key for r in load_rules(settings.rules_file))
        )
    except AdaptiveConfigError as e:
        print(f"invalid adaptive config: {e}")
        return EXIT_INVALID
    now = datetime.now(UTC)
    detectors = [d for d in cfg.enabled() if args.detector in (None, d.key)]
    if not detectors:
        print("no matching enabled detector")
        return EXIT_NOT_FOUND
    try:
        for det in detectors:
            async with engine.begin() as conn:
                states = await rebuild_state(
                    conn, det, cfg.max_freeze_seconds, settings, now, args.hours
                )
            samples = sum(s.main.n for s in states.values())
            print(f"{det.key}: {len(states)} series rebuilt, {samples} samples accepted")
    finally:
        await lock.close()
    return 0


# ------------------------------------------------------------------------------------ users


async def _audit_user(
    conn: AsyncConnection, action: str, user_id: object, details: dict[str, object]
) -> None:
    await conn.execute(
        text(
            "INSERT INTO audit_logs (actor_type, actor_id, action, entity_type, entity_id, "
            "details) VALUES ('system', 'cli', :a, 'user', :id, CAST(:d AS jsonb))"
        ),
        {"a": action, "id": str(user_id), "d": json.dumps(details)},
    )


def _read_password(args: argparse.Namespace) -> str | None:
    """--password-stdin (scripts) or a hidden prompt asked twice. The password is never an argv
    value (it would show in `ps` and shell history)."""
    min_len = get_settings().min_password_length
    if args.password_stdin:
        password = sys.stdin.readline().rstrip("\n")
    else:
        password = getpass.getpass("Password: ")
        if getpass.getpass("Repeat: ") != password:
            print("error: passwords do not match", file=sys.stderr)
            return None
    if len(password) < min_len:
        print(f"error: password must be at least {min_len} characters", file=sys.stderr)
        return None
    return password


async def cmd_users_add(args: argparse.Namespace) -> int:
    username = args.username.strip().lower()
    if not username:
        print("error: empty username", file=sys.stderr)
        return EXIT_INVALID
    password = _read_password(args)
    if password is None:
        return EXIT_INVALID
    async with get_engine().begin() as conn:
        if await conn.scalar(text("SELECT 1 FROM users WHERE username = :u"), {"u": username}):
            print(f"error: user {username!r} already exists", file=sys.stderr)
            return EXIT_EXISTS
        uid = await conn.scalar(
            text(
                "INSERT INTO users (username, password_hash, role) VALUES (:u, :h, :r) RETURNING id"
            ),
            {"u": username, "h": hash_password(password), "r": args.role},
        )
        await _audit_user(conn, "user.created", uid, {"username": username, "role": args.role})
    print(f"user created: {username} ({args.role})")
    return 0


async def cmd_users_list(_: argparse.Namespace) -> int:
    async with get_engine().connect() as conn:
        rows = await conn.execute(
            text("SELECT username, role, is_active, created_at FROM users ORDER BY username")
        )
        print(f"{'USERNAME':<24} {'ROLE':<9} {'ACTIVE':<7} CREATED (UTC)")
        for r in rows:
            print(
                f"{r.username:<24} {r.role:<9} {'yes' if r.is_active else 'no':<7} "
                f"{_ts(r.created_at)}"
            )
    return 0


async def cmd_users_set_role(args: argparse.Namespace) -> int:
    username = args.username.strip().lower()
    async with get_engine().begin() as conn:
        row = (
            await conn.execute(
                text("SELECT id, role FROM users WHERE username = :u FOR UPDATE"), {"u": username}
            )
        ).first()
        if row is None:
            print(f"error: no user {username!r}", file=sys.stderr)
            return EXIT_NOT_FOUND
        await conn.execute(
            text("UPDATE users SET role = :r WHERE id = :i"), {"r": args.role, "i": row.id}
        )
        await _audit_user(
            conn, "user.role_changed", row.id,
            {"username": username, "from": row.role, "to": args.role},
        )  # fmt: skip
    print(f"{username}: {row.role} -> {args.role} (effective on the next request)")
    return 0


async def cmd_users_disable(args: argparse.Namespace) -> int:
    username = args.username.strip().lower()
    async with get_engine().begin() as conn:
        row = (
            await conn.execute(
                text("SELECT id FROM users WHERE username = :u FOR UPDATE"), {"u": username}
            )
        ).first()
        if row is None:
            print(f"error: no user {username!r}", file=sys.stderr)
            return EXIT_NOT_FOUND
        await conn.execute(text("UPDATE users SET is_active = false WHERE id = :i"), {"i": row.id})
        ended = await delete_user_sessions(conn, row.id)
        await _audit_user(conn, "user.disabled", row.id,
                          {"username": username, "sessions_ended": ended})  # fmt: skip
    print(f"user disabled: {username} ({ended} session(s) ended)")
    return 0


def _print_token(args: argparse.Namespace, headline: str, token: str) -> None:
    if args.quiet:
        print(token)
    else:
        print(headline)
        print(f"token (shown once, store it now): {token}")


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(prog="python -m app.cli")
    top = parser.add_subparsers(dest="group", required=True)
    servers = top.add_parser("servers").add_subparsers(dest="command", required=True)

    add = servers.add_parser("add", help="enroll a server and print its token once")
    add.add_argument("--hostname", required=True)
    add.add_argument("--role")
    add.add_argument("--display-name")
    add.add_argument("--quiet", action="store_true", help="print only the token")
    add.set_defaults(fn=cmd_add)

    servers.add_parser("list").set_defaults(fn=cmd_list)

    rot = servers.add_parser("rotate-token", help="issue a new token (old one stops working)")
    rot.add_argument("--hostname", required=True)
    rot.add_argument("--quiet", action="store_true", help="print only the token")
    rot.set_defaults(fn=cmd_rotate)

    deact = servers.add_parser("deactivate")
    deact.add_argument("--hostname", required=True)
    deact.set_defaults(fn=cmd_deactivate)

    alerts = top.add_parser("alerts").add_subparsers(dest="command", required=True)
    al = alerts.add_parser("list")
    al.add_argument("--state", choices=ALERT_STATES)
    al.add_argument("--limit", type=int, default=50)
    al.set_defaults(fn=cmd_alerts_list)

    incidents = top.add_parser("incidents").add_subparsers(dest="command", required=True)
    il = incidents.add_parser("list")
    il.add_argument("--status", choices=INCIDENT_STATUSES)
    il.add_argument("--limit", type=int, default=50)
    il.set_defaults(fn=cmd_incidents_list)
    ish = incidents.add_parser("show")
    ish.add_argument("id", help="full UUID or short id (last hex chars)")
    ish.set_defaults(fn=cmd_incidents_show)

    commands = top.add_parser("commands").add_subparsers(dest="command", required=True)
    cs = commands.add_parser("send", help="queue a typed command for a server's agent")
    cs.add_argument("--hostname", required=True)
    cs.add_argument("--type", required=True, help=f"one of: {', '.join(sorted(REGISTRY))}")
    cs.add_argument("--params", default="{}", help='JSON object, e.g. \'{"service": "nginx"}\'')
    cs.add_argument("--dry-run", action="store_true", help="agent validates and reports only")
    cs.add_argument("--timeout", type=int, help="per-command timeout in seconds (type default)")
    cs.add_argument("--expires-in", type=int, help="seconds until an undelivered command expires")
    cs.add_argument("--created-by", default="operator-cli")
    cs.set_defaults(fn=cmd_commands_send)
    cl = commands.add_parser("list")
    cl.add_argument("--hostname")
    cl.add_argument("--status", choices=COMMAND_STATUSES)
    cl.add_argument("--limit", type=int, default=30)
    cl.set_defaults(fn=cmd_commands_list)
    csh = commands.add_parser("show")
    csh.add_argument("id", help="full UUID or short id (last hex chars)")
    csh.set_defaults(fn=cmd_commands_show)
    cc = commands.add_parser("cancel", help="cancel a still-queued command")
    cc.add_argument("id", help="full UUID or short id (last hex chars)")
    cc.set_defaults(fn=cmd_commands_cancel)

    ra = servers.add_parser("resume-auto", help="reset the auto-remediation circuit breaker")
    ra.add_argument("--hostname", required=True)
    ra.set_defaults(fn=cmd_resume_auto)

    playbooks = top.add_parser("playbooks").add_subparsers(dest="command", required=True)
    playbooks.add_parser("list").set_defaults(fn=cmd_playbooks_list)
    for name, fn in (("show", cmd_playbooks_show), ("enable", cmd_playbooks_enable),
                     ("disable", cmd_playbooks_disable)):  # fmt: skip
        sp = playbooks.add_parser(name)
        sp.add_argument("key")
        sp.set_defaults(fn=fn)

    actions = top.add_parser("actions").add_subparsers(dest="command", required=True)
    acl = actions.add_parser("list")
    acl.add_argument("--status", choices=ACTION_STATUSES)
    acl.add_argument("--hostname")
    acl.add_argument("--limit", type=int, default=30)
    acl.set_defaults(fn=cmd_actions_list)
    for name, fn in (("show", cmd_actions_show), ("approve", cmd_actions_approve),
                     ("reject", cmd_actions_reject)):  # fmt: skip
        sp = actions.add_parser(name)
        sp.add_argument("id", help="full UUID or short id (last hex chars)")
        sp.set_defaults(fn=fn)

    itl = incidents.add_parser("timeline", help="thesis metrics: v_incident_timeline")
    itl.add_argument("id", nargs="?", help="full UUID or short id (default: latest incidents)")
    itl.add_argument("--limit", type=int, default=10)
    itl.set_defaults(fn=cmd_incidents_timeline)
    detectors = top.add_parser("detectors").add_subparsers(dest="command", required=True)
    ds = detectors.add_parser("show", help="adaptive baselines (detector_state)")
    ds.add_argument("--detector")
    ds.add_argument("--hostname")
    ds.set_defaults(fn=cmd_detectors_show)
    dr = detectors.add_parser("rebuild", help="recompute baselines from metric_samples history")
    dr.add_argument("--hours", type=float, default=24.0)
    dr.add_argument("--detector")
    dr.set_defaults(fn=cmd_detectors_rebuild)

    users = top.add_parser("users").add_subparsers(dest="command", required=True)
    ua = users.add_parser("add", help="create a dashboard user (the first admin is made here)")
    ua.add_argument("--username", required=True)
    ua.add_argument("--role", required=True, choices=USER_ROLES)
    ua.add_argument("--password-stdin", action="store_true", help="read the password from stdin")
    ua.set_defaults(fn=cmd_users_add)
    users.add_parser("list").set_defaults(fn=cmd_users_list)
    usr = users.add_parser("set-role")
    usr.add_argument("--username", required=True)
    usr.add_argument("--role", required=True, choices=USER_ROLES)
    usr.set_defaults(fn=cmd_users_set_role)
    ud = users.add_parser("disable")
    ud.add_argument("--username", required=True)
    ud.set_defaults(fn=cmd_users_disable)
    register_assistant(top)
    return parser


async def _run(argv: list[str] | None) -> int:
    args = build_parser().parse_args(argv)
    try:
        code: int = await args.fn(args)
        return code
    finally:
        await dispose_engine()


def main(argv: list[str] | None = None) -> None:
    sys.exit(asyncio.run(_run(argv)))


if __name__ == "__main__":
    main()
