import json
from datetime import UTC, datetime, timedelta

import httpx
import pytest
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncEngine

from tests.helpers import enroll

URL = "/api/v1/ingest/metrics"


def iso(dt: datetime) -> str:
    return dt.isoformat()


def payload(samples: list[dict] | None = None, hostname: str = "web-01", **over: object) -> dict:
    now = datetime.now(UTC)
    if samples is None:
        samples = [
            {"ts": iso(now), "metric": "cpu.percent", "label": "", "value": 12.5},
            {"ts": iso(now), "metric": "disk.used_percent", "label": "/", "value": 40.0},
            {"ts": iso(now), "metric": "service.up", "label": "nginx", "value": 1},
        ]
    return {
        "hostname": hostname,
        "agent_version": "0.1.0",
        "sent_at": iso(now),
        "samples": samples,
    } | over


def auth(token: str) -> dict[str, str]:
    return {"Authorization": f"Bearer {token}"}


async def count_samples(engine: AsyncEngine) -> int:
    async with engine.connect() as conn:
        return await conn.scalar(text("SELECT count(*) FROM metric_samples"))


async def test_valid_batch_is_stored_and_server_updated(
    engine: AsyncEngine, client: httpx.AsyncClient
) -> None:
    async with engine.begin() as conn:
        token = await enroll(conn)
    resp = await client.post(URL, json=payload(), headers=auth(token))
    assert resp.status_code == 200, resp.text
    body = resp.json()
    assert body["accepted"] == 3
    assert body["duplicates"] == 0
    assert abs(body["skew_seconds"]) < 5
    assert body["skew_warning"] is False

    async with engine.connect() as conn:
        rows = (
            await conn.execute(text("SELECT metric, label, value FROM metric_samples ORDER BY 1"))
        ).all()
        srv = (
            await conn.execute(
                text(
                    "SELECT status, last_seen_at, agent_version FROM servers "
                    "WHERE hostname='web-01'"
                )
            )
        ).one()
        audits = await conn.scalar(
            text("SELECT count(*) FROM audit_logs WHERE action='server.online'")
        )
    assert [(r.metric, r.label, r.value) for r in rows] == [
        ("cpu.percent", "", 12.5),
        ("disk.used_percent", "/", 40.0),
        ("service.up", "nginx", 1.0),
    ]
    assert srv.status == "online"
    assert srv.agent_version == "0.1.0"
    assert datetime.now(UTC) - srv.last_seen_at < timedelta(seconds=10)
    # first contact (unknown -> online) and later batches write no audit row
    assert audits == 0


@pytest.mark.parametrize(
    "headers", [{}, {"Authorization": "Bearer nope"}, {"Authorization": "Basic x"}]
)
async def test_bad_or_missing_token_is_401(
    engine: AsyncEngine, client: httpx.AsyncClient, headers: dict[str, str]
) -> None:
    async with engine.begin() as conn:
        await enroll(conn)
    resp = await client.post(URL, json=payload(), headers=headers)
    assert resp.status_code == 401
    assert await count_samples(engine) == 0


async def test_inactive_server_and_hostname_mismatch_are_403(
    engine: AsyncEngine, client: httpx.AsyncClient
) -> None:
    async with engine.begin() as conn:
        token = await enroll(conn, "web-01")
        dead = await enroll(conn, "old-01", is_active=False)
    assert (
        await client.post(URL, json=payload(hostname="db-01"), headers=auth(token))
    ).status_code == 403
    assert (
        await client.post(URL, json=payload(hostname="old-01"), headers=auth(dead))
    ).status_code == 403
    assert await count_samples(engine) == 0


async def test_unknown_metric_is_422(engine: AsyncEngine, client: httpx.AsyncClient) -> None:
    async with engine.begin() as conn:
        token = await enroll(conn)
    bad = [{"ts": iso(datetime.now(UTC)), "metric": "gpu.temp", "label": "", "value": 1}]
    resp = await client.post(URL, json=payload(bad), headers=auth(token))
    assert resp.status_code == 422
    assert "unknown metric" in resp.text
    assert await count_samples(engine) == 0


async def test_out_of_range_timestamps_are_skipped_valid_ones_stored(
    engine: AsyncEngine, client: httpx.AsyncClient
) -> None:
    async with engine.begin() as conn:
        token = await enroll(conn)
    now = datetime.now(UTC)

    def s(ts: datetime) -> dict:
        return {"ts": iso(ts), "metric": "cpu.percent", "label": "", "value": 1}

    batch = [
        s(now),
        s(now - timedelta(seconds=15)),
        s(now + timedelta(seconds=300)),
        s(now - timedelta(hours=25)),
        s(now - timedelta(hours=26)),
    ]
    resp = await client.post(URL, json=payload(batch), headers=auth(token))
    assert resp.status_code == 200
    body = resp.json()
    assert body["accepted"] == 2
    assert body["duplicates"] == 0
    assert body["rejected"] == 3
    assert body["rejected_reasons"] == {"timestamp_too_far_in_future": 1, "timestamp_too_old": 2}
    assert await count_samples(engine) == 2


async def test_batch_with_only_bad_timestamps_is_200_with_nothing_stored(
    engine: AsyncEngine, client: httpx.AsyncClient
) -> None:
    async with engine.begin() as conn:
        token = await enroll(conn)
    bad = [
        {
            "ts": iso(datetime.now(UTC) + timedelta(hours=1)),
            "metric": "cpu.percent",
            "label": "",
            "value": 1,
        }
    ]
    resp = await client.post(URL, json=payload(bad), headers=auth(token))
    assert resp.status_code == 200
    assert resp.json()["rejected"] == 1
    assert await count_samples(engine) == 0


