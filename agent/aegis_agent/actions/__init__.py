"""Typed actions and their executor (ADR 0005). The executor enforces the LOCAL policy:
whatever the backend asks, only allowed types with valid params run, each under a timeout."""

import asyncio
import json
import logging
from collections.abc import Awaitable, Callable
from dataclasses import dataclass
from datetime import UTC, datetime
from typing import Any

from aegis_agent.actions import diagnostics, disk_cleanup, kill_top, service_restart
from aegis_agent.actions.common import (
    EXIT_FAILED,
    EXIT_OK,
    EXIT_TIMEOUT,
    ActionContext,
    ActionFailed,
    Rejected,
)
from aegis_agent.config import Config

log = logging.getLogger("aegis_agent.actions")

MAX_OUTPUT_BYTES = 8192
MAX_TIMEOUT_SECONDS = 3600.0
Handler = Callable[[ActionContext, dict[str, Any], bool], Awaitable[dict[str, Any]]]

HANDLERS: dict[str, Handler] = {
    "diagnostics.collect": diagnostics.run,
    "service.restart": service_restart.run,
    "disk.cleanup": disk_cleanup.run,
    "process.kill_top": kill_top.run,
}


@dataclass(frozen=True)
class Command:
    id: str
    type: str
    params: dict[str, Any]
    dry_run: bool
    timeout_seconds: float


@dataclass(frozen=True)
class Result:
    status: str  # succeeded | failed | rejected_by_agent
    exit_code: int
    output: str | None
    error: str | None
    started_at: datetime
    finished_at: datetime

    def to_json(self) -> dict[str, Any]:
        return {
            "status": self.status,
            "exit_code": self.exit_code,
            "output": self.output,
            "error": self.error,
            "started_at": self.started_at.isoformat(),
            "finished_at": self.finished_at.isoformat(),
        }


def _encode(data: Any) -> str | None:
    """Compact JSON, cut to 8 KiB (backend enforces the same limit)."""
    if data is None:
        return None
    text = json.dumps(data, separators=(",", ":"), default=str)
    raw = text.encode()
    if len(raw) <= MAX_OUTPUT_BYTES:
        return text
    return raw[: MAX_OUTPUT_BYTES - 15].decode(errors="ignore") + "...[truncated]"


class Executor:
    def __init__(self, cfg: Config) -> None:
        self.cfg = cfg
        self.ctx = ActionContext(cfg)

    def effective_timeout(self, cmd: Command) -> float:
        t = cmd.timeout_seconds
        if not (t == t) or t <= 0:  # NaN / non-positive from a misbehaving backend
            t = 30.0
        t = min(t, MAX_TIMEOUT_SECONDS)
        cap = self.cfg.actions.timeout_seconds.get(cmd.type)
        return min(t, cap) if cap else t

    async def execute(self, cmd: Command) -> Result:
        started = datetime.now(UTC)

        def done(status: str, code: int, data: Any = None, error: str | None = None) -> Result:
            return Result(status, code, _encode(data), error, started, datetime.now(UTC))

        # Layer 2 of the allowlist: the agent's own policy, independent of the backend.
        handler = HANDLERS.get(cmd.type)
        if handler is None or cmd.type not in self.cfg.actions.allowed:
            log.warning(
                "rejected command %s: type %r not allowed by local policy", cmd.id, cmd.type
            )
            return done(
                "rejected_by_agent",
                3,
                error=f"command type {cmd.type!r} is not allowed by this agent's policy",
            )
        timeout = self.effective_timeout(cmd)
        log.info(
            "executing command %s: %s dry_run=%s timeout=%ss",
            cmd.id,
            cmd.type,
            cmd.dry_run,
            timeout,
        )
        try:
            async with asyncio.timeout(timeout):
                data = await handler(self.ctx, cmd.params, cmd.dry_run)
        except Rejected as e:
            log.warning("rejected command %s: %s", cmd.id, e)
            return done("rejected_by_agent", e.exit_code, error=str(e))
        except ActionFailed as e:
            log.warning("command %s failed: %s", cmd.id, e)
            return done("failed", e.exit_code, data=e.data, error=str(e))
        except TimeoutError:
            log.error("command %s timed out after %ss", cmd.id, timeout)
            return done(
                "failed", EXIT_TIMEOUT, error=f"timeout after {timeout:g}s; action cancelled"
            )
        except Exception as e:
            log.exception("command %s crashed", cmd.id)
            return done("failed", EXIT_FAILED, error=f"{type(e).__name__}: {e}")
        return done("succeeded", EXIT_OK, data=data)
