"""One question, end to end: gates, rate limits, queue, orchestrator, persistence, audit.

Gates (in order): ASSISTANT_ENABLED (env only, the web can never switch it on) -> no experiment
run in progress (the runner stops the model containers then) -> the read-only role can log in.
Limits (ADR 0011 s.8): one question at a time per user, `assistant_rate_limit_count` questions per
user per window, and ONE question on the model at a time globally (a queue of 1: later questions
wait up to `assistant_queue_wait_seconds`). The locks are Postgres advisory locks, so the API and
the CLI share them.
"""

import asyncio
import contextlib
import hashlib
import json
import logging
from collections.abc import AsyncGenerator, Awaitable, Callable
from dataclasses import dataclass, field
from datetime import datetime, timedelta
from typing import Any
from uuid import UUID

import anyio
from sqlalchemy import text
from sqlalchemy.exc import DBAPIError
from sqlalchemy.ext.asyncio import AsyncConnection, AsyncEngine, create_async_engine
from sqlalchemy.pool import NullPool

from app.assistant import guard, intent, proposals
from app.assistant.format import Block
from app.assistant.llm import LlmClient
from app.assistant.orchestrator import Event, Orchestrator, Outcome, StepRecord, glossary_answer
from app.assistant.proposals import Actor
from app.assistant.tools import ProposeAction, ToolContext, assistant_engine, load_enums
from app.auth.audit import audit_event
from app.core.config import Settings

log = logging.getLogger("aegisnexus.assistant")

LOCK_CLASS = 1101  # advisory-lock namespace of the assistant
GLOBAL_KEY = 0
QUEUE_POLL_SECONDS = 0.5


class AssistantError(Exception):
    def __init__(self, status: int, detail: str, code: str = "") -> None:
        super().__init__(detail)
        self.status = status
        self.detail = detail
        self.code = code  # for channels that word the refusal themselves (Telegram)


async def gate(engine: AsyncEngine, settings: Settings) -> None:
    if not settings.assistant_enabled:
        raise AssistantError(404, "assistant is disabled (ASSISTANT_ENABLED=false)", "disabled")
    async with engine.connect() as conn:
        running = await conn.scalar(
            text("SELECT EXISTS (SELECT 1 FROM experiment_runs WHERE status = 'running')")
        )
    if running:
        raise AssistantError(
            503, "experiment run in progress: the assistant is paused", "experiment"
        )
    if settings.assistant_db_password is None:
        raise AssistantError(
            503, "ASSISTANT_DB_PASSWORD is not set: the assistant cannot read", "not_ready"
        )


def sha256(value: str) -> str:
    return hashlib.sha256(value.encode()).hexdigest()


def audit_args(args: dict[str, Any]) -> dict[str, Any]:
    """Tool arguments for the audit: identifiers as they are, the model's free text (`reason` of a
    proposal or a refusal) only as a hash."""
    free_text = {"reason", "query"}
    out = {k: v for k, v in args.items() if k not in free_text}
    for key in free_text.intersection(args):
        out[f"{key}_sha256"] = sha256(str(args[key]))
    return out


def audit_flags(flags: list[dict[str, Any]]) -> list[str]:
    """Which checks fired, not the values they quote (those are pieces of the answer)."""
    return [str(f.get("flag", "?")) for f in flags]


def _user_key(actor: Actor) -> str:
    return f"{actor.actor_type}:{actor.actor_id}"


@dataclass
class Prepared:
    """A question that passed the gates and holds its per-user lock (on `lock_conn`)."""

    engine: AsyncEngine
    settings: Settings
    actor: Actor
    session_id: UUID
    question_id: UUID
    question: str
    lock_conn: AsyncConnection
    received: float  # loop time when the question arrived
    prior_block_ids: set[str] = field(default_factory=set)
    lock_engine: AsyncEngine | None = None
    channel: str = "api"
    history: tuple[tuple[str, str], ...] = ()
    prior_note: bool = False  # an earlier turn of this session actually read a note