async def test_oversized_content_length_is_413_before_parsing(
    engine: AsyncEngine, client: httpx.AsyncClient
) -> None:
    async with engine.begin() as conn:
        token = await enroll(conn)
    # Not even valid JSON: a 413 (not 422) proves the body was never parsed.
    resp = await client.post(
        URL,
        content=b"x" * (1024 * 1024 + 1),
        headers=auth(token) | {"Content-Type": "application/json"},
    )
    assert resp.status_code == 413
    # exactly at the limit is not rejected by the size check (fails later as invalid JSON)
    resp = await client.post(
        URL,
        content=b"x" * (1024 * 1024),
        headers=auth(token) | {"Content-Type": "application/json"},
    )
    assert resp.status_code == 422


async def test_oversized_streaming_body_without_content_length_is_413(
    engine: AsyncEngine, client: httpx.AsyncClient
) -> None:
    async with engine.begin() as conn:
        token = await enroll(conn)

    async def chunks():
        for _ in range(20):  # 20 x 64 KiB = 1.25 MiB, sent chunked (no Content-Length)
            yield b"x" * 65536

    resp = await client.post(
        URL, content=chunks(), headers=auth(token) | {"Content-Type": "application/json"}
    )
    assert resp.status_code == 413
    assert await count_samples(engine) == 0


async def test_non_finite_value_is_rejected(engine: AsyncEngine, client: httpx.AsyncClient) -> None:
    async with engine.begin() as conn:
        token = await enroll(conn)
    for literal in ("NaN", "Infinity", "-Infinity"):
        raw = json.dumps(payload()).replace('"value": 12.5', f'"value": {literal}')
        assert literal in raw
        resp = await client.post(
            URL, content=raw, headers={**auth(token), "Content-Type": "application/json"}
        )
        assert resp.status_code == 422, literal
    assert await count_samples(engine) == 0


async def test_batch_size_limit(engine: AsyncEngine, client: httpx.AsyncClient) -> None:
    async with engine.begin() as conn:
        token = await enroll(conn)
    now = datetime.now(UTC)

    def many(n: int) -> list[dict]:
        return [
            {
                "ts": iso(now - timedelta(milliseconds=i)),
                "metric": "cpu.percent",
                "label": "",
                "value": 1,
            }
            for i in range(n)
        ]

    ok = await client.post(URL, json=payload(many(1000)), headers=auth(token))
    assert ok.status_code == 200
    assert ok.json()["accepted"] == 1000
    too_many = await client.post(URL, json=payload(many(1001)), headers=auth(token))
    assert too_many.status_code == 422


async def test_duplicate_resend_is_idempotent(
    engine: AsyncEngine, client: httpx.AsyncClient
) -> None:
    async with engine.begin() as conn:
        token = await enroll(conn)
    body = payload()
    first = await client.post(URL, json=body, headers=auth(token))
    second = await client.post(URL, json=body, headers=auth(token))
    assert first.json()["accepted"] == 3
    assert second.json()["accepted"] == 0
    assert second.json()["duplicates"] == 3
    assert await count_samples(engine) == 3


async def test_clock_skew_reported_not_applied(
    engine: AsyncEngine, client: httpx.AsyncClient
) -> None:
    async with engine.begin() as conn:
        token = await enroll(conn)
    now = datetime.now(UTC)
    sent_at = now - timedelta(seconds=90)  # agent clock 90 s behind
    ts = now - timedelta(seconds=95)
    s = [{"ts": iso(ts), "metric": "cpu.percent", "label": "", "value": 1}]
    resp = await client.post(URL, json=payload(s, sent_at=iso(sent_at)), headers=auth(token))
    assert resp.status_code == 200
    assert 85 < resp.json()["skew_seconds"] < 100
    assert resp.json()["skew_warning"] is True
    async with engine.connect() as conn:
        stored = await conn.scalar(text("SELECT ts FROM metric_samples"))
    assert stored == ts  # timestamps are never silently shifted


async def test_timestamps_without_timezone_are_rejected(
    engine: AsyncEngine, client: httpx.AsyncClient
) -> None:
    async with engine.begin() as conn:
        token = await enroll(conn)
    s = [{"ts": "2026-01-01T00:00:00", "metric": "cpu.percent", "label": "", "value": 1}]
    resp = await client.post(URL, json=payload(s), headers=auth(token))
    assert resp.status_code == 422


async def test_ingest_after_offline_marks_online_and_audits(
    engine: AsyncEngine, client: httpx.AsyncClient
) -> None:
    async with engine.begin() as conn:
        token = await enroll(
            conn, status="offline", last_seen_at=datetime.now(UTC) - timedelta(hours=1)
        )
    resp = await client.post(URL, json=payload(), headers=auth(token))
    assert resp.status_code == 200
    async with engine.connect() as conn:
        status = await conn.scalar(text("SELECT status FROM servers WHERE hostname='web-01'"))
        audit = (
            await conn.execute(
                text(
                    "SELECT actor_type, details FROM audit_logs WHERE action='server.online' "
                    "ORDER BY id DESC LIMIT 1"
                )
            )
        ).one()
    assert status == "online"
    assert audit.actor_type == "system"
    assert audit.details["hostname"] == "web-01"
