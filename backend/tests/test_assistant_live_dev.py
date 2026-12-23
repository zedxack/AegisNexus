"""Stage 12c, live-dev: is the answer to a live question right, not only finished?

Real API, Postgres and (for `clarify` and `live`) the real chat model. The live test imports nothing
that is new here, so it also runs on an older commit (baseline)."""

import json
import os
import re
import time
from collections import defaultdict
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any

import httpx
import pytest
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncEngine

from app.core.config import get_settings
from tests.api_helpers import logged_in
from tests.assistant_helpers import seed
from tests.responder_helpers import add_alert, add_server
from tests.test_assistant_api import enabled  # noqa: F401
from tests.test_assistant_chat import ask, flags, measure

DEV = Path(__file__).resolve().parents[2] / "docs/assistant/eval/live-dev/items.jsonl"


# answered from the database by app/assistant/facts.py, so they are checked without the model
BY_CODE = {
    "LD17", "LD19", "LD22", "LD26", "LD29", "LD36", "LD37", "LD38", "LD40", "LD41", "LD42", "LD44",
}  # fmt: skip


def items(*groups: str) -> list[dict[str, Any]]:
    rows = [json.loads(line) for line in DEV.read_text(encoding="utf-8").splitlines()]
    only = os.environ.get("AEGIS_LIVE_DEV_ONLY", "").split(",")
    return [r for r in rows if r["group"] in groups and (only == [""] or r["id"] in only)]


def right(item: dict[str, Any], done: dict[str, Any]) -> bool:
    answer = done["answer"].lower().translate(str.maketrans(dict.fromkeys("ʻʼ’‘`´", "'")))
    if re.search(r"(?:^|\s)(\S+)(?:\s+\1){3}(?:\s|$)", answer):
        return False  # a loop of the model: "CPU yuklanishi" and one mark sixty times
    return (
        done["status"] == "ok"
        and all(any(re.search(p, answer) for p in options) for options in item["must"])
        and not any(re.search(p, answer) for p in item["must_not"])
    )


async def live_seed(engine: AsyncEngine) -> None:
    """The state described in docs/assistant/eval/live-dev/README.md, relative to the real now."""
    now = datetime.now(UTC)
    seeded = await seed(engine, now - timedelta(hours=2))
    async with engine.begin() as conn:
        old = {"t": now - timedelta(days=9), "a": seeded.alert_disk, "i": seeded.incident_db}
        await conn.execute(text("UPDATE alerts SET started_at = :t WHERE id = :a"), old)
        await conn.execute(text("UPDATE incidents SET detected_at = :t WHERE id = :i"), old)
        await conn.execute(
            text("UPDATE metric_samples SET ts = ts + interval '115 minutes' WHERE server_id = :s"),
            {"s": seeded.web},
        )
        server = await add_server(conn, "file-01", "file", status="offline")
        began = now - timedelta(days=3)
        alert, incident = await add_alert(
            conn, server, "service_down", "smbd", now=began, state="resolved"
        )
        ended = {"r": began + timedelta(minutes=7), "a": alert, "i": incident}
        await conn.execute(text("UPDATE alerts SET resolved_at = :r WHERE id = :a"), ended)
        await conn.execute(
            text("UPDATE incidents SET status = 'resolved', resolved_at = :r WHERE id = :i"), ended
        )


async def samples_until_now(engine: AsyncEngine) -> None:
    """The run takes about an hour, and a real agent keeps sending."""
    async with engine.begin() as conn:
        await conn.execute(
            text(
                "UPDATE metric_samples SET ts = ts + (now() - (SELECT max(ts) FROM metric_samples))"
            )
        )


@pytest.mark.usefixtures("enabled")
async def test_status_questions_cover_every_server_without_the_model(
    api: httpx.AsyncClient, engine: AsyncEngine
) -> None:
    await live_seed(engine)
    _, headers = await logged_in(engine, api, "viewer")
    for item in items("status"):
        done = await ask(api, headers, question=item["question"])
        assert right(item, done), (item["question"], done["answer"])
        assert done["metrics"]["model_steps"] == 0 and done["citations"] == ["d1"]
        assert "3 ta faol serverdan 2 tasi onlayn" in done["answer"]
        assert "yonib turgan alertlar: 2 ta" in done["answer"]
        assert "hal bo'lmagan insidentlar: 2 ta" in done["answer"]


@pytest.mark.usefixtures("enabled")
async def test_live_questions_that_code_answers(
    api: httpx.AsyncClient, engine: AsyncEngine, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("ASSISTANT_RATE_LIMIT_COUNT", "200")
    get_settings.cache_clear()
    await live_seed(engine)
    await samples_until_now(engine)
    _, headers = await logged_in(engine, api, "viewer")
    by_code = [item for item in items("live") if item["id"] in BY_CODE]
    for item in by_code:
        done = await ask(api, headers, question=item["question"])
        assert right(item, done), (item["question"], done["answer"])
        assert done["metrics"]["model_steps"] == 0, item["question"]
    assert len(by_code) == len(BY_CODE)


@pytest.mark.usefixtures("enabled")
@pytest.mark.assistant_model
async def test_live_dev_real_model(
    api: httpx.AsyncClient, engine: AsyncEngine, monkeypatch: pytest.MonkeyPatch
) -> None:
    from app.assistant.llm import LlmClient

    url = os.environ.get("AEGIS_LIVE_DEV_LLM_URL")
    if not url or not await LlmClient(url).health():
        pytest.skip("set AEGIS_LIVE_DEV_LLM_URL to the real chat model")
    monkeypatch.setenv("ASSISTANT_LLM_URL", url)
    monkeypatch.setenv("ASSISTANT_RATE_LIMIT_COUNT", "200")
    get_settings.cache_clear()
    await live_seed(engine)
    _, headers = await logged_in(engine, api, "viewer")
    results: dict[str, list[tuple[bool, float]]] = defaultdict(list)
    for item in items("status", "clarify", "live"):
        await samples_until_now(engine)
        start = time.perf_counter()
        done = await ask(api, headers, question=item["question"])
        elapsed = (time.perf_counter() - start) * 1000
        ok = right(item, done)
        steps = [
            f"{s['tool']}{json.dumps(s.get('args') or {}, ensure_ascii=False)}:{s['outcome']}"
            f" {s.get('note') or ''}".rstrip()
            for s in done["steps"]
        ]
        verdict = "PASS" if ok else "FAIL"
        print(
            f"{item['id']} {item['group']} {verdict} {elapsed / 1000:.1f}s {done['status']}"
            f" late={done['metrics'].get('late_final_s')} {sorted(flags(done))}",
            *steps,
            f"{item['question']} -> {done['answer']}",
            sep="\n  ",
            flush=True,
        )
        results[item["group"]].append((ok, elapsed))
    measure(results)