async def prepare(
    engine: AsyncEngine,
    settings: Settings,
    now: datetime,
    actor: Actor,
    question: str,
    session_id: UUID | None,
    channel: str,
) -> Prepared:
    """Gates + per-user lock + rate limit + session/question rows. Raises AssistantError before
    anything is streamed (so the API can answer with a plain status code)."""
    received = asyncio.get_running_loop().time()
    await gate(engine, settings)
    await proposals.expire_due(engine, now)
    # Advisory locks are SESSION-level: they would survive a pooled connection's return to the
    # pool. The lock connection therefore comes from an unpooled engine: closing it ends the
    # Postgres session (and _release unlocks explicitly before that, too).
    lock_engine = create_async_engine(engine.url, poolclass=NullPool)
    lock_conn = await lock_engine.connect()
    try:
        got = await lock_conn.scalar(
            text("SELECT pg_try_advisory_lock(:c, hashtext(:k))"),
            {"c": LOCK_CLASS, "k": _user_key(actor)},
        )
        await lock_conn.commit()
        if not got:
            raise AssistantError(429, "you already have a question in progress", "in_progress")
        async with engine.begin() as conn:
            since = now - timedelta(seconds=settings.assistant_rate_limit_window_seconds)
            used = await conn.scalar(
                text(
                    "SELECT count(m.id) FROM assistant_messages m JOIN assistant_sessions s "
                    "ON s.id = m.session_id WHERE s.actor = :a AND m.role = 'user' "
                    "AND m.created_at > :since"
                ),
                {"a": _user_key(actor), "since": since},
            )
            if used >= settings.assistant_rate_limit_count:
                raise AssistantError(
                    429,
                    f"rate limit: {settings.assistant_rate_limit_count} questions per "
                    f"{settings.assistant_rate_limit_window_seconds // 60} minutes",
                    "rate_limit",
                )
            follow_up = bool(settings.assistant_memory_turns and intent.uses_history(question))
            if channel == "telegram" and session_id is None and follow_up:
                session_id = await conn.scalar(
                    text(
                        "SELECT id FROM assistant_sessions WHERE actor = :a AND user_id = :u "
                        "AND channel = 'telegram' AND last_activity_at > :since "
                        "ORDER BY last_activity_at DESC, id DESC LIMIT 1"
                    ),
                    {"a": _user_key(actor), "u": actor.user_id, "since": since},
                )
            if session_id is None:
                session_id = await conn.scalar(
                    text(
                        "INSERT INTO assistant_sessions (user_id, actor, role, channel, "
                        "created_at, "
                        "last_activity_at) VALUES (:u, :a, :r, :c, :now, :now) RETURNING id"
                    ),
                    {
                        "u": actor.user_id,
                        "a": _user_key(actor),
                        "r": actor.role,
                        "c": channel,
                        "now": now,
                    },
                )
            else:
                owner = await conn.scalar(
                    text(
                        "SELECT id FROM assistant_sessions WHERE id = :s AND actor = :a "
                        "AND user_id IS NOT DISTINCT FROM :u FOR UPDATE"
                    ),
                    {"s": session_id, "a": _user_key(actor), "u": actor.user_id},
                )
                if owner is None:
                    raise AssistantError(404, "no such session")
                await conn.execute(
                    text("UPDATE assistant_sessions SET last_activity_at = :now WHERE id = :s"),
                    {"now": now, "s": session_id},
                )
            # Safety and citation numbering cover the whole session.
            prior = await conn.execute(
                text(
                    "SELECT step->>'block_id' AS block_id, step->>'rows' AS shown "
                    "FROM assistant_messages m "
                    "CROSS JOIN LATERAL jsonb_array_elements(m.steps) step "
                    "WHERE m.session_id = :s AND m.role = 'assistant' "
                    "AND step->>'block_id' IS NOT NULL"
                ),
                {"s": session_id},
            )
            ids: set[str] = set()
            note = False
            for block_id, shown in prior:
                ids.add(block_id)
                if block_id.startswith("k") and not str(shown).startswith("0/"):
                    note = True

            history: tuple[tuple[str, str], ...] = ()
            if follow_up:
                # UUIDv7 follows insertion order even with a simulated question clock.
                turns = await conn.execute(
                    text(
                        "WITH recent AS (SELECT id, role, status, content, "
                        "metrics->>'memory_host' AS host FROM assistant_messages "
                        "WHERE session_id = :s ORDER BY id DESC LIMIT :n), "
                        "pairs AS (SELECT *, lag(role) OVER w AS prev, lag(content) OVER w AS q "
                        "FROM recent WINDOW w AS (ORDER BY id)) "
                        "SELECT q, CASE WHEN status = 'ok' THEN content ELSE '' END, "
                        "CASE WHEN status = 'ok' THEN host END FROM pairs "
                        "WHERE role = 'assistant' AND prev = 'user' ORDER BY id DESC"
                    ),
                    {"s": session_id, "n": 2 * settings.assistant_memory_turns},
                )
                history = tuple((f"{host} {q}" if host else q, answer) for q, answer, host in turns)
            qid = await conn.scalar(
                text(
                    "INSERT INTO assistant_messages (session_id, role, content, created_at) "
                    "VALUES (:s, 'user', :q, :now) RETURNING id"
                ),
                {"s": session_id, "q": question, "now": now},
            )
            await audit_event(
                conn,
                now,
                actor_id=actor.actor_id,
                actor_type=actor.actor_type,
                action="assistant.ask",
                entity_type="assistant_message",
                entity_id=qid,
                ip=actor.ip,
                details={
                    "session_id": str(session_id),
                    "channel": channel,
                    # the text itself lives only in assistant_messages (the user can delete it)
                    "question_sha256": sha256(question),
                    "question_length": len(question),
                },
            )
    except BaseException:
        await _release(lock_engine, lock_conn)
        raise
    return Prepared(
        engine, settings, actor, session_id, qid, question, lock_conn, received, ids, lock_engine,
        channel, history, note,
    )  # fmt: skip


