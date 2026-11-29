import hashlib
from datetime import UTC, datetime
from pathlib import Path

import httpx
import pytest
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncEngine

from app import cli
from app.db.session import dispose_engine

RULES_FILE = Path(__file__).resolve().parents[2] / "deploy" / "rules" / "static.yml"


async def run_cli(*argv: str) -> int:
    try:
        return await cli._run(list(argv))
    finally:
        await dispose_engine()


def token_from(out: str) -> str:
    return out.strip().splitlines()[-1].split()[-1]


def ingest_body() -> dict:
    now = datetime.now(UTC).isoformat()
    return {
        "hostname": "web-01",
        "agent_version": "t",
        "sent_at": now,
        "samples": [{"ts": now, "metric": "cpu.percent", "label": "", "value": 1.0}],
    }


async def test_add_stores_only_hash_prints_token_once_and_audits(
    engine: AsyncEngine, client: httpx.AsyncClient, capsys: pytest.CaptureFixture[str]
) -> None:
    assert await run_cli("servers", "add", "--hostname", "web-01", "--role", "web") == 0
    token = token_from(capsys.readouterr().out)
    assert len(token) >= 43  # token_urlsafe(32)

    async with engine.connect() as conn:
        row = (await conn.execute(text("SELECT * FROM servers WHERE hostname='web-01'"))).one()
        audit = (
            await conn.execute(
                text(
                    "SELECT details FROM audit_logs WHERE action='server.created' "
                    "ORDER BY id DESC LIMIT 1"
                )
            )
        ).scalar_one()
        token_anywhere = await conn.scalar(
            text("SELECT count(*) FROM audit_logs WHERE details::text LIKE :t"), {"t": f"%{token}%"}
        )
    assert row.agent_token_hash == hashlib.sha256(token.encode()).hexdigest()
    assert token not in str(tuple(row))
    assert token_anywhere == 0
    assert audit["hostname"] == "web-01"
    # the printed token really authenticates
    resp = await client.post(
        "/api/v1/ingest/metrics", json=ingest_body(), headers={"Authorization": f"Bearer {token}"}
    )
    assert resp.status_code == 200


async def test_add_duplicate_fails(engine: AsyncEngine) -> None:
    assert await run_cli("servers", "add", "--hostname", "web-01") == 0
    assert await run_cli("servers", "add", "--hostname", "web-01") == cli.EXIT_EXISTS


async def test_rotate_token_invalidates_old_token(
    engine: AsyncEngine, client: httpx.AsyncClient, capsys: pytest.CaptureFixture[str]
) -> None:
    await run_cli("servers", "add", "--hostname", "web-01", "--quiet")
    old = capsys.readouterr().out.strip()
    assert await run_cli("servers", "rotate-token", "--hostname", "web-01", "--quiet") == 0
    new = capsys.readouterr().out.strip()
    assert new != old

    url = "/api/v1/ingest/metrics"
    r_old = await client.post(url, json=ingest_body(), headers={"Authorization": f"Bearer {old}"})
    r_new = await client.post(url, json=ingest_body(), headers={"Authorization": f"Bearer {new}"})
    assert (r_old.status_code, r_new.status_code) == (401, 200)
    async with engine.connect() as conn:
        n = await conn.scalar(
            text("SELECT count(*) FROM audit_logs WHERE action='server.token_rotated'")
        )
    assert n >= 1
    assert await run_cli("servers", "rotate-token", "--hostname", "nope") == cli.EXIT_NOT_FOUND


async def test_deactivate_and_list(
    engine: AsyncEngine, client: httpx.AsyncClient, capsys: pytest.CaptureFixture[str]
) -> None:
    await run_cli("servers", "add", "--hostname", "web-01", "--quiet")
    token = capsys.readouterr().out.strip()
    assert await run_cli("servers", "deactivate", "--hostname", "web-01") == 0
    capsys.readouterr()
    resp = await client.post(
        "/api/v1/ingest/metrics", json=ingest_body(), headers={"Authorization": f"Bearer {token}"}
    )
    assert resp.status_code == 403
    assert await run_cli("servers", "list") == 0
    out = capsys.readouterr().out
    assert "web-01" in out
    assert token not in out
    async with engine.connect() as conn:
        n = await conn.scalar(
            text("SELECT count(*) FROM audit_logs WHERE action='server.deactivated'")
        )
    assert n >= 1


async def test_alerts_and_incidents_cli(
    engine: AsyncEngine, capsys: pytest.CaptureFixture[str]
) -> None:

    from app.analyzer.engine import run_cycle
    from app.analyzer.rules import load_rules
    from app.core.config import Settings
    from tests.helpers import add_samples, make_server

    rules = load_rules(RULES_FILE)
    now = datetime.now(UTC).replace(microsecond=0)
    async with engine.begin() as conn:
        sid = await make_server(conn, "web-01")
        await add_samples(conn, sid, "service.up", [0, 0, 0], end=now, label="nginx")
    settings = Settings(telegram_bot_token=None, telegram_chat_id=None)  # type: ignore[call-arg]
    await run_cycle(engine, rules, settings, now)

    assert await run_cli("alerts", "list", "--state", "firing") == 0
    out = capsys.readouterr().out
    assert "service_down" in out and "nginx" in out and "critical" in out
    assert await run_cli("alerts", "list", "--state", "resolved") == 0
    assert "service_down" not in capsys.readouterr().out

    assert await run_cli("incidents", "list", "--status", "open") == 0
    out = capsys.readouterr().out
    assert "web-01" in out and "nginx xizmati ishlamayapti" in out
    short = out.splitlines()[1].split()[0]
    assert len(short) == 8

    assert await run_cli("incidents", "show", short) == 0
    out = capsys.readouterr().out
    assert "web-01" in out and "alert.firing" in out and "incident.opened" in out
    assert "first_breach=" in out

    assert await run_cli("incidents", "show", "ffffffffffff") == 3
    assert await run_cli("incidents", "list", "--status", "resolved") == 0
    assert "web-01" not in capsys.readouterr().out
