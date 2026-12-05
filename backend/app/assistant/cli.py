"""`python -m app.cli assistant ...` (host operator console).

  ask "QUESTION" [--as USER] [--session ID] [--json]   stream one question (same path as the API)
  proposals list [--status S]                           proposals (expired ones are marked first)
  proposals accept|reject ID [--as USER]                the responder's path, like the API
  warmup                                                fill the model's system-prompt cache
  db-role                                               apply ASSISTANT_DB_PASSWORD to the role

Without --as the CLI acts as the host operator (actor `cli`, role admin), like
`actions approve`; with --as it acts as that dashboard user and with that user's role.
"""

import argparse
import contextlib
import json
import sys
import time
from typing import Any
from uuid import UUID

from sqlalchemy import text

from app.assistant import proposals, service
from app.assistant.dbrole import alter_login_sql
from app.assistant.proposals import Actor, ProposalError
from app.assistant.service import AssistantError
from app.auth.deps import utcnow
from app.core.config import get_settings
from app.db.session import get_engine


async def _actor(username: str | None) -> Actor | None:
    if username is None:
        return Actor("system", "cli", "admin")
    async with get_engine().connect() as conn:
        u = (
            await conn.execute(
                text("SELECT id, username, role, is_active FROM users WHERE username = :u"),
                {"u": username},
            )
        ).one_or_none()
    if u is None or not u.is_active:
        print(f"no active user {username!r}", file=sys.stderr)
        return None
    return Actor("user", u.username, u.role, u.id)


def _fmt_metrics(m: dict[str, Any]) -> str:
    def f(k: str) -> str:
        v = m.get(k)
        return "-" if v is None else f"{v:.1f}s"

    return (
        f"ttft {f('ttft_s')} | first step {f('first_step_s')} | total {f('total_s')} | "
        f"queue {f('queue_wait_s')} | model steps {m.get('model_steps')} | "
        f"tool calls {m.get('tool_calls')} | tool tokens {m.get('tool_tokens')}"
    )


async def cmd_ask(args: argparse.Namespace) -> int:
    actor = await _actor(args.as_user)
    if actor is None:
        return 1
    settings, engine, now = get_settings(), get_engine(), utcnow()
    t0 = time.monotonic()
    try:
        prepared = await service.prepare(
            engine,
            settings,
            now,
            actor,
            args.question,
            UUID(args.session) if args.session else None,
            "cli",
        )
    except AssistantError as e:
        print(f"refused ({e.status}): {e.detail}", file=sys.stderr)
        return 2
    done: dict[str, Any] = {}
    wall: dict[str, float] = {}
    streaming = False
    async with contextlib.aclosing(service.run(prepared, now)) as stream:
        async for ev in stream:
            el = time.monotonic() - t0
            if ev.kind == "status":
                print(f"[{el:6.1f}s] {ev.data['label']}", file=sys.stderr)
            elif ev.kind == "step":
                wall.setdefault("first_step_wall_s", round(el, 3))
                print(
                    f"[{el:6.1f}s] {ev.data['n']}. {ev.data['label']} "
                    f"({ev.data['tool']} {json.dumps(ev.data['args'], ensure_ascii=False)})",
                    file=sys.stderr,
                )
            elif ev.kind == "token":
                if not streaming:
                    wall.setdefault("ttft_wall_s", round(el, 3))
                    print(f"[{el:6.1f}s] javob:", file=sys.stderr)
                    streaming = True
                print(ev.data["text"], end="", flush=True)
            elif ev.kind == "done":
                done = ev.data
    if streaming:
        print()
    wall["total_wall_s"] = round(time.monotonic() - t0, 3)
    if not streaming or done.get("status") != "ok":
        print(done.get("answer", ""))
    print(
        f"--- status {done.get('status')} | citations {done.get('citations')} | "
        f"flags {done.get('flags')}",
        file=sys.stderr,
    )
    if done.get("hypotheses"):
        print(
            f"--- hypotheses {json.dumps(done['hypotheses'], ensure_ascii=False)}", file=sys.stderr
        )
    if done.get("proposals"):
        print(
            f"--- proposals {done['proposals']} (accept: python -m app.cli assistant "
            "proposals accept ID)",
            file=sys.stderr,
        )
    print(
        f"--- {_fmt_metrics(done.get('metrics', {}))} | session {done.get('session_id')}",
        file=sys.stderr,
    )
    if args.json:
        print(json.dumps({**done, "wall": wall}, ensure_ascii=False, default=str))
    return 0 if done.get("status") in ("ok", "refused") else 3


