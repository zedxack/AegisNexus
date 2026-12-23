"""Assistant API (ADR 0011, `/api/v1/assistant`). Off unless ASSISTANT_ENABLED=true (env only):
then every endpoint answers 404. While an experiment run is in progress: 503.

Deleting one's own conversation (DELETE /sessions/{id}) is the one call that stays available
while the assistant is off.

RBAC (ADR 0010 roles): any signed-in user may ask; proposals are created only for operator/admin
askers and accepted/rejected only by operator/admin; a session is visible to its owner (and to
admins). CSRF and Origin checks come from the auth dependencies (unsafe methods)."""

import contextlib
from collections.abc import AsyncGenerator, AsyncIterator
from datetime import datetime
from typing import Any, Literal, cast
from uuid import UUID

import anyio
from fastapi import APIRouter, HTTPException, Request, status
from fastapi.responses import Response, StreamingResponse
from pydantic import BaseModel, ConfigDict, Field
from sqlalchemy import text
from starlette.background import BackgroundTask
from starlette.types import Receive, Scope, Send

from app.api.v1.stream import sse_message
from app.assistant import knowledge, proposals, service, voice
from app.assistant.proposals import Actor, ProposalError
from app.assistant.service import AssistantError
from app.auth.deps import Engine, Operator, Viewer, client_ip, utcnow
from app.auth.sessions import Principal
from app.core.config import get_settings

router = APIRouter(prefix="/assistant", tags=["assistant"])


def _actor(who: Principal, request: Request) -> Actor:
    return Actor("user", who.username, who.role, who.user_id, client_ip(request))


async def _gate(engine: Any) -> None:
    try:
        await service.gate(engine, get_settings())
    except AssistantError as e:
        raise HTTPException(e.status, e.detail) from None


class AskBody(BaseModel):
    model_config = ConfigDict(extra="forbid")
    question: str = Field(min_length=1, max_length=1000)
    session_id: UUID | None = None


@router.post("/ask")
async def ask(body: AskBody, request: Request, engine: Engine, who: Viewer) -> StreamingResponse:
    """Server-sent events: `status` (queued/started), `step` (one per tool call, with an Uzbek
    label such as "alertlar o'qilyapti"), `token` (answer text while it is generated) and finally
    `done` (answer, citations, flags, metrics, proposal ids). Persisted and audited."""
    settings = get_settings()
    now = utcnow()
    try:
        prepared = await service.prepare(
            engine, settings, now, _actor(who, request), body.question, body.session_id, "api"
        )
    except AssistantError as e:
        raise HTTPException(e.status, e.detail) from None

    async def events() -> AsyncIterator[str]:
        # aclosing: when the client goes away the run is closed NOW (its shielded cleanup
        # persists the answer and releases the locks), not whenever garbage collection runs.
        async with contextlib.aclosing(service.run(prepared, now)) as stream:
            n = 0
            async for ev in stream:
                n += 1
                yield sse_message(str(n), ev.kind, ev.data)

    return StreamingResponse(
        events(),
        media_type="text/event-stream",
        headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no"},
    )


def _iso(v: datetime | None) -> str | None:
    return v.isoformat() if v else None


@router.get("/sessions")
async def list_sessions(engine: Engine, who: Viewer) -> list[dict[str, Any]]:
    """The caller's own sessions (also for admins), newest first, titled by the first question."""
    await _gate(engine)
    async with engine.connect() as conn:
        rows = await conn.execute(
            text(
                "SELECT s.id, s.channel, s.created_at, s.last_activity_at, "
                "(SELECT left(m.content, 120) FROM assistant_messages m WHERE m.session_id = s.id "
                "AND m.role = 'user' ORDER BY m.created_at, m.id LIMIT 1) AS title, "
                "(SELECT count(*) FROM assistant_messages m WHERE m.session_id = s.id "
                "AND m.role = 'user') AS questions "
                "FROM assistant_sessions s WHERE s.actor = :a "
                "ORDER BY s.last_activity_at DESC, s.id DESC LIMIT 30"
            ),
            {"a": f"user:{who.username}"},
        )
        return [
            {
                "id": str(r.id),
                "channel": r.channel,
                "created_at": _iso(r.created_at),
                "last_activity_at": _iso(r.last_activity_at),
                "title": r.title,
                "questions": r.questions,
            }
            for r in rows
        ]


