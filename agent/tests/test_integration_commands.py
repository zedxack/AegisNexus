"""Integration: the real CommandWorker / agent loop against the real compose backend + DB.

`make up` must be running. Commands are queued through the backend's operator CLI, exactly
as an operator would."""

import asyncio
import json
import os
import secrets
import stat
import time
from collections.abc import Iterator
from pathlib import Path
from typing import Any

import httpx
import pytest
from test_integration_backend import (  # noqa: F401  (fixtures + helpers shared with that file)
    BACKEND_PORT,
    Forwarder,
    compose,
    forwarder,
    psql,
    wait_until,
)

from aegis_agent.actions import Executor
from aegis_agent.commands import CommandWorker
from aegis_agent.config import Config
from aegis_agent.main import run as agent_run
from aegis_agent.policy import ActionsPolicy, ServiceRestartSpec

URL = f"http://127.0.0.1:{BACKEND_PORT}"


@pytest.fixture
def node() -> Iterator[tuple[str, str]]:
    hostname = f"it-cmd-{secrets.token_hex(3)}"
    token = compose(
        "run", "--rm", "-T", "cli", "servers", "add",
        "--hostname", hostname, "--role", "test", "--quiet",
    )  # fmt: skip
    yield hostname, token
    sid = f"(SELECT id FROM servers WHERE hostname='{hostname}')"
    psql(
        f"DELETE FROM commands WHERE server_id IN {sid};"
        f"DELETE FROM metric_samples WHERE server_id IN {sid};"
        f"DELETE FROM servers WHERE hostname='{hostname}'"
    )


def send(hostname: str, type_: str, params: dict[str, Any] | None = None, *extra: str) -> str:
    out = compose(
        "run", "--rm", "-T", "cli", "commands", "send",
        "--hostname", hostname, "--type", type_, "--params", json.dumps(params or {}), *extra,
    )  # fmt: skip
    return out.split("command queued:")[1].split()[0]


def cmd_row(cid: str) -> dict[str, Any]:
    sql = (
        "SELECT row_to_json(c) FROM (SELECT status, exit_code, output, error, late_result, "
        f"dispatched_at, finished_at FROM commands WHERE id='{cid}') c"
    )
    return json.loads(psql(sql))  # type: ignore[no-any-return]


async def wait_status(cid: str, *statuses: str, limit: float = 20.0) -> dict[str, Any]:
    await wait_until(lambda: cmd_row(cid)["status"] in statuses, limit=limit)
    return cmd_row(cid)


def stub_systemctl(tmp_path: Path, body: str = "true") -> Path:
    p = tmp_path / "systemctl"
    p.write_text(f"#!/bin/sh\n{body}\n")
    p.chmod(p.stat().st_mode | stat.S_IXUSR)
    return p


def make_cfg(
    url: str, hostname: str, token: str, tmp_path: Path, stub_body: str = "true", **kw: Any
) -> Config:
    data = tmp_path / "data"
    data.mkdir(exist_ok=True)
    spec = ServiceRestartSpec(name="demo", method="systemd", unit="demo.service")
    policy = ActionsPolicy(
        allowed=frozenset(["diagnostics.collect", "disk.cleanup", "service.restart"]),
        restart_services={"demo": spec},
        systemctl_path=str(stub_systemctl(tmp_path, stub_body)),
        cleanup_paths=(str(data),),
    )
    return Config(
        url,
        hostname,
        token,
        actions=policy,
        command_poll_seconds=1.0,
        buffer_path=tmp_path / "commands-buffer.db",
        **kw,
    )


def old_file(d: Path, name: str, size: int) -> Path:
    f = d / name
    f.write_bytes(b"z" * size)
    t = time.time() - 7200
    os.utime(f, (t, t))
    return f


async def test_commands_end_to_end_with_real_backend(node: tuple[str, str], tmp_path: Path) -> None:
    hostname, token = node
    cfg = make_cfg(URL, hostname, token, tmp_path)
    data = tmp_path / "data"
    keep = old_file(data, "a.log", 1500)
    old_file(data, "b.log", 500)
    worker = CommandWorker(cfg)
    task = asyncio.create_task(worker.run())
    try:
        diag = send(hostname, "diagnostics.collect")
        row = await wait_status(diag, "succeeded", "failed")
        assert row["status"] == "succeeded" and row["exit_code"] == 0
        assert {"top_cpu", "top_mem", "disks", "load_avg", "uptime_seconds"} <= set(
            json.loads(row["output"])
        )

        params = {"path": str(data), "older_than_minutes": 60, "glob": "*.log"}
        dry = await wait_status(
            send(hostname, "disk.cleanup", params, "--dry-run"), "succeeded", "failed"
        )
        d = json.loads(dry["output"])
        assert dry["status"] == "succeeded" and d["matched_bytes"] == 2000 and d["freed_bytes"] == 0
        assert keep.exists()  # dry-run deleted nothing

        real = await wait_status(send(hostname, "disk.cleanup", params), "succeeded", "failed")
        assert json.loads(real["output"])["freed_bytes"] == 2000 and not keep.exists()

        # layer 2: a type this agent does not allow, and a traversal path
        no = await wait_status(
            send(hostname, "process.kill_top", {"by": "cpu"}), "rejected_by_agent", "failed"
        )
        assert no["status"] == "rejected_by_agent" and no["exit_code"] == 3
        trav = {"path": f"{data}/../etc", "older_than_minutes": 0}
        bad = await wait_status(send(hostname, "disk.cleanup", trav), "rejected_by_agent", "failed")
        assert bad["status"] == "rejected_by_agent" and "outside" in bad["error"]

        trail = psql(
            "SELECT string_agg(action, ',' ORDER BY id) FROM audit_logs "
            f"WHERE entity_type='command' AND entity_id='{diag}'"
        )
        assert trail == "command.created,command.dispatched,command.result"
    finally:
        task.cancel()
        await worker.aclose()


