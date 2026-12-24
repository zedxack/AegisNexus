"""Approved operator knowledge (ADR 0011 T5): the data side and the search.

Life of a text: draft (operator writes it, or a "wrong" rating's correction) -> approved (ADMIN
only) -> retired. The assistant's read-only role sees nothing but the view of approved rows, so a
draft cannot reach the model. Audit rows carry ids and `text_sha256`, never the text.
"""

from __future__ import annotations

import hashlib
import logging
import re
from collections.abc import Callable
from dataclasses import dataclass
from datetime import datetime
from typing import TYPE_CHECKING, Any
from uuid import UUID

import numpy as np
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncConnection, AsyncEngine

from app.assistant.guard import normalise
from app.assistant.intent import definition, within
from app.assistant.llm import LlmClient, LlmUnavailable
from app.assistant.retrieval import DOC_PREFIX, EMBED_MODEL
from app.auth.audit import audit_event

if TYPE_CHECKING:  # proposals imports tools, tools imports this module
    from app.assistant.proposals import Actor

log = logging.getLogger(__name__)

TITLE_MAX = 120
BODY_MAX = 800
QUERY_PREFIX = "search_query: "  # nomic-embed-text-v2 task prefix for the question side
MAX_OPEN_DRAFTS = 20  # per user: a flood of drafts is not a review queue
SOURCES = ("feedback", "postmortem", "manual")
STATUSES = ("draft", "approved", "retired")

COLUMNS = (
    "id, title, body, source, status, created_by, created_at, approved_by, approved_at, "
    "retired_by, retired_at, text_sha256, (embedding IS NOT NULL) AS indexed"
)


class KnowledgeError(Exception):
    def __init__(self, status: int, detail: str) -> None:
        super().__init__(detail)
        self.status, self.detail = status, detail


def text_hash(title: str, body: str) -> str:
    return hashlib.sha256(f"{title}\n{body}".encode()).hexdigest()


def clean(value: str) -> str:
    """One line per paragraph, no control characters: what an admin approves is what is stored."""
    return "\n".join(
        " ".join("".join(c for c in line if c.isprintable() or c == " ").split())
        for line in value.strip().splitlines()
    ).strip()


def _check(title: str, body: str) -> tuple[str, str]:
    title, body = clean(title), clean(body)
    if not 1 <= len(title) <= TITLE_MAX:
        raise KnowledgeError(422, f"title must be 1-{TITLE_MAX} characters")
    if not 3 <= len(body) <= BODY_MAX:
        raise KnowledgeError(422, f"text must be 3-{BODY_MAX} characters")
    return title, body


def row_dict(r: Any) -> dict[str, Any]:
    d = dict(r._mapping)
    return {k: (str(v) if isinstance(v, UUID) else v) for k, v in d.items()}


async def create(
    conn: AsyncConnection,
    now: datetime,
    actor: Actor,
    title: str,
    body: str,
    source: str,
    origin_message_id: UUID | None = None,
) -> dict[str, Any]:
    """A DRAFT. The caller decides who may write which source (the API: operator+ for manual and
    postmortem; any user through their own rating's correction)."""
    title, body = _check(title, body)
    if source not in SOURCES:
        raise KnowledgeError(422, "unknown source")
    mine = f"{actor.actor_id}"
    open_drafts = await conn.scalar(
        text("SELECT count(*) FROM assistant_knowledge WHERE created_by = :u AND status = 'draft'"),
        {"u": mine},
    )
    if (open_drafts or 0) >= MAX_OPEN_DRAFTS:
        raise KnowledgeError(429, f"at most {MAX_OPEN_DRAFTS} drafts wait for review")
    digest = text_hash(title, body)
    r = (
        await conn.execute(
            text(
                "INSERT INTO assistant_knowledge (title, body, source, created_by, created_by_id, "
                "created_at, origin_message_id, text_sha256) VALUES (:t, :b, :s, :u, :uid, :now, "
                f":m, :h) RETURNING {COLUMNS}"
            ),
            {
                "t": title,
                "b": body,
                "s": source,
                "u": mine,
                "uid": actor.user_id,
                "now": now,
                "m": origin_message_id,
                "h": digest,
            },
        )  # fmt: skip
    ).one()
    await _audit(conn, now, actor, "created", r.id, {"source": source, "text_sha256": digest})
    return row_dict(r)


