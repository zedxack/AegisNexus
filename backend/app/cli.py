"""Operator CLI (no user auth/API yet):

    uv run python -m app.cli servers add --hostname web-01 --role web [--display-name ..]
    uv run python -m app.cli servers list
    uv run python -m app.cli servers rotate-token --hostname web-01
    uv run python -m app.cli servers deactivate --hostname web-01

Tokens are printed once; only their SHA-256 hash is stored. Every change writes audit_logs.
"""

import argparse
import asyncio
import json
import secrets
import sys

from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncConnection

from app.api.v1.ingest import hash_token
from app.db.session import dispose_engine, get_engine

EXIT_NOT_FOUND = 3
EXIT_EXISTS = 2


async def _audit(conn: AsyncConnection, action: str, server_id: str, details: dict) -> None:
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
    return parser


async def _run(argv: list[str] | None) -> int:
    args = build_parser().parse_args(argv)
    try:
        return await args.fn(args)
    finally:
        await dispose_engine()


def main(argv: list[str] | None = None) -> None:
    sys.exit(asyncio.run(_run(argv)))


if __name__ == "__main__":
    main()