async def cmd_proposals_list(args: argparse.Namespace) -> int:
    rows = await proposals.list_proposals(get_engine(), utcnow(), args.status, args.limit)
    print(
        f"{'id':<36} {'status':<9} {'risk':<4} {'playbook':<22} {'host':<10} "
        f"{'outcome':<16} {'created (UTC)':<19} reason"
    )
    for r in rows:
        print(
            f"{r['id']!s:<36} {r['status']:<9} {r['risk_level'] or '-':<4} "
            f"{r['playbook_key']:<22} {r['hostname']:<10} {r['outcome'] or '-':<16} "
            f"{r['created_at']:%Y-%m-%d %H:%M:%S} {r['reason'][:60]}"
        )
    return 0


async def _decide(args: argparse.Namespace, verb: str) -> int:
    actor = await _actor(args.as_user)
    if actor is None:
        return 1
    engine, now = get_engine(), utcnow()
    try:
        if verb == "reject":
            await proposals.reject(engine, now, UUID(args.id), actor)
            print("rejected")
            return 0
        res = await proposals.accept(engine, get_settings(), now, UUID(args.id), actor)
    except ProposalError as e:
        print(f"refused ({e.status}): {e.detail}", file=sys.stderr)
        return 2
    print(
        f"accepted: outcome {res.outcome}, action {res.action_id} ({res.action_status}), "
        f"risk {res.risk_level}"
    )
    if res.action_status == "pending_approval":
        print("L3: approve it with `python -m app.cli actions approve ID` (or web/Telegram)")
    return 0


async def cmd_proposals_accept(args: argparse.Namespace) -> int:
    return await _decide(args, "accept")


async def cmd_proposals_reject(args: argparse.Namespace) -> int:
    return await _decide(args, "reject")


async def cmd_warmup(_: argparse.Namespace) -> int:
    settings = get_settings()
    t0 = time.monotonic()
    try:
        info = await service.warmup(settings, get_engine())
    except Exception as e:  # report and fail: make assistant-up shows this
        print(f"assistant warm-up failed: {type(e).__name__}: {e}", file=sys.stderr)
        return 1
    print(
        f"assistant warm-up: system prompt {info['system_prompt_tokens']} tokens, processed "
        f"{info['prompt_n']} / from cache {info['cache_n']}, {time.monotonic() - t0:.1f} s; "
        f"{settings.assistant_name} is ready (ASSISTANT_ENABLED={settings.assistant_enabled})"
    )
    return 0


async def cmd_db_role(_: argparse.Namespace) -> int:
    """Re-applies the password from the environment (never printed) to the read-only role."""
    s = get_settings()
    if s.assistant_db_password is None:
        print("ASSISTANT_DB_PASSWORD is empty: role left as it is", file=sys.stderr)
        return 1
    sql = alter_login_sql(s.assistant_db_user, s.assistant_db_password.get_secret_value())
    async with get_engine().begin() as conn:
        await conn.exec_driver_sql(sql)  # only the SCRAM verifier is in the statement
    print(f"role {s.assistant_db_user}: password applied from ASSISTANT_DB_PASSWORD")
    return 0


def register(top: Any) -> None:
    grp = top.add_parser("assistant", help="local LLM assistant (ADR 0011)")
    sub = grp.add_subparsers(dest="command", required=True)
    ask = sub.add_parser("ask", help="ask one question (streams steps and the answer)")
    ask.add_argument("question")
    ask.add_argument("--as", dest="as_user", help="act as this dashboard user (and its role)")
    ask.add_argument("--session", help="continue this session id")
    ask.add_argument("--json", action="store_true", help="print the final result as JSON")
    ask.set_defaults(fn=cmd_ask)
    props = sub.add_parser("proposals").add_subparsers(dest="pcommand", required=True)
    pl = props.add_parser("list")
    pl.add_argument("--status", choices=["pending", "accepted", "rejected", "expired"])
    pl.add_argument("--limit", type=int, default=30)
    pl.set_defaults(fn=cmd_proposals_list)
    for name, fn in (("accept", cmd_proposals_accept), ("reject", cmd_proposals_reject)):
        sp = props.add_parser(name)
        sp.add_argument("id")
        sp.add_argument("--as", dest="as_user", help="act as this dashboard user")
        sp.set_defaults(fn=fn)
    sub.add_parser("warmup", help="fill the model's prompt cache").set_defaults(fn=cmd_warmup)
    sub.add_parser("db-role", help="apply ASSISTANT_DB_PASSWORD").set_defaults(fn=cmd_db_role)
