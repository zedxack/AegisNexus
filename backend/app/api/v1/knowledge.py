"""Approved operator knowledge (ADR 0011 T5): list, propose, approve/retire (admin), withdraw.

Operators propose, only an ADMIN approves or retires. Approval embeds the text when the embedding
service is up; otherwise `indexed` is false and `python -m app.assistant index` finishes it. A text
approved here reaches the assistant only through `search_knowledge` (a read-only view of approved
rows). The API is on while `ASSISTANT_ENABLED=true` (the model need not be up).
"""

from typing import Any, Literal
from uuid import UUID

from fastapi import APIRouter, HTTPException, Request, status
from pydantic import BaseModel, ConfigDict, Field
from sqlalchemy import text

from app.assistant import knowledge
from app.assistant.knowledge import KnowledgeError
from app.assistant.llm import LlmClient
from app.assistant.proposals import Actor
from app.auth.deps import Admin, Engine, Operator, Viewer, client_ip, utcnow
from app.auth.sessions import Principal
from app.core.config import get_settings

router = APIRouter(prefix="/assistant/knowledge", tags=["assistant"])


def _actor(who: Principal, request: Request) -> Actor:
    return Actor("user", who.username, who.role, who.user_id, client_ip(request))


def _on() -> None:
    if not get_settings().assistant_enabled:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "assistant is disabled")


def _fail(e: KnowledgeError) -> HTTPException:
    return HTTPException(e.status, e.detail)


@router.get("")
async def list_knowledge(
    engine: Engine, who: Viewer, state: Literal["draft", "approved", "retired"] | None = None
) -> list[dict[str, Any]]:
    _on()
    try:
        async with engine.connect() as conn:
            return await knowledge.list_rows(conn, who.role, state)
    except KnowledgeError as e:
        raise _fail(e) from None


class ProposeBody(BaseModel):
    model_config = ConfigDict(extra="forbid")
    title: str = Field(min_length=1, max_length=knowledge.TITLE_MAX)
    body: str = Field(min_length=3, max_length=knowledge.BODY_MAX)
    # set when the text comes from the operator's own postmortem answer
    from_message_id: UUID | None = None


@router.post("", status_code=status.HTTP_201_CREATED)
async def propose(
    body: ProposeBody, request: Request, engine: Engine, who: Operator
) -> dict[str, Any]:
    """A DRAFT. `from_message_id`: the postmortem answer the text is taken from (must be the
    caller's own); the source is then `postmortem`, else `manual`."""
    _on()
    actor, source = _actor(who, request), "manual"
    try:
        async with engine.begin() as conn:
            if body.from_message_id is not None:
                is_postmortem = await conn.scalar(
                    text(
                        "SELECT EXISTS (SELECT 1 FROM assistant_messages m JOIN assistant_sessions "
                        "s ON s.id = m.session_id WHERE m.id = :m AND m.role = 'assistant' AND "
                        's.actor = :a AND m.steps @> \'[{"tool": "postmortem_facts"}]\'::jsonb)'
                    ),
                    {"m": body.from_message_id, "a": f"user:{who.username}"},
                )
                if not is_postmortem:
                    raise HTTPException(status.HTTP_404_NOT_FOUND, "no such postmortem answer")
                source = "postmortem"
            return await knowledge.create(
                conn, utcnow(), actor, body.title, body.body, source, body.from_message_id
            )
    except KnowledgeError as e:
        raise _fail(e) from None


class DecideBody(BaseModel):
    model_config = ConfigDict(extra="forbid")
    text_sha256: str | None = Field(None, pattern="^[0-9a-f]{64}$")  # the text the admin saw


@router.post("/{knowledge_id}/{verb}")
async def decide(
    knowledge_id: UUID, verb: Literal["approve", "retire"], request: Request, engine: Engine,
    who: Admin, body: DecideBody | None = None,
) -> dict[str, Any]:  # fmt: skip
    """Admin only. Approving embeds the text now when it can (`indexed`)."""
    _on()
    try:
        async with engine.begin() as conn:
            row = await knowledge.decide(
                conn,
                utcnow(),
                _actor(who, request),
                knowledge_id,
                verb,
                body.text_sha256 if body else None,
            )
    except KnowledgeError as e:
        raise _fail(e) from None
    if verb == "approve":
        s = get_settings()
        await knowledge.index(engine, LlmClient(s.assistant_embed_url, timeout=30))
        async with engine.connect() as conn:
            row["indexed"] = bool(
                await conn.scalar(
                    text("SELECT embedding IS NOT NULL FROM assistant_knowledge WHERE id = :i"),
                    {"i": knowledge_id},
                )
            )
    return row


@router.delete("/{knowledge_id}", status_code=status.HTTP_204_NO_CONTENT)
async def withdraw(knowledge_id: UUID, request: Request, engine: Engine, who: Operator) -> None:
    """The author (or an admin) withdraws a DRAFT."""
    _on()
    try:
        async with engine.begin() as conn:
            await knowledge.delete_draft(conn, utcnow(), _actor(who, request), knowledge_id)
    except KnowledgeError as e:
        raise _fail(e) from None