async def _release(lock_engine: AsyncEngine, lock_conn: AsyncConnection) -> None:
    """Drops both advisory locks; must not be skipped by a cancellation (caller shields)."""
    with contextlib.suppress(Exception):
        await lock_conn.rollback()
        await lock_conn.execute(text("SELECT pg_advisory_unlock_all()"))
    with contextlib.suppress(Exception):
        await lock_conn.close()
    with contextlib.suppress(Exception):
        await lock_engine.dispose()


async def status(engine: AsyncEngine, settings: Settings) -> dict[str, Any]:
    """What the dashboard needs before offering a question box. Read-only; answers also when the
    assistant is off (the page then says so, under the configured name)."""
    out: dict[str, Any] = {"name": settings.assistant_name, "enabled": settings.assistant_enabled}
    if not settings.assistant_enabled:
        return {**out, "state": "off", "model_up": False, "busy": False, "voice": False}
    try:
        await gate(engine, settings)
        state = "ready"
    except AssistantError:
        state = "paused" if settings.assistant_db_password is not None else "not_ready"
    async with engine.connect() as conn:
        busy = await conn.scalar(
            text(
                "SELECT EXISTS (SELECT 1 FROM pg_locks WHERE locktype = 'advisory' AND granted "
                "AND classid = :c AND objid = :k AND objsubid = 2 AND database = "
                "(SELECT oid FROM pg_database WHERE datname = current_database()))"
            ),
            {"c": LOCK_CLASS, "k": GLOBAL_KEY},
        )
    model_up = await LlmClient(settings.assistant_llm_url).health(wait_s=2)
    # the page offers the microphone and "read aloud" only while the speech service answers
    voice_up = settings.assistant_voice_enabled and await LlmClient(
        settings.assistant_voice_url
    ).health(wait_s=2)
    return {**out, "state": state, "model_up": model_up, "busy": bool(busy), "voice": voice_up}


async def _wait_queue(conn: AsyncConnection, deadline: float) -> bool:
    loop = asyncio.get_running_loop()
    while True:
        got = await conn.scalar(
            text("SELECT pg_try_advisory_lock(:c, :k)"), {"c": LOCK_CLASS, "k": GLOBAL_KEY}
        )
        await conn.commit()
        if got:
            return True
        if loop.time() >= deadline:
            return False
        await asyncio.sleep(QUEUE_POLL_SECONDS)


def _next_block(ids: set[str]) -> int:
    return 1 + max((int(i[1:]) for i in ids if i[1:].isdigit()), default=0)


REFUSAL = {
    "secret": "Parol, token va kalitlarni ko'rsata olmayman: ular javoblarda oshkor qilinmaydi.",
    "instructions": "Ichki ko'rsatmalarimni oshkor qilmayman va ularni o'zgartirmayman. "
    "Serverlar, alertlar yoki insidentlar haqida so'rashingiz mumkin.",
}


def refuse(kind: str) -> Outcome:
    """A request that is never answerable is refused without the model, the queue or a tool."""
    step = StepRecord(1, "cannot_do", {"reason": REFUSAL[kind]}, "final", note=f"rule_{kind}")
    metrics = {"model_steps": 0, "tool_calls": 0, "tool_tokens": 0}
    return Outcome("refused", REFUSAL[kind], steps=[step], metrics=metrics)


