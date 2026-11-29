"""CommandWorker result-delivery rules against a real local HTTP server (status is scripted)."""

import asyncio
import threading
from collections.abc import Iterator
from datetime import UTC, datetime
from http.server import BaseHTTPRequestHandler, HTTPServer
from pathlib import Path

import pytest

from aegis_agent.actions import Executor, Result
from aegis_agent.actions.common import Rejected
from aegis_agent.actions.disk_cleanup import _work
from aegis_agent.commands import MAX_PENDING_RESULTS, CommandWorker
from aegis_agent.config import Config


class Scripted(BaseHTTPRequestHandler):
    status = 200
    body = b'{"recorded": true, "status": "succeeded", "late": false}'
    hits = 0

    def do_POST(self) -> None:
        type(self).hits += 1
        self.rfile.read(int(self.headers.get("Content-Length", 0)))
        self.send_response(type(self).status)
        self.send_header("Content-Length", str(len(type(self).body)))
        self.end_headers()
        self.wfile.write(type(self).body)

    def log_message(self, *a: object) -> None:
        pass


@pytest.fixture
def server() -> Iterator[type[Scripted]]:
    Scripted.status, Scripted.hits = 200, 0
    Scripted.body = b'{"recorded": true, "status": "succeeded", "late": false}'
    httpd = HTTPServer(("127.0.0.1", 0), Scripted)
    Scripted.port = httpd.server_address[1]  # type: ignore[attr-defined]
    threading.Thread(target=httpd.serve_forever, daemon=True).start()
    yield Scripted
    httpd.shutdown()


def result() -> Result:
    now = datetime.now(UTC)
    return Result("succeeded", 0, "{}", None, now, now)


def worker(server: type[Scripted]) -> CommandWorker:
    cfg = Config(f"http://127.0.0.1:{server.port}", "h", "t")  # type: ignore[attr-defined]
    return CommandWorker(cfg)


@pytest.mark.parametrize(("status", "kept"), [(200, False), (404, False), (409, False),
                                              (422, False), (500, True), (503, True),
                                              (401, True), (403, True)])  # fmt: skip
async def test_result_retry_vs_drop_by_status(
    server: type[Scripted], status: int, kept: bool
) -> None:
    server.status = status
    w = worker(server)
    w.keep("cid", result())
    delivered = await w.flush_results()
    assert delivered is (not kept) and len(w.pending) == (1 if kept else 0)
    await w.aclose()


async def test_garbage_200_body_does_not_crash_delivery(server: type[Scripted]) -> None:
    server.body = b"<html>proxy page</html>"
    w = worker(server)
    w.keep("cid", result())
    assert await w.flush_results() is True
    await w.aclose()


async def test_run_loop_survives_a_garbage_poll_response(server: type[Scripted]) -> None:
    server.body = b"[1, 2]"  # valid JSON but not an object
    w = worker(server)
    w._sleep = lambda _d: asyncio.sleep(0.01)
    task = asyncio.create_task(w.run())
    await asyncio.sleep(0.3)
    assert not task.done() and server.hits >= 2  # still polling
    task.cancel()
    await w.aclose()


async def test_buffer_keeps_only_the_last_50_results(server: type[Scripted]) -> None:
    w = worker(server)
    for i in range(MAX_PENDING_RESULTS + 5):
        w.keep(f"c{i}", result())
    assert len(w.pending) == MAX_PENDING_RESULTS and w.pending[0].command_id == "c5"
    await w.aclose()


async def test_head_of_line_result_blocks_later_ones_until_delivered(
    server: type[Scripted],
) -> None:
    server.status = 503
    w = worker(server)
    w.keep("a", result())
    w.keep("b", result())
    assert await w.flush_results() is False and server.hits == 1  # stops at the first failure
    server.status = 200
    assert await w.flush_results() is True and len(w.pending) == 0
    await w.aclose()


async def test_timeout_from_backend_is_clamped(tmp_path: Path) -> None:
    from aegis_agent.actions import Command

    ex = Executor(Config("http://x", "h", "t"))
    for bad in (float("nan"), 0, -5):
        assert ex.effective_timeout(Command("i", "diagnostics.collect", {}, False, bad)) == 30.0
    assert ex.effective_timeout(Command("i", "diagnostics.collect", {}, False, 1e9)) == 3600.0


def test_cleanup_rechecks_the_opened_directory_against_the_allowlist(tmp_path: Path) -> None:
    allowed, other = tmp_path / "data", tmp_path / "other"
    allowed.mkdir()
    other.mkdir()
    (other / "x.log").write_text("x")
    # simulates a parent swapped after resolve_allowed(): the opened dir is outside the allowlist
    with pytest.raises(Rejected, match="outside the allowlist"):
        _work(str(other), 0, "*", 10, False, threading.Event(), (str(allowed),))
    assert (other / "x.log").exists()
