"""Helpers for the assistant tests: real rows in the test database, the real read-only role."""

import json
import threading
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from typing import Any
from uuid import UUID

from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncConnection, AsyncEngine

from app.assistant.format import utf8_bytes
from app.assistant.proposals import Actor
from app.assistant.tools import ToolContext, assistant_engine, load_enums
from app.core.config import get_settings
from app.responder.playbooks import LoadedPlaybook, Playbook, sync_playbooks
from tests.responder_helpers import add_alert, add_server, playbook_dict

NOW = datetime(2026, 12, 5, 12, 0, 0, tzinfo=UTC)

OPERATOR = Actor("user", "op-test", "operator")
VIEWER = Actor("user", "viewer-test", "viewer")
ADMIN_CLI = Actor("system", "cli", "admin")


@asynccontextmanager
async def ro_conn() -> AsyncIterator[AsyncConnection]:
    """A connection of the aegis_assistant role (ASSISTANT_DB_PASSWORD from the root .env)."""
    eng = assistant_engine(get_settings())
    try:
        async with eng.connect() as conn:
            yield conn
    finally:
        await eng.dispose()


class StubModel:
    """A LOCAL HTTP server in place of llama-server (like StubTelegram): the real LlmClient talks to
    it. It returns the given steps in order (a string: text cut by the token limit) and keeps every
    request. For the orchestrator's own
    branches only: what the model really answers is measured with the real one."""

    def __init__(self, *steps: dict[str, Any] | str) -> None:
        self.requests: list[dict[str, Any]] = []
        left = list(steps)
        stub = self

        class Handler(BaseHTTPRequestHandler):
            def log_message(self, *a: Any) -> None:
                pass

            def do_POST(self) -> None:
                stub.requests.append(
                    json.loads(self.rfile.read(int(self.headers["content-length"])))
                )
                step = left.pop(0)
                cut = isinstance(step, str)
                choice = {
                    "delta": {"content": step if cut else json.dumps(step)},
                    "finish_reason": "length" if cut else "stop",
                }
                raw = f"data: {json.dumps({'choices': [choice]})}\n\ndata: [DONE]\n\n".encode()
                self.send_response(200)
                self.send_header("content-type", "text/event-stream")
                self.send_header("content-length", str(len(raw)))
                self.end_headers()
                self.wfile.write(raw)

        self._server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        self.url = f"http://127.0.0.1:{self._server.server_port}"
        self._thread = threading.Thread(target=self._server.serve_forever, daemon=True)

    def __enter__(self) -> "StubModel":
        self._thread.start()
        return self

    def __exit__(self, *exc: object) -> None:
        self._server.shutdown()
        self._server.server_close()

    def told(self, n: int) -> str:
        """The last message of request `n`."""
        return str(self.requests[n]["messages"][-1]["content"])

    def tools(self, n: int) -> set[str]:
        """The tools the grammar of request `n` allows."""
        schema = self.requests[n]["response_format"]["json_schema"]["schema"]
        return {branch["properties"]["tool"]["const"] for branch in schema["anyOf"]}


async def tool_ctx(conn: AsyncConnection, budget: int = 600, now: datetime = NOW) -> ToolContext:
    """Deterministic context: utf8 byte counts stand in for tokens (an upper bound for byte-level
    BPE: every token covers at least one byte). The real tokenizer is used in test-assistant."""
    return ToolContext(
        conn=conn,
        settings=get_settings(),
        now=now,
        count=utf8_bytes,
        enums=await load_enums(conn),
        budget_left=budget,
        next_block=1,
    )


@dataclass
class Seeded:
    web: UUID
    db: UUID
    alert_cpu: UUID
    incident_web: UUID
    alert_disk: UUID
    incident_db: UUID


async def seed(engine: AsyncEngine, now: datetime = NOW) -> Seeded:
    """web-01: firing cpu_high (open incident); db-01: firing disk_warn; some metric samples."""
    async with engine.begin() as conn:
        web = await add_server(conn, "web-01", "web")
        db = await add_server(conn, "db-01", "db")
        a_cpu, i_web = await add_alert(conn, web, "cpu_high", "", "critical", now=now)
        a_disk, i_db = await add_alert(conn, db, "disk_warn", "/var", "warning", now=now)
        await conn.execute(
            text(
                "UPDATE alerts SET metric = CASE rule_key WHEN 'cpu_high' THEN 'cpu.percent' "
                "ELSE 'disk.used_percent' END, observed_value = CASE rule_key WHEN 'cpu_high' "
                "THEN 97.25 ELSE 86.4 END, threshold_value = CASE rule_key WHEN 'cpu_high' "
                "THEN 90 ELSE 85 END WHERE id IN (:a, :b)"
            ),
            {"a": a_cpu, "b": a_disk},
        )
        for k, v in enumerate([10.0, 20.0, 97.5, 95.0]):
            await conn.execute(
                text(
                    "INSERT INTO metric_samples (server_id, ts, metric, label, value) "
                    "VALUES (:s, :ts, 'cpu.percent', '', :v)"
                ),
                {"s": web, "ts": now - timedelta(minutes=10 - k), "v": v},
            )
    return Seeded(web, db, a_cpu, i_web, a_disk, i_db)


async def many_alerts(engine: AsyncEngine, server_id: UUID, n: int, now: datetime = NOW) -> None:
    async with engine.begin() as conn:
        for k in range(n):
            await add_alert(
                conn, server_id, "mem_high", f"m{k}", "warning", now=now, state="resolved"
            )
            await conn.execute(
                text(
                    "UPDATE alerts SET started_at = :t, resolved_at = :r WHERE label = :l "
                    "AND server_id = :s"
                ),
                {
                    "t": now - timedelta(minutes=30 + k),
                    "r": now - timedelta(minutes=20 + k),
                    "l": f"m{k}",
                    "s": server_id,
                },
            )


async def playbooks(engine: AsyncEngine) -> dict[str, UUID]:
    """Installed in ONE sync (a sync disables every playbook it is not given):
    L1 restart (service_down), L3 kill-like (cpu_high on web), L2 cleanup (disk_warn on web)."""
    defs = [
        playbook_dict(),
        playbook_dict(
            key="kill_cpu_hog",
            name="Kill",
            risk_level="L3",
            trigger={"rule_keys": ["cpu_high"]},
            applies_to_roles=["web"],
            steps=[{"type": "service.restart", "params": {"service": "nginx"}}],
            post_check=None,
            approval_timeout_seconds=600,
        ),
        playbook_dict(
            key="cleanup_old_logs",
            name="Cleanup",
            risk_level="L2",
            trigger={"rule_keys": ["disk_warn"]},
            applies_to_roles=["web"],
            steps=[{"type": "service.restart", "params": {"service": "nginx"}}],
            post_check=None,
        ),
    ]
    loaded = [
        LoadedPlaybook(Playbook.model_validate(d), "sha-" + d["key"], None)  # type: ignore[arg-type]
        for d in defs
    ]
    async with engine.begin() as conn:
        await sync_playbooks(conn, loaded)
        rows = await conn.execute(text("SELECT key, id FROM playbooks WHERE enabled"))
        return {r.key: r.id for r in rows}