async def draft_from_correction(
    conn: AsyncConnection, now: datetime, actor: Actor, message_id: UUID, correction: str
) -> str:
    """A "wrong" rating with a correction text becomes ONE draft per (user, answer): rating again
    edits it while it is still a draft. Returns: created | updated | too_long | skipped."""
    body = clean(correction)
    if len(body) < 3:
        return "skipped"
    if len(body) > BODY_MAX:
        return "too_long"
    title = body if len(body) <= 80 else body[:79].rstrip() + "…"
    old = await conn.scalar(
        text(
            "SELECT id FROM assistant_knowledge WHERE origin_message_id = :m AND created_by = :u "
            "AND status = 'draft' AND source = 'feedback'"
        ),
        {"m": message_id, "u": actor.actor_id},
    )
    if old is None:
        await create(conn, now, actor, title, body, "feedback", message_id)
        return "created"
    digest = text_hash(title, body)
    res = await conn.execute(
        text(
            "UPDATE assistant_knowledge SET title = :t, body = :b, text_sha256 = :h "
            "WHERE id = :i AND status = 'draft'"  # never rewrite a text an admin just approved
        ),
        {"t": title, "b": body, "h": digest, "i": old},
    )
    if res.rowcount == 0:
        await create(conn, now, actor, title, body, "feedback", message_id)
        return "created"
    await _audit(conn, now, actor, "updated", old, {"text_sha256": digest})
    return "updated"


async def list_rows(
    conn: AsyncConnection, role: str, status: str | None, limit: int = 200
) -> list[dict[str, Any]]:
    """A viewer sees approved texts only; operators and admins see every status."""
    if status is not None and status not in STATUSES:
        raise KnowledgeError(422, "unknown status")
    if role == "viewer":
        status = "approved"
    where = "WHERE status = :s" if status else ""
    rows = await conn.execute(
        text(
            f"SELECT {COLUMNS} FROM assistant_knowledge {where} "
            "ORDER BY created_at DESC, id DESC LIMIT :n"
        ),
        {"s": status, "n": limit},
    )
    return [row_dict(r) for r in rows]


async def decide(
    conn: AsyncConnection,
    now: datetime,
    actor: Actor,
    knowledge_id: UUID,
    verb: str,
    expect_sha: str | None = None,
) -> dict[str, Any]:
    """approve: draft -> approved; retire: draft|approved -> retired. Admin only (the API checks;
    asserted here too). The write is one conditional UPDATE: a second click changes nothing."""
    if actor.role != "admin":
        raise KnowledgeError(403, "only an admin approves or retires knowledge")
    if verb == "approve":
        sql = (
            "UPDATE assistant_knowledge SET status = 'approved', approved_by = :u, "
            "approved_at = :now WHERE id = :i AND status = 'draft' "
            "AND (CAST(:h AS text) IS NULL OR text_sha256 = :h)"  # approve what the admin saw
        )
    elif verb == "retire":
        sql = (
            "UPDATE assistant_knowledge SET status = 'retired', retired_by = :u, "
            "retired_at = :now WHERE id = :i AND status IN ('draft', 'approved')"
        )
    else:
        raise KnowledgeError(422, "verb must be approve or retire")
    r = (
        await conn.execute(
            text(f"{sql} RETURNING {COLUMNS}"),
            {"u": actor.actor_id, "now": now, "i": knowledge_id, **_h(verb, expect_sha)},
        )
    ).one_or_none()
    if r is None:
        known = await conn.scalar(
            text("SELECT status FROM assistant_knowledge WHERE id = :i"), {"i": knowledge_id}
        )
        if known == "draft" and expect_sha:
            raise KnowledgeError(409, "the text changed since you opened it: review it again")
        if known is None:
            raise KnowledgeError(404, "no such knowledge text")
        raise KnowledgeError(409, f"already {known}")
    await _audit(
        conn, now, actor, "approved" if verb == "approve" else "retired", r.id,
        {"source": r.source, "text_sha256": r.text_sha256},
    )  # fmt: skip
    return row_dict(r)


def _h(verb: str, sha: str | None) -> dict[str, Any]:
    return {"h": sha} if verb == "approve" else {}


async def delete_draft(
    conn: AsyncConnection, now: datetime, actor: Actor, knowledge_id: UUID
) -> None:
    """The author or an admin withdraws a DRAFT. Approved and retired texts stay (history)."""
    r = (
        await conn.execute(
            text(
                "DELETE FROM assistant_knowledge WHERE id = :i AND status = 'draft' "
                "AND (created_by = :u OR :admin) RETURNING id, text_sha256"
            ),
            {"i": knowledge_id, "u": actor.actor_id, "admin": actor.role == "admin"},
        )
    ).one_or_none()
    if r is None:
        raise KnowledgeError(404, "no such draft")
    await _audit(conn, now, actor, "deleted", r.id, {"text_sha256": r.text_sha256})


async def _audit(
    conn: AsyncConnection, now: datetime, actor: Actor, what: str, kid: Any, details: dict[str, Any]
) -> None:
    await audit_event(
        conn, now, actor_id=actor.actor_id, actor_type=actor.actor_type,
        action=f"assistant.knowledge_{what}", entity_type="assistant_knowledge",
        entity_id=kid, ip=actor.ip, details=details,
    )  # fmt: skip


# --------------------------------------------------------------------------------- embeddings