@router.get("/sessions/{session_id}")
async def get_session(session_id: UUID, engine: Engine, who: Viewer) -> dict[str, Any]:
    await _gate(engine)
    await proposals.expire_due(engine, utcnow())  # a listed proposal is never stale "pending"
    async with engine.connect() as conn:
        sess = (
            await conn.execute(
                text(
                    "SELECT id, actor, role, channel, created_at, last_activity_at "
                    "FROM assistant_sessions WHERE id = :s"
                ),
                {"s": session_id},
            )
        ).one_or_none()
        if sess is None or (sess.actor != f"user:{who.username}" and not who.at_least("admin")):
            raise HTTPException(status.HTTP_404_NOT_FOUND, "no such session")
        msgs = await conn.execute(
            text(
                "SELECT id, role, content, status, citations, flags, steps, metrics, created_at "
                "FROM assistant_messages WHERE session_id = :s ORDER BY created_at, id"
            ),
            {"s": session_id},
        )
        props = await conn.execute(
            text(
                "SELECT id, message_id, status, playbook_key, hostname, reason, outcome, "
                "action_id, created_at, expires_at, decided_by, decided_at "
                "FROM assistant_proposals WHERE session_id = :s ORDER BY created_at"
            ),
            {"s": session_id},
        )
        rated = await conn.execute(
            text(
                "SELECT f.message_id, f.rating, f.correction FROM assistant_feedback f "
                "JOIN assistant_messages m ON m.id = f.message_id "
                "WHERE m.session_id = :s AND f.actor = :a"
            ),
            {"s": session_id, "a": f"user:{who.username}"},
        )
        feedback_of = {
            r.message_id: {"rating": r.rating, "correction": r.correction} for r in rated
        }
        return {
            "id": str(sess.id),
            "role": sess.role,
            "channel": sess.channel,
            "created_at": _iso(sess.created_at),
            "last_activity_at": _iso(sess.last_activity_at),
            "messages": [
                {
                    "id": str(m.id),
                    "role": m.role,
                    "content": m.content,
                    "status": m.status,
                    "citations": m.citations,
                    "flags": m.flags,
                    "steps": [
                        {
                            k: s.get(k)
                            for k in ("n", "tool", "args", "outcome", "block_id", "rows", "text")
                        }
                        for s in m.steps
                    ],
                    "metrics": m.metrics,
                    "created_at": _iso(m.created_at),
                    "feedback": feedback_of.get(m.id),
                }
                for m in msgs
            ],
            "proposals": [
                {
                    **{k: (str(v) if isinstance(v, UUID) else v) for k, v in p._mapping.items()},
                    "created_at": _iso(p.created_at),
                    "expires_at": _iso(p.expires_at),
                    "decided_at": _iso(p.decided_at),
                }
                for p in props
            ],
        }


@router.delete("/sessions/{session_id}", status_code=status.HTTP_204_NO_CONTENT)
async def delete_session(session_id: UUID, request: Request, engine: Engine, who: Viewer) -> None:
    """Owner only (an admin cannot delete someone else's conversation). Works while the assistant
    is switched off. 409 while the owner's question is running."""
    try:
        await service.delete_session(engine, utcnow(), _actor(who, request), session_id)
    except AssistantError as e:
        raise HTTPException(e.status, e.detail) from None


def _speech_error(e: AssistantError) -> HTTPException:
    wait = voice.RETRY_AFTER.get(e.code)
    return HTTPException(e.status, e.detail, {"Retry-After": str(wait)} if wait else None)


async def _wav(request: Request) -> bytes:
    if request.headers.get("content-type", "").split(";")[0].strip() != "audio/wav":
        raise HTTPException(status.HTTP_415_UNSUPPORTED_MEDIA_TYPE, "audio/wav expected")
    return await request.body()


@router.post("/transcribe")
async def transcribe(request: Request, engine: Engine, who: Viewer) -> dict[str, Any]:
    """Speech to text (ADR 0012): the raw WAV as the body (16 kHz mono 16-bit, at most 30 s), the
    recognised text back. It is not a question yet: the user checks the text and asks it."""
    wav = await _wav(request)
    try:
        return await voice.transcribe(engine, get_settings(), utcnow(), _actor(who, request), wav)
    except AssistantError as e:
        raise _speech_error(e) from None


