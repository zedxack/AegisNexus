"""Command worker (ADR 0005): polls the backend, executes ONE command at a time, posts results.

Runs as its own asyncio task with its own HTTP client, so a slow command or an unreachable
backend never delays metric collection. Pull only: nothing listens on this machine."""

import asyncio
import logging
from collections import deque
from collections.abc import Awaitable, Callable
from dataclasses import dataclass
from typing import Any

import httpx

from aegis_agent.actions import Command, Executor, Result
from aegis_agent.config import Config
from aegis_agent.sender import backoff_delay

log = logging.getLogger("aegis_agent.commands")

MAX_PENDING_RESULTS = 50
MAX_REMEMBERED_IDS = 200
# Statuses after which the backend will never accept this result: drop it, do not retry.
PERMANENT_REJECTIONS = (404, 409, 422)


@dataclass
class PendingResult:
    command_id: str
    result: Result


class CommandWorker:
    def __init__(
        self,
        cfg: Config,
        executor: Executor | None = None,
        client: httpx.AsyncClient | None = None,
        sleep: Callable[[float], Awaitable[None]] = asyncio.sleep,
    ) -> None:
        self.cfg = cfg
        self.executor = executor or Executor(cfg)
        self.client = client or httpx.AsyncClient(
            timeout=10.0, verify=cfg.tls_ca_path if cfg.tls_ca_path else True
        )
        self._sleep = sleep
        self.pending: deque[PendingResult] = deque(maxlen=MAX_PENDING_RESULTS)
        self._seen: deque[str] = deque(maxlen=MAX_REMEMBERED_IDS)
        self.failures = 0

    def _headers(self) -> dict[str, str]:
        return {"Authorization": f"Bearer {self.cfg.token}"}

    def _url(self, path: str) -> str:
        return f"{self.cfg.backend_url}/api/v1/agent/commands{path}"

    def keep(self, command_id: str, result: Result) -> None:
        if len(self.pending) == MAX_PENDING_RESULTS:
            log.error("result buffer full: dropping the oldest unsent result")
        self.pending.append(PendingResult(command_id, result))

    async def post_result(self, item: PendingResult) -> bool:
        """True = delivered or permanently refused (remove it); False = retry later."""
        try:
            resp = await self.client.post(
                self._url(f"/{item.command_id}/result"),
                json=item.result.to_json(),
                headers=self._headers(),
            )
        except httpx.HTTPError as e:
            log.warning(
                "cannot deliver result of %s (%s); will retry", item.command_id, type(e).__name__
            )
            return False
        if resp.status_code == 200:
            try:
                body = resp.json()
            except ValueError:
                body = {}
            log.info(
                "result of %s delivered: recorded=%s status=%s late=%s",
                item.command_id, body.get("recorded"), body.get("status"), body.get("late"),
            )  # fmt: skip
            return True
        if resp.status_code in PERMANENT_REJECTIONS:
            log.error("backend refused result of %s (HTTP %d): %s", item.command_id,
                      resp.status_code, resp.text[:200])  # fmt: skip
            return True
        log.warning("backend answered HTTP %d for result of %s; will retry",
                    resp.status_code, item.command_id)  # fmt: skip
        return False

    async def flush_results(self) -> bool:
        """Deliver buffered results oldest-first. False if one is still undelivered."""
        while self.pending:
            if not await self.post_result(self.pending[0]):
                return False
            self.pending.popleft()
        return True

    async def poll(self) -> Command | None:
        """One poll. Raises httpx.HTTPError on connection problems / non-200."""
        resp = await self.client.post(self._url("/poll"), headers=self._headers())
        resp.raise_for_status()
        raw: dict[str, Any] | None = resp.json().get("command")
        if raw is None:
            return None
        return Command(
            id=str(raw["id"]),
            type=str(raw["type"]),
            params=dict(raw.get("params") or {}),
            dry_run=bool(raw.get("dry_run", False)),
            timeout_seconds=float(raw["timeout_seconds"]),
        )

    async def run_once(self) -> bool:
        """One loop iteration: flush results, poll, execute. True if a command was handled."""
        if not await self.flush_results():
            self.failures += 1
            return False
        try:
            cmd = await self.poll()
        except (httpx.HTTPError, KeyError, ValueError, TypeError, AttributeError) as e:
            self.failures += 1
            log.warning("command poll failed (%s: %s)", type(e).__name__, e)
            return False
        self.failures = 0
        if cmd is None:
            return False
        if cmd.id in self._seen:
            # At-most-once, defense in depth: never execute the same id twice.
            log.error("backend re-dispatched command %s; refusing to execute it again", cmd.id)
            return False
        self._seen.append(cmd.id)
        result = await self.executor.execute(cmd)
        log.info("command %s finished: %s exit=%s", cmd.id, result.status, result.exit_code)
        self.keep(cmd.id, result)
        await self.flush_results()
        return True

    async def run(self) -> None:
        while True:
            try:
                handled = await self.run_once()
            except asyncio.CancelledError:
                raise
            except Exception:  # never let the command channel die silently
                log.exception("command worker iteration crashed; continuing")
                self.failures += 1
                handled = False
            if self.failures:
                await self._sleep(backoff_delay(self.failures, base=self.cfg.command_poll_seconds))
            elif not handled:  # busy agents poll again immediately
                await self._sleep(self.cfg.command_poll_seconds)

    async def aclose(self) -> None:
        await self.client.aclose()