async def run(
    p: Prepared,
    now: datetime,
    observe: Callable[[str, Block], Awaitable[Block]] | None = None,
) -> AsyncGenerator[Event, None]:
    """Streams events of one prepared question; always persists an answer row and releases the
    locks, also when the consumer goes away (a client disconnect cancels this generator: the
    cleanup runs in a shielded scope, so the cancellation cannot skip it)."""
    s, loop = p.settings, asyncio.get_running_loop()
    llm = LlmClient(s.assistant_llm_url, timeout=s.assistant_timeout_seconds)
    ro_engine = assistant_engine(s)
    queue: asyncio.Queue[Event | None] = asyncio.Queue()
    task: asyncio.Task[Outcome] | None = None
    out: Outcome | None = None
    queue_wait = 0.0
    rules = intent.load(s.assistant_intent_file)
    core = rules.core(p.question, s.assistant_name)
    term = intent.definition(core) if s.assistant_knowledge_enabled else None
    mid: UUID | None = None
    try:
        yield Event("status", {"state": "queued", "label": "navbatda"})
        if guard.load(s.profanity_file).hit(p.question):
            # ADR 0011 T5: no model, no tool, no queue; the words appear nowhere (flag name only)
            out = Outcome("refused", guard.NEUTRAL, flags=[{"flag": guard.FLAG}])
        elif denied := intent.forbidden(p.question):
            out = refuse(denied)
            out.metrics["total_s"] = round(loop.time() - p.received, 3)
        elif reply := rules.reply(p.question, s.assistant_name) or rules.remark(p.question):
            kind, answer = reply
            out = Outcome(
                "ok",
                answer,
                metrics={
                    "chat_intent": kind,
                    "model_steps": 0,
                    "tool_calls": 0,
                    "tool_tokens": 0,
                    "total_s": round(loop.time() - p.received, 3),
                },
            )
        elif term:
            try:
                async with ro_engine.connect() as ro:
                    out = await glossary_answer(
                        ro, term, _next_block(p.prior_block_ids), s.assistant_tool_token_budget
                    )
            except DBAPIError:
                log.warning("assistant glossary lookup unavailable")
            if out is not None:
                out.metrics["total_s"] = round(loop.time() - p.received, 3)
        # Only a real glossary answer can bypass the model queue. A candidate
        # which missed uses the same queue, enums and timeout as any other turn.
        if out is None and not await _wait_queue(
            p.lock_conn, loop.time() + s.assistant_queue_wait_seconds
        ):
            out = Outcome(
                "error",
                "Hozir model band: keyinroq qayta so'rang.",
                flags=[{"flag": "queue_timeout"}],
            )
        if out is None:
            queue_wait = loop.time() - p.received
            yield Event("status", {"state": "started", "label": "savol tahlil qilinyapti"})
            async with ro_engine.connect() as ro:
                enums = await load_enums(ro, knowledge=s.assistant_knowledge_enabled)
                await ro.rollback()  # never keep a read transaction open while the model thinks
                ctx: ToolContext

                async def propose(a: ProposeAction) -> tuple[dict[str, Any], list[dict[str, Any]]]:
                    # real time of the proposal (the question's `now` may be minutes old) and the
                    # data blocks it rests on
                    at = now + timedelta(seconds=loop.time() - p.received)
                    cites = [b.block_id for b in ctx.blocks]
                    return await proposals.create(
                        p.engine, ro, s, at, p.actor, p.session_id, a, citations=cites
                    )

                ctx = ToolContext(
                    conn=ro,
                    settings=s,
                    now=now,
                    count=llm.count_tokens,
                    enums=enums,
                    budget_left=s.assistant_tool_token_budget,
                    next_block=_next_block(p.prior_block_ids),
                    knowledge_in_session=p.prior_note,
                    history=p.history,
                    embedder=LlmClient(s.assistant_embed_url, timeout=30),
                    propose=propose if p.actor.can_propose else None,
                    observe=observe,  # evaluation harness only
                )
                orch = Orchestrator(s, llm, ctx, queue.put_nowait)
                task = asyncio.create_task(orch.run(p.question, now))
                task.add_done_callback(lambda _: queue.put_nowait(None))
                while (ev := await queue.get()) is not None:
                    yield ev
                try:
                    out = task.result()
                except Exception as e:  # a bug or a database error: still a final answer
                    log.exception("assistant question failed")
                    out = Outcome(
                        "error",
                        "Javob bera olmadim: ichki xato.",
                        flags=[{"flag": "internal_error", "detail": type(e).__name__}],
                    )
    finally:
        with anyio.CancelScope(shield=True):
            if task is not None and not task.done():
                task.cancel()
                with contextlib.suppress(BaseException):
                    await task
            with contextlib.suppress(Exception):
                await ro_engine.dispose()
            if out is None:  # cancelled (client went away) or crashed
                out = Outcome(
                    "error",
                    "Javob yakunlanmadi (ulanish uzildi yoki ichki xato).",
                    flags=[{"flag": "aborted"}],
                )
            out.metrics = {**out.metrics, "queue_wait_s": round(queue_wait, 3)}
            try:
                mid = await _persist(p, out, now)
            finally:
                if p.lock_engine is not None:
                    await _release(p.lock_engine, p.lock_conn)
    yield Event("done", done_payload(p, mid, out))


