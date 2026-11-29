"""Integration: real Sender + real compose backend/DB (`make up` must be running).

Enrolls a throw-away server through the backend CLI, and removes it (and its samples) after.
The backend becomes "unreachable" by pointing the agent at a TCP forwarder that is started later.
"""

import asyncio
import secrets
import subprocess
from collections.abc import AsyncIterator, Iterator
from datetime import UTC, datetime, timedelta
from pathlib import Path

import pytest

from aegis_agent.collector import Sample
from aegis_agent.config import Config
from aegis_agent.sender import SampleBuffer, Sender

ROOT = Path(__file__).resolve().parents[2]
COMPOSE = ["docker", "compose", "--env-file", ".env", "-f", "deploy/docker-compose.yml"]


def env_file() -> dict[str, str]:
    out = {}
    for line in (ROOT / ".env").read_text().splitlines():
        if "=" in line and not line.startswith("#"):
            k, _, v = line.partition("=")
            out[k.strip()] = v.strip()
    return out


ENV = env_file()
BACKEND_PORT = int(ENV.get("BACKEND_PORT", "8000"))


def compose(*args: str, check: bool = True) -> str:
    res = subprocess.run([*COMPOSE, *args], cwd=ROOT, capture_output=True, text=True, check=check)
    return res.stdout.strip()


def psql(sql: str) -> str:
    return compose(
        "exec", "-T", "db", "psql", "-U", ENV["POSTGRES_USER"], "-d", ENV["POSTGRES_DB"],
        "-tA", "-c", sql,
    )  # fmt: skip


@pytest.fixture
def enrolled() -> Iterator[tuple[str, str]]:
    hostname = f"it-agent-{secrets.token_hex(3)}"
    token = compose("exec", "-T", "backend", "python", "-m", "app.cli", "servers", "add",
                    "--hostname", hostname, "--role", "test", "--quiet")  # fmt: skip
    assert len(token) >= 43
    yield hostname, token
    psql(
        "DELETE FROM metric_samples WHERE server_id IN "
        f"(SELECT id FROM servers WHERE hostname='{hostname}');"
        f"DELETE FROM servers WHERE hostname='{hostname}'"
    )


class Forwarder:
    """Minimal TCP forwarder 127.0.0.1:<port> -> compose backend."""

    def __init__(self) -> None:
        self.server: asyncio.Server | None = None
        self.port = 0
        self.writers: set[asyncio.StreamWriter] = set()  # open pipes, closed on stop()

    async def reserve_port(self) -> None:
        probe = await asyncio.start_server(lambda r, w: None, "127.0.0.1", 0)
        self.port = probe.sockets[0].getsockname()[1]
        probe.close()
        await probe.wait_closed()

    async def start(self) -> None:
        async def pipe(r: asyncio.StreamReader, w: asyncio.StreamWriter) -> None:
            try:
                while data := await r.read(65536):
                    w.write(data)
                    await w.drain()
            finally:
                w.close()

        async def handle(r: asyncio.StreamReader, w: asyncio.StreamWriter) -> None:
            br, bw = await asyncio.open_connection("127.0.0.1", BACKEND_PORT)
            self.writers |= {w, bw}
            await asyncio.gather(pipe(r, bw), pipe(br, w), return_exceptions=True)

        self.server = await asyncio.start_server(handle, "127.0.0.1", self.port)

    async def stop(self) -> None:
        if self.server:
            self.server.close()
            for w in self.writers:  # a dead backend drops its keep-alive connections too
                w.close()
            self.writers.clear()
            await self.server.wait_closed()
            self.server = None


@pytest.fixture
async def forwarder() -> AsyncIterator[Forwarder]:
    f = Forwarder()
    await f.reserve_port()
    yield f
    await f.stop()


def batches(n_batches: int, per_batch: int) -> list[list[Sample]]:
    base = datetime.now(UTC) - timedelta(seconds=15 * n_batches)
    out = []
    for i in range(n_batches):
        ts = base + timedelta(seconds=15 * i)
        out.append(
            [Sample(ts, "cpu.percent", "", float(i)), Sample(ts, "mem.percent", "", 40.0)][
                :per_batch
            ]
        )
    return out


async def wait_until(pred, limit: float = 15.0) -> None:
    deadline = asyncio.get_running_loop().time() + limit
    while asyncio.get_running_loop().time() < deadline:
        if pred():
            return
        await asyncio.sleep(0.05)
    raise AssertionError("condition not met in time")


async def test_buffers_while_backend_unreachable_then_resends_without_duplicates(
    enrolled: tuple[str, str], forwarder: Forwarder
) -> None:
    hostname, token = enrolled
    cfg = Config(f"http://127.0.0.1:{forwarder.port}", hostname, token)
    buf = SampleBuffer()
    fast = lambda _delay: asyncio.sleep(0.05)  # noqa: E731  (keep the test quick)
    sender = Sender(cfg, buf, sleep=fast)
    task = asyncio.create_task(sender.run())
    try:
        data = batches(n_batches=4, per_batch=2)
        for b in data:
            buf.add(b)
        sender.wake.set()

        # Nothing is listening: batches must stay buffered while failures accumulate.
        await wait_until(lambda: sender.failures >= 3)
        assert len(buf) == 4

        await forwarder.start()  # backend "comes back"
        await wait_until(lambda: len(buf) == 0)
        assert int(psql(f"SELECT count(*) FROM metric_samples m JOIN servers s ON s.id=m.server_id "
                        f"WHERE s.hostname='{hostname}'")) == 8  # fmt: skip
        assert psql(f"SELECT status FROM servers WHERE hostname='{hostname}'") == "online"

        # An agent retry of already-stored data is harmless (backend dedup).
        for b in data:
            buf.add(b)
        sender.wake.set()
        await wait_until(lambda: len(buf) == 0)
        assert int(psql(f"SELECT count(*) FROM metric_samples m JOIN servers s ON s.id=m.server_id "
                        f"WHERE s.hostname='{hostname}'")) == 8  # fmt: skip
    finally:
        task.cancel()
        await sender.aclose()


async def test_wrong_token_keeps_data_and_rejected_payload_is_dropped(
    enrolled: tuple[str, str], forwarder: Forwarder
) -> None:
    hostname, token = enrolled
    await forwarder.start()
    url = f"http://127.0.0.1:{forwarder.port}"

    bad = Sender(Config(url, hostname, "wrong-token"), SampleBuffer())
    bad.buffer.add(batches(1, 2)[0])
    assert await bad.flush_once() is False  # 401: keep the data, retry later
    assert len(bad.buffer) == 1
    await bad.aclose()

    good = Sender(Config(url, hostname, token), SampleBuffer())
    ts = datetime.now(UTC)
    good.buffer.add([Sample(ts, "gpu.temp", "", 1.0)])  # metric not in the backend catalog -> 422
    assert await good.flush_once() is True  # dropped, otherwise the queue would block forever
    assert len(good.buffer) == 0
    await good.aclose()
