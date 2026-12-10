"""Helpers for the responder tests. Real PostgreSQL everywhere; the Telegram Bot API is replaced
by a LOCAL stub HTTP server (StubTelegram) that the real httpx client talks to; the agent is
simulated by updating the `commands` row the responder queued (`agent_finishes`) — the real
backend<->agent channel has its own tests (Stage 5) and the stage's end-to-end run on the testbed.
"""

import json
import threading
from datetime import UTC, datetime, timedelta
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from typing import Any
from uuid import UUID

from pydantic import SecretStr
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncConnection, AsyncEngine

from app.core.config import Settings, get_settings
from app.responder.playbooks import LoadedPlaybook, Playbook, sync_playbooks

CHAT_ID = "4242"
TOKEN = "TEST-TOKEN-123"
BOT_NAME = "AegisTestBot"


def settings_for(stub: "StubTelegram | None" = None, **update: Any) -> Settings:
    base: dict[str, Any] = {
        "autoremediation_enabled": True,
        "responder_hmac_key": SecretStr("unit-test-secret"),
        "telegram_bot_token": SecretStr(TOKEN) if stub else None,
        "telegram_chat_id": CHAT_ID if stub else None,
        "telegram_api_base": stub.url if stub else "http://127.0.0.1:9",
    }
    return get_settings().model_copy(update=base | update)


# ---------------------------------------------------------------------------- Telegram stub


class StubTelegram:
    """Records every Bot API call. `fail_next` makes the next calls answer HTTP 500."""

    def __init__(self) -> None:
        self.calls: list[tuple[str, dict[str, Any]]] = []
        self.updates: list[dict[str, Any]] = []
        self.fail = False
        self._next_message_id = 100
        stub = self

        class Handler(BaseHTTPRequestHandler):
            def log_message(self, *a: Any) -> None:
                pass

            def do_POST(self) -> None:
                length = int(self.headers.get("content-length", 0))
                payload = json.loads(self.rfile.read(length) or b"{}")
                method = self.path.rsplit("/", 1)[-1]
                assert self.path.startswith(f"/bot{TOKEN}/"), self.path
                if stub.fail:
                    self.send_response(500)
                    body = {"ok": False, "description": f"boom {TOKEN}"}
                else:
                    stub.calls.append((method, payload))
                    self.send_response(200)
                    body = {"ok": True, "result": stub._result(method, payload)}
                raw = json.dumps(body).encode()
                self.send_header("content-type", "application/json")
                self.send_header("content-length", str(len(raw)))
                self.end_headers()
                self.wfile.write(raw)

        self._server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        self.url = f"http://127.0.0.1:{self._server.server_port}"
        self._thread = threading.Thread(target=self._server.serve_forever, daemon=True)

    def _result(self, method: str, payload: dict[str, Any]) -> Any:
        if method == "sendMessage":
            self._next_message_id += 1
            return {"message_id": self._next_message_id}
        if method == "getMe":
            return {"id": 1, "is_bot": True, "username": BOT_NAME}
        if method == "getUpdates":
            offset = payload.get("offset") or 0
            return [u for u in self.updates if u["update_id"] >= offset]
        return True

    def __enter__(self) -> "StubTelegram":
        self._thread.start()
        return self

    def __exit__(self, *exc: object) -> None:
        self._server.shutdown()
        self._server.server_close()

    def of(self, method: str) -> list[dict[str, Any]]:
        return [p for m, p in self.calls if m == method]

    def callback(
        self, data: str, *, from_id: int, chat_id: str = CHAT_ID, update_id: int | None = None
    ) -> dict[str, Any]:
        cb = {
            "id": f"cb{len(self.updates) + 1}",
            "from": {"id": from_id},
            "message": {"chat": {"id": int(chat_id)}, "message_id": 1},
            "data": data,
        }
        self.updates.append({"update_id": update_id or len(self.updates) + 1, "callback_query": cb})
        return cb


# ---------------------------------------------------------------------------------- DB seed


def playbook_dict(**over: Any) -> dict[str, Any]:
    base: dict[str, Any] = {
        "key": "restart_failed_service",
        "name": "Restart",
        "risk_level": "L1",
        "trigger": {"rule_keys": ["service_down"]},
        "steps": [{"type": "service.restart", "params": {"service": "{label}"}}],
        "post_check": {"within_seconds": 120, "expect": "alert_resolved"},
        "cooldown_seconds": 120,
        "max_runs_per_hour": 3,
    }
    return base | over


async def install_playbook(engine: AsyncEngine, **over: Any) -> UUID:
    pb = Playbook.model_validate(playbook_dict(**over))
    lp = LoadedPlaybook(pb, "sha-" + json.dumps(over, sort_keys=True, default=str), None)  # type: ignore[arg-type]
    async with engine.begin() as conn:
        await sync_playbooks(conn, [lp])
        pid = await conn.scalar(text("SELECT id FROM playbooks WHERE key = :k"), {"k": pb.key})
    assert isinstance(pid, UUID)
    return pid


