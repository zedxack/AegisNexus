"""Only synthetic inputs; all database checks use the real migrated PostgreSQL."""

import asyncio
import json
import socket
from pathlib import Path
from typing import Any

import pytest
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncEngine

from app.assistant.learning_v3 import SMOKE, EvalError, parse, start_run, verified_inputs
from app.assistant.learning_v3_preflight import check_seeds
from app.core.config import get_settings


def seed(**changes: Any) -> dict[str, Any]:
    return {
        "id": "synthetic-seed",
        "title": "Synthetic title",
        "text": "Synthetic private fixture body",
        "status": "approved",
        "source": "manual",
    } | changes


@pytest.mark.parametrize(
    ("changes", "rule"),
    [
        ({"text": "x" * 801}, "assistant_knowledge_body_check"),
        ({"title": "x" * 121}, "assistant_knowledge_title_check"),
        ({"text": ""}, "assistant_knowledge_body_check"),
        ({"title": ""}, "assistant_knowledge_title_check"),
        ({"status": "unknown"}, "assistant_knowledge_status_check"),
        ({"source": "unknown"}, "assistant_knowledge_source_check"),
        ({"source": "eval"}, "source reserved for evaluator"),
        ({"duplicate": True}, "duplicate text_hash"),
        ({"text": "synthetic\0body"}, "text must be PostgreSQL UTF-8 text"),
        ({"title": "synthetic\0title"}, "title must be PostgreSQL UTF-8 text"),
        ({"status": "approved\0"}, "status must be PostgreSQL UTF-8 text"),
        ({"source": "manual\0"}, "source must be PostgreSQL UTF-8 text"),
        ({"text": "synthetic\ud800body"}, "text must be PostgreSQL UTF-8 text"),
        ({"title": "synthetic\udfff"}, "title must be PostgreSQL UTF-8 text"),
    ],
)
async def test_bad_seed_cannot_claim_or_write_results(
    engine: AsyncEngine, tmp_path: Path, changes: dict[str, Any], rule: str
) -> None:
    seeds = [seed(**changes)] if "duplicate" not in changes else [seed(), seed(id="duplicate")]
    common, out = tmp_path / "git-common", tmp_path / "results"
    common.mkdir()
    old_marker = common / "learning-v3-old.started"
    old_marker.write_bytes(b"previous void run must stay untouched\n")
    with pytest.raises(EvalError) as failure:
        await start_run(
            engine, get_settings(), seeds, {"fixture": "only"}, out, common, synthetic=False
        )
    key = "duplicate" if "duplicate" in changes else "synthetic-seed"
    assert str(failure.value) == f"seed {key}: {rule}"
    assert not out.exists()
    assert list(common.iterdir()) == [old_marker]
    assert old_marker.read_bytes() == b"previous void run must stay untouched\n"
    async with engine.connect() as conn:
        assert not await conn.scalar(
            text("SELECT EXISTS (SELECT 1 FROM assistant_knowledge WHERE source = 'eval')")
        )


async def test_embedding_off_cannot_claim_or_write_results(
    engine: AsyncEngine, tmp_path: Path
) -> None:
    seeds = [
        seed(id=f"synthetic-{n}", title=f"Synthetic title {n}", status=status)
        for n, status in enumerate(["approved"] * 9 + ["draft"] * 2 + ["retired"] * 2)
    ]
    # A bound, non-listening socket is a real unavailable endpoint, not a fake HTTP server.
    with socket.socket() as unavailable:
        unavailable.bind(("127.0.0.1", 0))
        settings = get_settings().model_copy(
            update={"assistant_embed_url": f"http://127.0.0.1:{unavailable.getsockname()[1]}"}
        )
        out = tmp_path / "results"
        with pytest.raises(EvalError, match="^embedding endpoint: preflight probe failed$"):
            await start_run(
                engine, settings, seeds, {"fixture": "only"}, out, tmp_path, synthetic=False
            )
    assert not out.exists()
    assert not await asyncio.to_thread(lambda: list(tmp_path.iterdir()))
    async with engine.connect() as conn:
        assert not await conn.scalar(
            text("SELECT EXISTS (SELECT 1 FROM assistant_knowledge WHERE source = 'eval')")
        )