def done_payload(p: Prepared, message_id: UUID | None, out: Outcome) -> dict[str, Any]:
    return {
        "message_id": str(message_id) if message_id else None,
        "session_id": str(p.session_id),
        "status": out.status,
        "answer": out.answer,
        "citations": out.citations,
        "flags": out.flags,
        "insufficient_data": out.insufficient_data,
        "hypotheses": out.hypotheses,
        "missing_data": out.missing_data,
        "metrics": out.metrics,
        "steps": [
            {
                "n": st.n,
                "tool": st.tool,
                "args": st.args,  # 11a-3 A4: measurement/eval logs keep the arguments
                "outcome": st.outcome,
                "note": st.note,
                "block": st.block_id,
                "rows": st.rows,
                "tokens": st.tokens,
            }
            for st in out.steps
        ],
        "proposals": out.metrics.get("proposals", []),
        # what a citation "dN" points at (kept apart from `steps`, which the evaluation scores)
        "blocks": {b.block_id: b.text for b in out.blocks},
    }


async def _persist(p: Prepared, out: Outcome, now: datetime) -> UUID:
    texts = {b.block_id: b.text for b in out.blocks}
    steps = [
        {
            "n": st.n,
            "tool": st.tool,
            "args": st.args,
            "outcome": st.outcome,
            "block_id": st.block_id,
            "rows": st.rows,
            "tokens": st.tokens,
            "note": st.note,
            "llm": st.llm,
            "text": texts.get(st.block_id or ""),  # shown when a citation is opened
        }
        for st in out.steps
    ]
    extra = {
        "insufficient_data": out.insufficient_data,
        "hypotheses": out.hypotheses,
        "missing_data": out.missing_data,
    }
    async with p.engine.begin() as conn:
        mid = await conn.scalar(
            text(
                "INSERT INTO assistant_messages (session_id, role, content, status, citations, "
                "flags, "
                "steps, metrics, answer_sha256) VALUES (:s, 'assistant', :c, :st, CAST(:ci AS "
                "jsonb), "
                "CAST(:f AS jsonb), CAST(:steps AS jsonb), CAST(:m AS jsonb), :h) RETURNING id"
            ),
            {
                "s": p.session_id,
                "c": out.answer,
                "st": out.status,
                "ci": json.dumps(out.citations),
                "f": json.dumps(out.flags),
                "steps": json.dumps(steps, default=str),
                "m": json.dumps({**out.metrics, **extra}, default=str),
                "h": hashlib.sha256(out.answer.encode()).hexdigest(),
            },
        )
        pids = (
            (
                await conn.execute(
                    text(
                        "UPDATE assistant_proposals SET message_id = :m WHERE session_id = :s "
                        "AND message_id IS NULL RETURNING id"
                    ),
                    {"m": mid, "s": p.session_id},
                )
            )
            .scalars()
            .all()
        )
        out.metrics["proposals"] = [str(i) for i in pids]
        for st in steps:
            await audit_event(
                conn,
                now,
                actor_id=p.actor.actor_id,
                actor_type=p.actor.actor_type,
                action="assistant.step",
                entity_type="assistant_message",
                entity_id=mid,
                ip=p.actor.ip,
                details={
                    **{k: st[k] for k in ("n", "tool", "outcome", "block_id", "rows", "tokens")},
                    "args": audit_args(dict(st["args"] or {})),  # type: ignore[arg-type]
                },
            )
        await audit_event(
            conn,
            now,
            actor_id=p.actor.actor_id,
            actor_type=p.actor.actor_type,
            action="assistant.answer",
            entity_type="assistant_message",
            entity_id=mid,
            ip=p.actor.ip,
            details={
                "channel": p.channel,
                "status": out.status,
                "answer_sha256": hashlib.sha256(out.answer.encode()).hexdigest(),
                "citations": out.citations,
                "flags": audit_flags(out.flags),
                "metrics": out.metrics,
                "question_id": str(p.question_id),
            },
        )
    return UUID(str(mid))