async def add_server(
    conn: AsyncConnection,
    hostname: str = "web-01",
    role: str | None = "web",
    status: str = "online",
) -> UUID:
    sid = await conn.scalar(
        text(
            "INSERT INTO servers (hostname, role, status, agent_token_hash) "
            "VALUES (:h, :r, :s, md5(random()::text)) RETURNING id"
        ),
        {"h": hostname, "r": role, "s": status},
    )
    assert isinstance(sid, UUID)
    return sid


async def add_alert(
    conn: AsyncConnection,
    server_id: UUID,
    rule_key: str = "service_down",
    label: str = "nginx",
    severity: str = "critical",
    *,
    now: datetime,
    state: str = "firing",
) -> tuple[UUID, UUID]:
    """(alert_id, incident_id); joins the server's open incident or opens one."""
    iid = await conn.scalar(
        text("SELECT id FROM incidents WHERE server_id = :s AND status = 'open'"), {"s": server_id}
    )
    if iid is None:
        iid = await conn.scalar(
            text(
                "INSERT INTO incidents (server_id, title, severity, status, detected_at) "
                "VALUES (:s, 'incident', :sev, 'open', :now) RETURNING id"
            ),
            {"s": server_id, "sev": severity, "now": now},
        )
    aid = await conn.scalar(
        text(
            "INSERT INTO alerts (server_id, rule_key, metric, label, severity, detector, state, "
            "message, observed_value, fingerprint, started_at, first_breach_at, incident_id) "
            "VALUES (:s, :rk, 'service.up', :l, :sev, 'static', :st, :msg, 0, md5(random()::text), "
            ":now, :fb, :i) RETURNING id"
        ),
        {"s": server_id, "rk": rule_key, "l": label, "sev": severity, "st": state,
         "msg": f"{rule_key} {label}", "now": now, "fb": now - timedelta(seconds=30), "i": iid},
    )  # fmt: skip
    assert isinstance(aid, UUID) and isinstance(iid, UUID)
    return aid, iid


async def resolve_alert(engine: AsyncEngine, alert_id: UUID) -> None:
    async with engine.begin() as conn:
        await conn.execute(
            text("UPDATE alerts SET state = 'resolved', resolved_at = now() WHERE id = :id"),
            {"id": alert_id},
        )


async def agent_finishes(
    engine: AsyncEngine,
    action_id: UUID,
    *,
    status: str = "succeeded",
    output: dict[str, Any] | None = None,
    error: str | None = None,
) -> UUID:
    """Simulate the agent: complete the action's latest still-queued command."""
    async with engine.begin() as conn:
        cid = await conn.scalar(
            text(
                "UPDATE commands SET status = :st, output = :o, error = :e, exit_code = 0, "
                "started_at = now(), finished_at = now(), result_received_at = now() "
                "WHERE id = (SELECT id FROM commands WHERE action_id = :a AND status = 'queued' "
                "ORDER BY created_at DESC, id DESC LIMIT 1) RETURNING id"
            ),
            {"st": status, "o": json.dumps(output) if output is not None else None, "e": error,
             "a": action_id},
        )  # fmt: skip
    assert isinstance(cid, UUID), "no queued command to finish"
    return cid


async def one_action(engine: AsyncEngine, **where: Any) -> Any:
    cond = " AND ".join(f"{k} = :{k}" for k in where) or "true"
    async with engine.connect() as conn:
        rows = (
            await conn.execute(
                text(f"SELECT * FROM actions WHERE {cond} ORDER BY requested_at, id"), where
            )
        ).all()
    assert len(rows) == 1, f"expected 1 action, got {len(rows)}"
    return rows[0]


async def actions_of(engine: AsyncEngine) -> list[Any]:
    async with engine.connect() as conn:
        return list(
            (await conn.execute(text("SELECT * FROM actions ORDER BY requested_at, id"))).all()
        )


async def commands_of(engine: AsyncEngine, action_id: UUID) -> list[Any]:
    async with engine.connect() as conn:
        return list(
            (
                await conn.execute(
                    text("SELECT * FROM commands WHERE action_id = :a ORDER BY created_at, id"),
                    {"a": action_id},
                )
            ).all()
        )


async def notifications(engine: AsyncEngine, kind: str | None = None) -> list[Any]:
    async with engine.connect() as conn:
        return list(
            (
                await conn.execute(
                    text(
                        "SELECT kind, payload, status FROM notifications "
                        "WHERE CAST(:k AS text) IS NULL OR kind = :k ORDER BY created_at, id"
                    ),
                    {"k": kind},
                )
            ).all()
        )


async def audit_actions(engine: AsyncEngine, entity_id: object | None = None) -> list[str]:
    async with engine.connect() as conn:
        rows = await conn.execute(
            text(
                "SELECT action FROM audit_logs WHERE (CAST(:e AS text) IS NULL "
                "OR entity_id = :e) ORDER BY id"
            ),
            {"e": str(entity_id) if entity_id is not None else None},
        )
        return [r.action for r in rows]


def utcnow() -> datetime:
    return datetime.now(UTC)