async def test_trial_insert_rolls_back_all_statuses_and_accepts_boundaries(
    engine: AsyncEngine,
) -> None:
    seeds = [
        seed(id="minimum", title="a", text="b"),
        seed(id="maximum", title="t" * 120, text="b" * 800, status="draft", source="feedback"),
        seed(id="retired", status="retired", source="postmortem"),
    ]
    # PostgreSQL sequences retain increments across ROLLBACK. An actual AFTER INSERT
    # trigger proves all three trial rows were inserted even though none may remain.
    async with engine.begin() as conn:
        before = await conn.scalar(text("SELECT count(*) FROM assistant_knowledge"))
        await conn.execute(text("CREATE SEQUENCE preflight_insert_count"))
        await conn.execute(
            text(
                "CREATE FUNCTION preflight_count_insert() RETURNS trigger LANGUAGE plpgsql AS $$ "
                "BEGIN PERFORM nextval('preflight_insert_count'); RETURN NEW; END $$"
            )
        )
        await conn.execute(
            text(
                "CREATE TRIGGER preflight_count_insert AFTER INSERT ON assistant_knowledge "
                "FOR EACH ROW EXECUTE FUNCTION preflight_count_insert()"
            )
        )
    try:
        await check_seeds(engine, seeds)
        async with engine.connect() as conn:
            counter = (
                await conn.execute(text("SELECT last_value, is_called FROM preflight_insert_count"))
            ).one()
            assert counter == (len(seeds), True)
            assert await conn.scalar(text("SELECT count(*) FROM assistant_knowledge")) == before
            assert not await conn.scalar(
                text("SELECT EXISTS (SELECT 1 FROM assistant_knowledge WHERE source = 'eval')")
            )
    finally:
        async with engine.begin() as conn:
            await conn.execute(text("DROP TRIGGER preflight_count_insert ON assistant_knowledge"))
            await conn.execute(text("DROP FUNCTION preflight_count_insert()"))
            await conn.execute(text("DROP SEQUENCE preflight_insert_count"))


async def test_checks_follow_installed_migration_constraints(engine: AsyncEngine) -> None:
    async with engine.begin() as conn:
        await conn.execute(
            text(
                "ALTER TABLE assistant_knowledge ADD CONSTRAINT preflight_fixture_check "
                "CHECK (title <> 'Synthetic title') NOT VALID"
            )
        )
    try:
        with pytest.raises(EvalError, match="^seed synthetic-seed: preflight_fixture_check$"):
            await check_seeds(engine, [seed()])
    finally:
        async with engine.begin() as conn:
            await conn.execute(
                text("ALTER TABLE assistant_knowledge DROP CONSTRAINT preflight_fixture_check")
            )


@pytest.mark.parametrize(
    "change", ["missing-field", "both", "neither", "wrong-mode", "wrong-role", "wrong-turns"]
)
def test_item_fields_and_xor_before_claim(tmp_path: Path, change: str) -> None:
    data, _ = verified_inputs(SMOKE, SMOKE / "HASHES.txt")
    items = [json.loads(line) for line in data["items.jsonl"].splitlines()]
    item = items[0]
    if change == "missing-field":
        del item["must_state"]
    elif change == "both":
        item["turns"] = ["First synthetic turn", "Second synthetic turn"]
    elif change == "neither":
        del item["question"]
    elif change == "wrong-mode":
        item["expected_mode"] = "unknown"
    elif change == "wrong-role":
        item["role"] = "admin"
    else:
        item["category"] = "multi_turn_coref"
        item["expected_mode"] = "live_with_memory"
        item["turns"] = ["Only one turn"]
        del item["question"]
    data["items.jsonl"] = "\n".join(json.dumps(row) for row in items).encode()
    with pytest.raises(EvalError, match="invalid items.jsonl record at line 1"):
        parse(data, synthetic=True)
    assert not list(tmp_path.iterdir())


def test_closed_composition_rejects_synthetic_smoke_before_claim(tmp_path: Path) -> None:
    data, _ = verified_inputs(SMOKE, SMOKE / "HASHES.txt")
    with pytest.raises(EvalError, match="composition differs from SCHEMA"):
        parse(data, synthetic=False)
    assert not list(tmp_path.iterdir())