async def test_result_is_kept_and_delivered_after_the_backend_returns(
    node: tuple[str, str],
    tmp_path: Path,
    forwarder: Forwarder,  # noqa: F811
) -> None:
    hostname, token = node
    await forwarder.start()
    cfg = make_cfg(f"http://127.0.0.1:{forwarder.port}", hostname, token, tmp_path, "sleep 2")
    worker = CommandWorker(cfg, sleep=lambda _d: asyncio.sleep(0.2))
    task = asyncio.create_task(worker.run())
    try:
        cid = send(hostname, "service.restart", {"service": "demo"})
        await wait_status(cid, "dispatched")
        await forwarder.stop()  # backend "goes away" while the (real, 2 s) command runs
        await wait_until(lambda: len(worker.pending) == 1 and worker.failures >= 1, limit=15)
        assert cmd_row(cid)["status"] == "dispatched"  # nothing arrived yet
        await forwarder.start()
        row = await wait_status(cid, "succeeded", "failed", "timed_out")
        assert row["status"] == "succeeded" and row["late_result"] is False
        assert len(worker.pending) == 0
    finally:
        task.cancel()
        await worker.aclose()


async def test_metrics_keep_flowing_while_a_long_command_runs(
    node: tuple[str, str], tmp_path: Path
) -> None:
    hostname, token = node
    cfg = make_cfg(URL, hostname, token, tmp_path, "sleep 5", interval_seconds=0.5)
    task = asyncio.create_task(agent_run(cfg))
    try:

        def has_samples() -> bool:
            n = psql(
                "SELECT count(*) FROM metric_samples m JOIN servers s ON s.id=m.server_id "
                f"WHERE s.hostname='{hostname}'"
            )
            return int(n or 0) > 0

        await wait_until(has_samples, limit=20)
        cid = send(hostname, "service.restart", {"service": "demo"})
        row = await wait_status(cid, "succeeded", "failed", limit=30)
        assert row["status"] == "succeeded"
        ts = psql(
            "SELECT string_agg(extract(epoch from ts)::text, ',' ORDER BY ts) FROM "
            "(SELECT DISTINCT m.ts FROM metric_samples m JOIN servers s ON s.id=m.server_id "
            f"WHERE s.hostname='{hostname}' AND m.metric='cpu.percent' AND m.ts >= "
            f"(SELECT dispatched_at FROM commands WHERE id='{cid}') AND m.ts <= "
            f"(SELECT finished_at FROM commands WHERE id='{cid}')) q"
        )
        stamps = [float(x) for x in ts.split(",")]
        gaps = [b - a for a, b in zip(stamps, stamps[1:], strict=False)]
        # the command ran >= 5 s; with a 0.5 s interval ~10 samples fit. No stall allowed.
        assert len(stamps) >= 7, stamps
        assert max(gaps) < 1.5, gaps
    finally:
        task.cancel()
        await asyncio.gather(task, return_exceptions=True)


async def test_expired_and_timed_out_commands_are_never_executed_by_a_returning_agent(
    node: tuple[str, str], tmp_path: Path
) -> None:
    hostname, token = node
    cfg = make_cfg(URL, hostname, token, tmp_path)
    data = tmp_path / "data"
    victim = old_file(data, "must-survive.log", 100)
    params = {"path": str(data), "older_than_minutes": 0}

    # (a) queued while the agent is down, expires before it returns
    expired = send(hostname, "disk.cleanup", params, "--expires-in", "1")
    # (b) leased by an agent that then "crashed" (no result), lease runs out
    leased = send(hostname, "disk.cleanup", params)
    async with httpx.AsyncClient() as c:
        await asyncio.sleep(1.5)  # (a) is past its expiry now
        r = await c.post(
            f"{URL}/api/v1/agent/commands/poll", headers={"Authorization": f"Bearer {token}"}
        )
        assert r.json()["command"]["id"] == leased  # (a) was skipped, (b) leased
    psql(f"UPDATE commands SET lease_until = now() - interval '1 second' WHERE id='{leased}'")
    await wait_status(leased, "timed_out", limit=15)  # backend maintenance loop (5 s)
    assert cmd_row(expired)["status"] == "expired"

    worker = CommandWorker(cfg)  # the agent "returns"
    task = asyncio.create_task(worker.run())
    try:
        await asyncio.sleep(3.5)  # several polls
        assert victim.exists()  # nothing was executed
        assert cmd_row(expired)["status"] == "expired" and cmd_row(leased)["status"] == "timed_out"
    finally:
        task.cancel()
        await worker.aclose()


async def test_worker_refuses_to_execute_the_same_command_id_twice(tmp_path: Path) -> None:
    cfg = make_cfg("http://unused", "h", "t", tmp_path)
    ran: list[str] = []

    class CountingExecutor(Executor):
        async def execute(self, cmd):  # type: ignore[no-untyped-def]
            ran.append(cmd.id)
            return await super().execute(cmd)

    class Replaying(CommandWorker):
        async def poll(self):  # type: ignore[no-untyped-def]
            from aegis_agent.actions import Command

            return Command("same-id", "diagnostics.collect", {}, True, 10)

        async def post_result(self, item) -> bool:  # type: ignore[no-untyped-def]
            return True

    w = Replaying(cfg, executor=CountingExecutor(cfg))
    assert await w.run_once() is True
    assert await w.run_once() is False
    assert ran == ["same-id"]
    await w.aclose()
