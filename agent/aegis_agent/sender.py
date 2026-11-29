import asyncio
import logging
import random
import time
from collections import deque
from collections.abc import Awaitable, Callable
from dataclasses import dataclass
from datetime import UTC, datetime
from typing import Protocol

import httpx

from aegis_agent import __version__
from aegis_agent.collector import Sample
from aegis_agent.config import Config

log = logging.getLogger("aegis_agent.sender")

MAX_SAMPLES_PER_REQUEST = 1000  # backend limit


@dataclass
class Batch:
    created: float  # monotonic
    samples: list[Sample]


class SampleBuffer:
    """In-memory FIFO of unsent batches; batches older than ``max_age`` are discarded."""

    def __init__(
        self, max_age_seconds: float = 3600.0, clock: Callable[[], float] = time.monotonic
    ):
        self.max_age = max_age_seconds
        self._clock = clock
        self._batches: deque[Batch] = deque()
        self.expired = 0

    def __len__(self) -> int:
        return len(self._batches)

    def add(self, samples: list[Sample]) -> None:
        if samples:
            self._batches.append(Batch(self._clock(), samples))
        self._expire()

    def _expire(self) -> None:
        cutoff = self._clock() - self.max_age
        while self._batches and self._batches[0].created < cutoff:
            dropped = self._batches.popleft()
            self.expired += len(dropped.samples)
            log.error(
                "buffer full (>%ss): dropped %d old samples", self.max_age, len(dropped.samples)
            )

    def peek_chunk(self) -> tuple[int, list[Sample]]:
        """Oldest batches that fit one request: (number of batches, their samples)."""
        self._expire()
        n = 0
        samples: list[Sample] = []
        for batch in self._batches:
            if n and len(samples) + len(batch.samples) > MAX_SAMPLES_PER_REQUEST:
                break
            samples.extend(batch.samples)
            n += 1
        return n, samples

    def drop(self, n: int) -> None:
        for _ in range(n):
            self._batches.popleft()


class _Uniform(Protocol):
    def uniform(self, a: float, b: float, /) -> float: ...


def backoff_delay(
    failures: int, base: float = 1.0, cap: float = 60.0, rng: _Uniform = random
) -> float:
    """Exponential backoff with equal jitter: in [d/2, d], d = min(cap, base * 2^(n-1))."""
    d = min(cap, base * 2.0 ** max(failures - 1, 0))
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
        self.client = client or httpx.AsyncClient(
            timeout=10.0, verify=cfg.tls_ca_path if cfg.tls_ca_path else True
        )
        self.failures = 0

    async def flush_once(self) -> bool:
        """Send the oldest chunk. True = progress made or nothing to send; False = retry later."""
        n, samples = self.buffer.peek_chunk()
        if not n:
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
        except httpx.HTTPError as e:
            log.warning(
                "backend unreachable (%s); %d batch(es) buffered",
                type(e).__name__,
                len(self.buffer),
            )
            return False

        if resp.status_code == 200:
            data = resp.json()
            if data.get("skew_warning"):
                log.warning("clock skew vs backend: %.1fs", data["skew_seconds"])
            if data.get("rejected"):
                log.warning(
                    "backend skipped %d of %d samples: %s",
                    data["rejected"],
                    len(samples),
                    data.get("rejected_reasons"),
                )
            log.debug(
                "sent %d samples (accepted=%s dup=%s)",
                len(samples),
                data["accepted"],
                data["duplicates"],
            )
            self.buffer.drop(n)
            return True
        if resp.status_code in (400, 413, 422):
            # The backend will never accept this payload; retrying would block the queue forever.
            log.error(
                "backend rejected batch (HTTP %d), dropping %d samples: %s",
                resp.status_code,
                len(samples),
                resp.text[:300],
            )
            self.buffer.drop(n)
            return True
        # 401/403 (token problem), 429, 5xx: keep the data and retry with backoff.
        log.warning(
            "backend answered HTTP %d; will retry (%d batch(es) buffered)",
            resp.status_code,
            len(self.buffer),
        )
        return False

    async def run(self) -> None:
        while True:
            await self.wake.wait()
            self.wake.clear()
            while len(self.buffer):
                if await self.flush_once():
                    self.failures = 0
                else:
                    self.failures += 1
                    await self._sleep(backoff_delay(self.failures))

    async def aclose(self) -> None:
        await self.client.aclose()