@router.post("/listen")
async def listen(
    request: Request, engine: Engine, who: Viewer, named: bool = True
) -> dict[str, str]:
    """One clip of a hands-free conversation (ADR 0012): `{event, text}`. With `named` (the
    default) words that do not address the assistant come back as `nothing`, without the text."""
    wav = await _wav(request)
    try:
        return await voice.listen(
            engine, get_settings(), utcnow(), _actor(who, request), wav, named=named
        )
    except AssistantError as e:
        raise _speech_error(e) from None


SPEECH = "audio/pcm;rate=24000"  # raw 16-bit little-endian mono samples


class SpeechResponse(StreamingResponse):
    """Closed at once when the listener goes away, so that the speech model stops too."""

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        try:
            await super().__call__(scope, receive, send)
        finally:
            with anyio.CancelScope(shield=True):
                await cast(AsyncGenerator[bytes], self.body_iterator).aclose()


@router.post("/messages/{message_id}/speech")
async def speech(message_id: UUID, request: Request, engine: Engine, who: Viewer) -> Response:
    """One of the caller's own stored answers read aloud. The browser sends no text."""
    try:
        samples = await voice.speak(
            engine, get_settings(), utcnow(), _actor(who, request), message_id
        )
    except AssistantError as e:
        raise _speech_error(e) from None
    return SpeechResponse(samples, media_type=SPEECH, headers={"Cache-Control": "no-store"})


@router.post("/phrases/{key}/speech")
async def phrase(key: voice.Phrase, engine: Engine, who: Viewer) -> Response:
    """A fixed phrase of a conversation ("Eshitaman."). The first one makes the others too."""
    settings = get_settings()
    try:
        samples = await voice.phrase(engine, settings, key)
    except AssistantError as e:
        raise _speech_error(e) from None
    others = BackgroundTask(voice.make_phrases, settings)
    return Response(samples, 200, {"Cache-Control": "no-store"}, SPEECH, others)


class FeedbackBody(BaseModel):
    model_config = ConfigDict(extra="forbid")
    message_id: UUID
    rating: Literal["up", "down"]
    correction: str | None = Field(None, max_length=2000)


@router.post("/feedback")
async def feedback(
    body: FeedbackBody, request: Request, engine: Engine, who: Viewer
) -> dict[str, Any]:
    await _gate(engine)
    async with engine.begin() as conn:
        fid = await service.save_feedback(
            conn, utcnow(), _actor(who, request), body.message_id, body.rating, body.correction,
            "api",
        )  # fmt: skip
        if fid is None:
            raise HTTPException(status.HTTP_404_NOT_FOUND, "no such answer")
        # ADR 0011 T5: a "wrong" rating with a correction becomes a DRAFT for an admin to review
        draft = None
        if body.rating == "down" and body.correction:
            try:
                draft = await knowledge.draft_from_correction(
                    conn, utcnow(), _actor(who, request), body.message_id, body.correction
                )
            except knowledge.KnowledgeError:
                draft = "limit"  # too many open drafts: the rating itself is still saved
    return {"id": str(fid), "rating": body.rating, "knowledge": draft}


@router.post("/proposals/{proposal_id}/{verb}")
async def decide_proposal(
    proposal_id: UUID,
    verb: Literal["accept", "reject"],
    request: Request,
    engine: Engine,
    who: Operator,
) -> dict[str, Any]:
    """Accept = the responder's own path (trigger + safety checks + `_create_action`); an L3
    action then waits for approval through `approvals.decide()` like any other."""
    await _gate(engine)
    now = utcnow()
    actor = _actor(who, request)
    try:
        if verb == "reject":
            await proposals.reject(engine, now, proposal_id, actor)
            return {"id": str(proposal_id), "status": "rejected"}
        res = await proposals.accept(engine, get_settings(), now, proposal_id, actor)
    except ProposalError as e:
        raise HTTPException(e.status, e.detail) from None
    return {
        "id": str(proposal_id),
        "status": "accepted",
        "outcome": res.outcome,
        "action_id": str(res.action_id) if res.action_id else None,
        "action_status": res.action_status,
        "risk_level": res.risk_level,
        "note": res.note,
    }
