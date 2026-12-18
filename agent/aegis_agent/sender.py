import asyncio
import logging
import random
import sqlite3
from collections.abc import Awaitable, Callable
from datetime import UTC, datetime
from typing import Protocol, cast

import httpx

from aegis_agent import __version__
from aegis_agent.buffer import SampleBuffer
from aegis_agent.config import Config

log = logging.getLogger("aegis_agent.sender")


class _Uniform(Protocol):
    def uniform(self, a: float, b: float, /) -> float: ...


def backoff_delay(
    failures: int, base: float = 1.0, cap: float = 60.0, rng: _Uniform = random
) -> float:
    """Exponential backoff with equal jitter: in [d/2, d], d = min(cap, base * 2^(n-1))."""
    try:
        d = min(cap, base * 2.0 ** max(failures - 1, 0))
    except OverflowError:
        d = cap
    return d / 2 + rng.uniform(0, d / 2)


class Sender:
    def __init__(
        self,
        cfg: Config,
        buffer: SampleBuffer,
        client: httpx.AsyncClient | None = None,
        sleep: Callable[[float], Awaitable[None]] = asyncio.sleep,
    ) -> None:
        self.cfg = cfg
        self.buffer = buffer
        self._sleep = sleep
        self.wake = asyncio.Event()
        self.wake.set()  # flush a recovered queue before the first collection
        self.client = client or httpx.AsyncClient(
            timeout=10.0, verify=cfg.tls_ca_path if cfg.tls_ca_path else True
        )
        self.failures = 0

    async def flush_once(self) -> bool:
        """Send the oldest chunk. True = progress made or nothing to send; False = retry later."""
        ids, samples = self.buffer.peek_chunk()
        if not ids:
            return True
        body = {
            "hostname": self.cfg.hostname,
            "agent_version": __version__,
            "sent_at": datetime.now(UTC).isoformat(),  # fresh on every attempt (skew accuracy)
            "samples": [s.to_json() for s in samples],
        }
        try:
            resp = await self.client.post(
                f"{self.cfg.backend_url}/api/v1/ingest/metrics",
                json=body,
                headers={"Authorization": f"Bearer {self.cfg.token}"},
            )
        except (httpx.HTTPError, ValueError) as e:
            log.warning(
                "backend send failed (%s); %d samples buffered",
                type(e).__name__,
                len(self.buffer),
            )
            return False

        if resp.status_code == 200:
            try:
                data = resp.json()
            except ValueError:
                data = None
            if not isinstance(data, dict):
                log.warning(
                    "backend sent an invalid acknowledgment; keeping %d samples", len(samples)
                )
                return False
            accepted, duplicates, rejected = (
                data.get("accepted"),
                data.get("duplicates"),
                data.get("rejected"),
            )
            counts = (accepted, duplicates, rejected)
            if any(type(count) is not int or count < 0 for count in counts) or sum(
                cast(tuple[int, int, int], counts)
            ) != len(samples):
                log.warning(
                    "backend acknowledgment counts do not match; keeping %d samples", len(samples)
                )
                return False
            if data.get("skew_warning"):
                log.warning("clock skew vs backend")
            if rejected:
                # The response does not identify rejected rows. Keep the whole chunk and
                # rely on backend dedup for already accepted rows until retry or local expiry.
                log.warning(
                    "backend rejected %d of %d samples; keeping the chunk", rejected, len(samples)
                )
                return False
            self.buffer.acknowledge(ids)
            log.debug("sent %d samples (accepted=%d dup=%d)", len(samples), accepted, duplicates)
            return True
        log.warning(
            "backend answered HTTP %d; will retry (%d samples buffered)",
            resp.status_code,
            len(self.buffer),
        )
        return False

    async def run(self) -> None:
        while True:
            await self.wake.wait()
            self.wake.clear()
            while True:
                try:
                    if not len(self.buffer):
                        break
                    sent = await self.flush_once()
                except sqlite3.Error as error:
                    log.error("could not read or acknowledge the disk buffer: %s", error)
                    sent = False
                if sent:
                    self.failures = 0
                else:
                    self.failures += 1
                    await self._sleep(backoff_delay(self.failures))

    async def aclose(self) -> None:
        await self.client.aclose()
