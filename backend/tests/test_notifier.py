"""Outbox delivery. The only non-real part is Telegram itself: a local stub HTTP server plays the
Bot API (the real network boundary). Database and all logic are real."""

import json
import threading
from collections.abc import Iterator
from datetime import UTC, datetime, timedelta
from http.server import BaseHTTPRequestHandler, HTTPServer

import httpx
import pytest
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncEngine

from app.analyzer.notifier import describe_startup, process_outbox
from app.core.config import Settings

TOKEN = "123456:SECRET-test-token-xyz"
NOW = datetime.now(UTC).replace(microsecond=0)


class StubTelegram:
    """Scripted responses: a list of (status, body); the last entry repeats."""

    def __init__(self) -> None:
        self.script: list[tuple[int, str]] = [(200, '{"ok": true}')]
        self.requests: list[tuple[str, dict]] = []
        stub = self

        class Handler(BaseHTTPRequestHandler):
            def do_POST(self) -> None:
                n = int(self.headers.get("Content-Length", 0))
                stub.requests.append((self.path, json.loads(self.rfile.read(n))))
                i = min(len(stub.requests) - 1, len(stub.script) - 1)
                status, body = stub.script[i]
                self.send_response(status)
                self.send_header("Content-Type", "application/json")
                self.end_headers()
                self.wfile.write(body.encode())

            def log_message(self, *_: object) -> None:
                pass

        self.server = HTTPServer(("127.0.0.1", 0), Handler)
        self.url = f"http://127.0.0.1:{self.server.server_port}"
        threading.Thread(target=self.server.serve_forever, daemon=True).start()

    def close(self) -> None:
        self.server.shutdown()
        self.server.server_close()


@pytest.fixture
def stub() -> Iterator[StubTelegram]:
    s = StubTelegram()
    yield s
    s.close()


def cfg(stub: StubTelegram | None, **over: object) -> Settings:
    base: dict = {
        "telegram_bot_token": TOKEN if stub else None,
        "telegram_chat_id": "777" if stub else None,
        "telegram_api_base": stub.url if stub else "http://unused.invalid",
        "notify_backoff_base_seconds": 5,
    }
    return Settings(**(base | over))  # type: ignore[arg-type]


async def enqueue(engine: AsyncEngine, body: str = "🔴 KRITIK | web-01 | test | #abcd1234") -> None:
    async with engine.begin() as c:
        await c.execute(
            text(
                "INSERT INTO notifications (channel, recipient, kind, payload, next_attempt_at) "
                "VALUES ('telegram', '777', 'incident_opened', CAST(:p AS jsonb), :now)"
            ),
            {"p": json.dumps({"text": body}), "now": NOW},
        )


async def row(engine: AsyncEngine):
    async with engine.connect() as c:
        return (await c.execute(text("SELECT * FROM notifications"))).one()


async def test_without_token_rows_become_disabled_and_nothing_is_sent(
    engine: AsyncEngine,
) -> None:
    await enqueue(engine)
    settings = cfg(None)
    assert "DISABLED" in describe_startup(settings)
    async with httpx.AsyncClient() as client:
        assert await process_outbox(engine, settings, client, NOW) == 1
    n = await row(engine)
    assert (n.status, n.attempts) == ("disabled", 0)
    assert "not configured" in n.last_error


async def test_partial_config_is_also_disabled(engine: AsyncEngine, stub: StubTelegram) -> None:
    await enqueue(engine)
    settings = cfg(stub, telegram_chat_id=None)
    assert not settings.telegram_configured
    async with httpx.AsyncClient() as client:
        await process_outbox(engine, settings, client, NOW)
    assert (await row(engine)).status == "disabled" and stub.requests == []


def test_startup_line_never_contains_the_token(stub: StubTelegram) -> None:
    line = describe_startup(cfg(stub))
    assert "ENABLED" in line and TOKEN not in line and "SECRET" not in line


async def test_success_marks_sent_and_posts_expected_request(
    engine: AsyncEngine, stub: StubTelegram
) -> None:
    await enqueue(engine, "✅ Hal bo'ldi | web-01 | davomiyligi 3 daq 20 s | #abcd1234")
    async with httpx.AsyncClient() as client:
        await process_outbox(engine, cfg(stub), client, NOW)
    n = await row(engine)
    assert (n.status, n.attempts, n.last_error) == ("sent", 1, None)
    assert n.sent_at == NOW
    ((path, body),) = stub.requests
    assert path == f"/bot{TOKEN}/sendMessage"
    assert body["chat_id"] == "777"
    assert body["text"].startswith("✅ Hal bo'ldi | web-01")


async def test_retries_with_backoff_then_fails_after_5_attempts(
    engine: AsyncEngine, stub: StubTelegram
) -> None:
    stub.script = [(500, '{"ok": false, "description": "boom"}')]
    await enqueue(engine)
    settings = cfg(stub)
    async with httpx.AsyncClient() as client:
        t = NOW
        for attempt in range(1, 6):
            assert await process_outbox(engine, settings, client, t) == 1
            n = await row(engine)
            assert n.attempts == attempt
            if attempt < 5:
                assert n.status == "pending"
                # exponential backoff: 5, 10, 20, 40 s
                assert n.next_attempt_at == t + timedelta(seconds=5 * 2 ** (attempt - 1))
                # not due yet -> a pass right now does nothing
                assert await process_outbox(engine, settings, client, t) == 0
                t = n.next_attempt_at
        n = await row(engine)
        assert (n.status, n.attempts) == ("failed", 5)
        assert "HTTP 500" in n.last_error and TOKEN not in n.last_error
        # terminal: never touched again
        assert await process_outbox(engine, settings, client, t + timedelta(days=1)) == 0
    assert len(stub.requests) == 5


async def test_recovers_after_transient_failures(engine: AsyncEngine, stub: StubTelegram) -> None:
    stub.script = [(429, '{"ok": false}'), (502, "bad gateway"), (200, '{"ok": true}')]
    await enqueue(engine)
    settings = cfg(stub)
    async with httpx.AsyncClient() as client:
        t = NOW
        for _ in range(3):
            await process_outbox(engine, settings, client, t)
            t += timedelta(minutes=5)
    n = await row(engine)
    assert (n.status, n.attempts, n.last_error) == ("sent", 3, None)


async def test_ok_false_with_http_200_counts_as_failure(
    engine: AsyncEngine, stub: StubTelegram
) -> None:
    stub.script = [(200, '{"ok": false, "description": "chat not found"}')]
    await enqueue(engine)
    async with httpx.AsyncClient() as client:
        await process_outbox(engine, cfg(stub), client, NOW)
    n = await row(engine)
    assert n.status == "pending" and "chat not found" in n.last_error


async def test_token_is_redacted_from_errors(engine: AsyncEngine, stub: StubTelegram) -> None:
    stub.script = [(404, f'{{"ok": false, "description": "no such bot {TOKEN}"}}')]
    await enqueue(engine)
    async with httpx.AsyncClient() as client:
        await process_outbox(engine, cfg(stub), client, NOW)
    n = await row(engine)
    assert TOKEN not in n.last_error and "<token>" in n.last_error


async def test_unreachable_telegram_is_a_retryable_failure_without_token_leak(
    engine: AsyncEngine,
) -> None:
    await enqueue(engine)
    dead = StubTelegram()
    settings = cfg(dead)
    dead.close()  # port now refuses connections
    async with httpx.AsyncClient() as client:
        await process_outbox(engine, settings, client, NOW)
    n = await row(engine)
    assert n.status == "pending" and n.attempts == 1
    assert TOKEN not in n.last_error and "SECRET" not in n.last_error
