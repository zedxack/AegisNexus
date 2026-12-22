"""Pre-claim checks for learning-v3; no closed text in diagnostics or model probes."""

import json
import math
from collections.abc import AsyncGenerator
from contextlib import aclosing
from datetime import UTC, datetime
from typing import Any, cast

from sqlalchemy import text
from sqlalchemy.exc import DBAPIError
from sqlalchemy.ext.asyncio import AsyncEngine

from app.assistant.knowledge import text_hash
from app.assistant.llm import LlmClient, StreamEnd
from app.core.config import Settings


class EvalError(Exception):
    """A validated diagnostic with no private input or response content."""


async def check_seeds(engine: AsyncEngine, seeds: list[dict[str, Any]]) -> None:
    """Use Alembic's installed CHECK expressions, then trial INSERT and always ROLLBACK.

    SELECT the checks before INSERT so an ordinary invalid seed never reaches a PostgreSQL
    constraint-error log (which could include its text). No length or enum limits are copied
    here: migration 0013 and subsequent migrations own the actual database constraints.
    """
    async with engine.connect() as conn:
        try:
            checks = (
                await conn.execute(
                    text(
                        "SELECT conname, pg_get_expr(conbin, conrelid) AS expression "
                        "FROM pg_constraint WHERE conrelid = 'assistant_knowledge'::regclass "
                        "AND contype = 'c' ORDER BY conname"
                    )
                )
            ).all()
            if not checks:
                raise EvalError("seed schema: migrated CHECK constraints unavailable")
            hashes: set[str] = set()
            records = []
            for seed in seeds:
                key = seed["id"]
                for field in ("title", "text", "status", "source"):
                    try:
                        seed[field].encode("utf-8")
                        if "\0" in seed[field]:
                            raise ValueError
                    except (UnicodeError, ValueError):
                        raise EvalError(
                            f"seed {key}: {field} must be PostgreSQL UTF-8 text"
                        ) from None
                digest = text_hash(seed["title"], seed["text"])
                if digest in hashes:
                    raise EvalError(f"seed {key}: duplicate text_hash")
                hashes.add(digest)
                # 'eval' is a storage tag, not an author-supplied SCHEMA §2 source.
                if seed["source"] == "eval":
                    raise EvalError(f"seed {key}: source reserved for evaluator")
                stamp = datetime.now(UTC).isoformat()
                record = {
                    "title": seed["title"],
                    "body": seed["text"],
                    "source": seed["source"],
                    "status": seed["status"],
                    "created_by": "eval-seed",
                    "text_sha256": digest,
                    "approved_by": "eval-seed"
                    if seed["status"] in {"approved", "retired"}
                    else None,
                    "approved_at": stamp if seed["status"] in {"approved", "retired"} else None,
                    "retired_by": "eval-seed" if seed["status"] == "retired" else None,
                    "retired_at": stamp if seed["status"] == "retired" else None,
                }
                # Check both the declared provenance and the actual stored source.
                for source in (seed["source"], "eval"):
                    record["source"] = source
                    for name, expression in checks:
                        # Expressions/names come only from the migrated PostgreSQL catalog.
                        valid = await conn.scalar(
                            text(
                                f"SELECT ({expression}) FROM jsonb_populate_record("
                                "NULL::assistant_knowledge, CAST(:record AS jsonb))"
                            ),
                            {"record": json.dumps(record)},
                        )
                        if valid is False:
                            raise EvalError(f"seed {key}: {name}")
                records.append((key, record))
            for key, record in records:
                try:
                    await conn.execute(
                        text(
                            "INSERT INTO assistant_knowledge "
                            "(title, body, source, status, created_by, text_sha256, "
                            "approved_by, approved_at, retired_by, retired_at) "
                            "SELECT title, body, source, status, created_by, text_sha256, "
                            "approved_by, approved_at, retired_by, retired_at "
                            "FROM jsonb_populate_record(NULL::assistant_knowledge, "
                            "CAST(:record AS jsonb))"
                        ),
                        {"record": json.dumps(record)},
                    )
                except DBAPIError:
                    # Never stringify SQLAlchemy/asyncpg errors: they contain bound values.
                    raise EvalError(f"seed {key}: transactional INSERT rejected") from None
        finally:
            await conn.rollback()


async def check_endpoints(s: Settings) -> None:
    """Probe actual inference routes with public synthetic content, never eval inputs."""
    for kind, url in (("embedding", s.assistant_embed_url), ("chat", s.assistant_llm_url)):
        model = LlmClient(url, timeout=60)
        try:
            if not await model.health():
                raise ValueError
            if kind == "embedding":
                vectors = await model.embed(["search_document: Synthetic preflight probe."])
                if (
                    len(vectors) != 1
                    or not vectors[0]
                    or not all(math.isfinite(value) for value in vectors[0])
                    or not any(vectors[0])
                ):
                    raise ValueError
            else:
                finished = False
                async with aclosing(
                    cast(
                        AsyncGenerator[str | StreamEnd, None],
                        model.chat_stream(
                            [{"role": "user", "content": 'Return {"ok":true}.'}],
                            schema={
                                "type": "object",
                                "properties": {"ok": {"type": "boolean"}},
                                "required": ["ok"],
                                "additionalProperties": False,
                            },
                            max_tokens=32,
                        ),
                    )
                ) as events:
                    async for event in events:
                        if isinstance(event, StreamEnd):
                            payload = json.loads(event.text)
                            finished = (
                                event.finish_reason == "stop"
                                and isinstance(payload, dict)
                                and isinstance(payload.get("ok"), bool)
                            )
                if not finished:
                    raise ValueError
        except Exception:
            raise EvalError(f"{kind} endpoint: preflight probe failed") from None