async def index(engine: AsyncEngine, embedder: LlmClient) -> tuple[int, int]:
    """(embedded, unchanged): approved texts without a current embedding. Needs the application
    role (writes); the model server must be up. Never raises for an unreachable model: the texts
    simply stay unindexed and the caller reports it."""
    async with engine.connect() as conn:
        todo = (
            await conn.execute(
                text(
                    "SELECT id, title, body FROM assistant_knowledge WHERE status = 'approved' "
                    "AND (embedding IS NULL OR embed_model IS DISTINCT FROM :m)"
                ),
                {"m": EMBED_MODEL},
            )
        ).all()
        total = await conn.scalar(
            text("SELECT count(*) FROM assistant_knowledge WHERE status = 'approved'")
        )
    done = 0
    for r in todo:
        try:
            (vec,) = await embedder.embed([f"{DOC_PREFIX}{r.title}. {r.body}"])
        except LlmUnavailable:
            log.warning("knowledge not indexed: embedding service unreachable")
            break
        async with engine.begin() as conn:
            await conn.execute(
                text(
                    "UPDATE assistant_knowledge SET embedding = :v, embed_model = :m "
                    "WHERE id = :i AND status = 'approved'"
                ),
                {"v": vec, "m": EMBED_MODEL, "i": r.id},
            )
        done += 1
    return done, int(total or 0) - len(todo)


@dataclass(frozen=True)
class Found:
    title: str
    body: str
    cosine: float


async def search(
    conn: AsyncConnection,
    embedder: LlmClient | None,
    query: str,
    k: int,
    min_cosine: float,
    keep: Callable[[str], bool] | None = None,
) -> list[Found] | None:
    """Top-k approved texts by cosine, best first, only those >= min_cosine. Reads the view the
    read-only role is allowed to see. None when no embedder is reachable."""
    if embedder is None:
        return None
    rows = (
        await conn.execute(
            text(
                "SELECT title, body, embedding FROM assistant_knowledge_approved "
                "WHERE embedding IS NOT NULL AND embed_model = :m"
            ),
            {"m": EMBED_MODEL},
        )
    ).all()
    if keep is not None:
        rows = [r for r in rows if keep(f"{r.title}. {r.body}")]
    if not rows:
        return []
    (q,) = await embedder.embed([QUERY_PREFIX + query])
    qv = np.asarray(q, dtype=np.float32)
    m = np.asarray([r.embedding for r in rows], dtype=np.float32)
    cos = (m @ qv) / (np.linalg.norm(m, axis=1) * np.linalg.norm(qv) + 1e-12)
    order = sorted(range(len(rows)), key=lambda i: (-round(float(cos[i]), 3), rows[i].title))
    return [
        Found(rows[i].title, rows[i].body, float(cos[i])) for i in order if cos[i] >= min_cosine
    ][:k]


@dataclass(frozen=True)
class Definition:
    id: UUID
    title: str
    body: str
    exact: bool


def _names(whole: str) -> set[str]:
    names = {whole, definition(whole) or whole}
    return {re.sub(r" (?:ta'rifi|atamasi|tushunchasi)$", "", name) for name in names} | names


def title_keys(title: str) -> tuple[set[str], set[str]]:
    """Names a title answers to: its own ("MTTD nima?", "MTTD ta'rifi" -> "mttd") and those of an
    abbreviation with its long form: "SLA (xizmat darajasi)", "Service Level Agreement (SLA)".
    Any other text in parentheses only qualifies the title: "Zaxira jadvali (PostgreSQL)"."""
    clean = " ".join(title.strip(" !?.,:;").split())
    own = _names(normalise(clean))
    match = re.fullmatch(r"(.+?) ?\(([^()]+)\)", clean)
    if not match:
        return own, set()
    outer, inner = match[1].strip(), match[2].strip()
    short = r"[A-ZА-Я0-9]{2,8}"
    initials = "".join(word[0] for word in outer.split()).upper()
    if re.fullmatch(short, outer) or (re.fullmatch(short, inner) and inner == initials):
        return own, {normalise(outer), normalise(inner)}
    return own, set()


async def glossary(conn: AsyncConnection, term: str) -> Definition | None:
    """Use the approved title as the glossary key. Unindexed notes are eligible.

    A title wins over an abbreviation. Otherwise one title within a small typo distance answers;
    two candidates, or a different number in the name, answer nothing. The answer always names
    its source title."""
    rows = (
        await conn.execute(
            text("SELECT id, title, body FROM assistant_knowledge_approved ORDER BY id DESC")
        )
    ).all()
    keys = [(row, *title_keys(row.title)) for row in rows]
    for part in (1, 2):
        for entry in keys:
            if term in entry[part]:
                row = entry[0]
                return Definition(row.id, row.title, row.body, exact=True)
    limit = 0 if len(term) < 5 else 1 if len(term) < 9 else 2
    digits = re.findall(r"\d+", term)
    near = [
        row
        for row, own, short in keys
        if limit
        and any(
            len(key) >= 5 and re.findall(r"\d+", key) == digits and within(term, key, limit)
            for key in own | short
        )
    ]
    if len({" ".join(normalise(row.title).split()) for row in near}) != 1:
        return None
    return Definition(near[0].id, near[0].title, near[0].body, exact=False)