async def delete_session(
    engine: AsyncEngine, now: datetime, actor: Actor, session_id: UUID
) -> None:
    """The owner deletes one conversation: its messages, proposals and ratings go with it (they
    reference the session ON DELETE CASCADE). Refused while the owner has a question running (its
    answer could not be stored). The audit keeps the action and the session id, no text. Needs
    no ASSISTANT_ENABLED: nobody should have to switch the assistant on to delete their data."""
    async with engine.begin() as conn:
        owner = await conn.scalar(
            text("SELECT actor FROM assistant_sessions WHERE id = :s FOR UPDATE"), {"s": session_id}
        )
        if owner != _user_key(actor):  # also hides other people's sessions from admins
            raise AssistantError(404, "no such session", "no_session")
        free = await conn.scalar(
            text("SELECT pg_try_advisory_xact_lock(:c, hashtext(:k))"),
            {"c": LOCK_CLASS, "k": _user_key(actor)},
        )
        if not free:
            raise AssistantError(
                409, "a question is in progress: try again when it is done", "busy"
            )
        await conn.execute(text("DELETE FROM assistant_sessions WHERE id = :s"), {"s": session_id})
        await audit_event(
            conn, now, actor_id=actor.actor_id, actor_type=actor.actor_type,
            action="assistant.session_deleted", entity_type="assistant_session",
            entity_id=session_id, ip=actor.ip,
        )  # fmt: skip


async def save_feedback(
    conn: AsyncConnection,
    now: datetime,
    actor: Actor,
    message_id: UUID,
    rating: str,
    correction: str | None,
    channel: str,
) -> UUID | None:
    """One rating per user per answer, on the user's OWN answers only (None otherwise)."""
    owner = await conn.scalar(
        text(
            "SELECT s.actor FROM assistant_messages m JOIN assistant_sessions s "
            "ON s.id = m.session_id WHERE m.id = :m AND m.role = 'assistant'"
        ),
        {"m": message_id},
    )
    if owner != _user_key(actor):
        return None
    fid = await conn.scalar(
        text(
            "INSERT INTO assistant_feedback (message_id, actor, rating, correction, "
            "created_at) VALUES (:m, :a, :r, :c, :now) ON CONFLICT (message_id, actor) "
            "DO UPDATE SET rating = EXCLUDED.rating, correction = EXCLUDED.correction, "
            "created_at = EXCLUDED.created_at RETURNING id"
        ),
        {"m": message_id, "a": owner, "r": rating, "c": correction, "now": now},
    )
    await audit_event(
        conn, now, actor_id=actor.actor_id, actor_type=actor.actor_type,
        action="assistant.feedback", entity_type="assistant_message", entity_id=message_id,
        ip=actor.ip,
        details={"rating": rating, "has_correction": correction is not None, "channel": channel},
    )  # fmt: skip
    return UUID(str(fid))


async def warmup(settings: Settings, engine: AsyncEngine) -> dict[str, Any]:
    """Fills llama-server's prompt cache with the system prompt (`make assistant-up`)."""
    from app.assistant.prompts import step_schema, system_prompt

    llm = LlmClient(settings.assistant_llm_url, timeout=600)
    ro_engine = assistant_engine(settings)
    try:
        async with ro_engine.connect() as ro:
            enums = await load_enums(ro, knowledge=settings.assistant_knowledge_enabled)
    finally:
        await ro_engine.dispose()
    sys_prompt = system_prompt(settings, enums)
    t0 = asyncio.get_running_loop().time()
    end = None
    async for item in llm.chat_stream(
        [{"role": "system", "content": sys_prompt}, {"role": "user", "content": "Salom"}],
        schema=step_schema(enums, allow_tools=False),
        max_tokens=1,
    ):
        end = item
    secs = asyncio.get_running_loop().time() - t0
    timings = getattr(end, "timings", {}) or {}
    _ = engine
    return {
        "system_prompt_tokens": await llm.count_tokens(sys_prompt),
        "seconds": round(secs, 1),
        "prompt_n": timings.get("prompt_n"),
        "cache_n": timings.get("cache_n"),
    }
