"""Operator CLI (no user auth/API yet):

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

Tokens are printed once; only their SHA-256 hash is stored. Every change writes audit_logs.
"""

import argparse
import asyncio
import json
import secrets
import sys

from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncConnection

from app.analyzer.messages import fmt_duration, short_id
from app.api.v1.ingest import hash_token
from app.core.config import get_settings
from app.db.session import dispose_engine, get_engine
from app.models.alert import ALERT_STATES
from app.models.command import COMMAND_STATUSES
from app.models.incident import INCIDENT_STATUSES
from app.services.command_types import REGISTRY, CommandValidationError
from app.services.commands import ServerNotFoundError, create_command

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
