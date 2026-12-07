"""Similar incidents (ADR 0011 s.6): embedding cosine is the method, structure only breaks ties.

Vectors live in `incident_embeddings.vec real[]` (no pgvector: the Postgres image is unchanged);
search is a brute-force numpy cosine over all vectors of the model. Writing vectors needs the
application role (`python -m app.assistant index`); searching needs only the read-only role.
"""

import hashlib
from dataclasses import dataclass
from datetime import datetime
from uuid import UUID

import numpy as np
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncConnection, AsyncEngine

from app.assistant.llm import LlmClient

EMBED_MODEL = "nomic-embed-text-v2-moe-q8_0"
DOC_PREFIX = "search_document: "  # nomic-embed-text-v2 task prefixes
COS_DECIMALS = 3  # cosines equal to this precision are a tie -> structural score decides


@dataclass(frozen=True)
class IncidentDoc:
    id: UUID
    hostname: str
    rules: frozenset[str]
    text: str
    detected_at: datetime | None = None  # not embedded: "past" = detected before the target

    @property
    def sha256(self) -> str:
        return hashlib.sha256(self.text.encode()).hexdigest()


_DOC_SQL = (
    "SELECT i.id, i.detected_at, s.hostname, COALESCE(s.role, '') AS role, i.title, i.severity, "
    "COALESCE(i.root_cause, '') AS root_cause, "
    "COALESCE(array_agg(DISTINCT a.rule_key) FILTER (WHERE a.rule_key IS NOT NULL), '{}') "
    "AS rules, "
    "COALESCE(array_agg(DISTINCT a.metric) FILTER (WHERE a.metric IS NOT NULL), '{}') AS metrics "
    "FROM incidents i JOIN servers s ON s.id = i.server_id "
    "LEFT JOIN alerts a ON a.incident_id = i.id {where} "
    "GROUP BY i.id, i.detected_at, s.hostname, s.role ORDER BY i.detected_at"
)


async def incident_docs(
    conn: AsyncConnection, incident_id: UUID | None = None
) -> list[IncidentDoc]:
    """The text that is embedded: what the incident WAS (host, role, rules, metrics, title, cause),
    never ids or times, so recurring problems land close together."""
    where = "WHERE i.id = :i" if incident_id is not None else ""
    rows = await conn.execute(text(_DOC_SQL.replace("{where}", where)), {"i": incident_id})
    out = []
    for r in rows:
        body = (
            f"server {r.hostname} ({r.role or 'rol yoq'}); daraja {r.severity}; "
            f"qoidalar: {', '.join(sorted(r.rules)) or '-'}; "
            f"metrikalar: {', '.join(sorted(r.metrics)) or '-'}; "
            f"{r.title}" + (f"; sabab: {r.root_cause}" if r.root_cause else "")
        )
        out.append(IncidentDoc(r.id, r.hostname, frozenset(r.rules), body, r.detected_at))
    return out


def _before(a: datetime | None, b: datetime | None) -> bool:
    return a is not None and b is not None and a < b


def structural(a: IncidentDoc, b: IncidentDoc) -> float:
    """Tie-breaker only: Jaccard of alert rules + 0.5 for the same host."""
    union = a.rules | b.rules
    jac = len(a.rules & b.rules) / len(union) if union else 0.0
    return jac + (0.5 if a.hostname == b.hostname else 0.0)


@dataclass(frozen=True)
class Similar:
    incident_id: UUID
    cosine: float
    structural: float


async def index_incidents(engine: AsyncEngine, embedder: LlmClient) -> tuple[int, int]:
    """(embedded, unchanged). Re-embeds only incidents whose text changed (text_sha256)."""
    async with engine.connect() as conn:
        docs = await incident_docs(conn)
        have = {
            r.incident_id: r.text_sha256
            for r in await conn.execute(
                text("SELECT incident_id, text_sha256 FROM incident_embeddings WHERE model = :m"),
                {"m": EMBED_MODEL},
            )
        }
    todo = [d for d in docs if have.get(d.id) != d.sha256]
    for d in todo:
        (vec,) = await embedder.embed([DOC_PREFIX + d.text])
        async with engine.begin() as conn:
            await conn.execute(
                text(
                    "INSERT INTO incident_embeddings (incident_id, model, dim, vec, text_sha256) "
                    "VALUES (:i, :m, :d, :v, :h) ON CONFLICT (incident_id, model) DO UPDATE SET "
                    "dim = EXCLUDED.dim, vec = EXCLUDED.vec, text_sha256 = EXCLUDED.text_sha256, "
                    "created_at = now()"
                ),
                {"i": d.id, "m": EMBED_MODEL, "d": len(vec), "v": vec, "h": d.sha256},
            )
    return len(todo), len(docs) - len(todo)


async def find_similar(
    conn: AsyncConnection, embedder: LlmClient | None, incident_id: UUID, k: int
) -> list[Similar] | None:
    """Top-k past incidents by cosine (ties broken structurally). None when the target is not
    indexed and no embedder is reachable to embed it now."""
    docs = {d.id: d for d in await incident_docs(conn)}
    target = docs.get(incident_id)
    if target is None:
        return []
    rows = (
        await conn.execute(
            text("SELECT incident_id, vec, text_sha256 FROM incident_embeddings WHERE model = :m"),
            {"m": EMBED_MODEL},
        )
    ).all()
    vecs = {r.incident_id: (r.vec, r.text_sha256) for r in rows}
    stored = vecs.get(incident_id)
    if stored is not None and stored[1] == target.sha256:
        q = np.asarray(stored[0], dtype=np.float32)
    elif embedder is not None:
        q = np.asarray((await embedder.embed([DOC_PREFIX + target.text]))[0], dtype=np.float32)
    else:
        return None
    # past incidents only (dev2 WS004/WS007/WS008/WS010: later incidents ranked first)
    ids = [
        i
        for i in vecs
        if i != incident_id and i in docs and _before(docs[i].detected_at, target.detected_at)
    ]
    if not ids:
        return []
    m = np.asarray([vecs[i][0] for i in ids], dtype=np.float32)
    cos = (m @ q) / (np.linalg.norm(m, axis=1) * np.linalg.norm(q) + 1e-12)
    scored = [
        Similar(i, float(c), structural(target, docs[i])) for i, c in zip(ids, cos, strict=True)
    ]
    scored.sort(key=lambda s: (round(s.cosine, COS_DECIMALS), s.structural), reverse=True)
    return scored[:k]
