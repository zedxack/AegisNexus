"""service.restart {service} - only services declared in agent.yml; post-checked."""

import asyncio
import contextlib
import logging
import os
import signal
import subprocess
import threading
from typing import Any

import psutil

from aegis_agent.actions.common import (
    EXIT_BAD_PARAMS,
    ActionContext,
    ActionFailed,
    Rejected,
    child_env,
    run_argv,
    verify_checks,
)
from aegis_agent.policy import ServiceRestartSpec

log = logging.getLogger("aegis_agent.actions")

START_SETTLE_SECONDS = 0.5  # a service that dies this fast failed to start


def _matching(process_name: str) -> list[psutil.Process]:
    me = os.getpid()
    found = []
    for p in psutil.process_iter(["name", "status"]):
        if p.pid in (1, me) or p.info["status"] == psutil.STATUS_ZOMBIE:
            continue
        if p.info["name"] == process_name:
            found.append(p)
    return found


def _top_level(procs: list[psutil.Process]) -> list[psutil.Process]:
    """Processes whose parent is not itself in the set (e.g. the nginx master, not workers)."""
    pids = {p.pid for p in procs}
    out = []
    for p in procs:
        try:
            if p.ppid() not in pids:
                out.append(p)
        except psutil.Error:
            continue
    return out


def _alive(p: psutil.Process) -> bool:
    try:
        return p.is_running() and p.status() != psutil.STATUS_ZOMBIE
    except psutil.Error:
        return False


async def _wait_all_gone(procs: list[psutil.Process], seconds: float) -> None:
    loop = asyncio.get_running_loop()
    deadline = loop.time() + seconds
    for p in procs:
        while _alive(p):
            if loop.time() >= deadline:
                return
            await asyncio.sleep(0.2)


async def _stop(spec: ServiceRestartSpec) -> dict[str, Any]:
    assert spec.process is not None
    procs = await asyncio.to_thread(_matching, spec.process)
    if not procs:
        return {"was_running": False, "stopped_pids": []}
    sig = getattr(signal, f"SIG{spec.stop_signal}")
    for p in _top_level(procs):
        with contextlib.suppress(psutil.Error):
            p.send_signal(sig)
    await _wait_all_gone(procs, spec.stop_grace_seconds)
    killed = []
    for p in procs:
        if _alive(p):
            with contextlib.suppress(psutil.Error):
                p.kill()
            killed.append(p.pid)
    if killed:
        await asyncio.sleep(0.3)
    return {
        "was_running": True,
        "stopped_pids": [p.pid for p in procs],
        "sigkill_needed_for": killed,
    }


def _spawn(argv: tuple[str, ...]) -> subprocess.Popen[bytes]:
    proc = subprocess.Popen(  # noqa: S603  (argv list, shell=False, policy-defined)
        argv,
        stdin=subprocess.DEVNULL,
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
        start_new_session=True,  # survives the agent; not killed with its process group
        close_fds=True,
        cwd="/",
        env=child_env(),
    )
    # The agent is now the parent: reap the child when it eventually exits (no zombies).
    threading.Thread(target=proc.wait, name=f"reaper-{proc.pid}", daemon=True).start()
    return proc


async def _start_exec(spec: ServiceRestartSpec) -> int:
    try:
        proc = await asyncio.to_thread(_spawn, spec.start)
    except OSError as e:
        raise ActionFailed(f"cannot start {spec.start[0]!r}: {e}") from e
    await asyncio.sleep(START_SETTLE_SECONDS)
    rc = proc.poll()
    if rc not in (None, 0):  # None = still running (foreground service); 0 = daemonized
        raise ActionFailed(f"start command exited with code {rc} right away")
    return proc.pid


async def run(ctx: ActionContext, params: dict[str, Any], dry_run: bool) -> dict[str, Any]:
    name = params.get("service")
    if not isinstance(name, str) or set(params) != {"service"}:
        raise Rejected("params must be exactly {service: <name>}", EXIT_BAD_PARAMS)
    spec = ctx.policy.restart_services.get(name)
    if spec is None:
        raise Rejected(f"service {name!r} is not declared in agent.yml actions.service.restart")

    if spec.method == "systemd":
        argv = [ctx.policy.systemctl_path, "restart", "--", str(spec.unit)]
        plan: dict[str, Any] = {"method": "systemd", "would_run": argv}
    else:
        assert spec.process is not None
        pids = [p.pid for p in await asyncio.to_thread(_matching, spec.process)]
        plan = {
            "method": "exec",
            "would_stop_pids": pids,
            "stop_signal": spec.stop_signal,
            "would_start": list(spec.start),
        }
    plan["would_verify"] = list(spec.verify)
    if dry_run:
        return {"dry_run": True, "service": name, **plan}

    result: dict[str, Any] = {"dry_run": False, "service": name, "method": spec.method}
    if spec.method == "systemd":
        code, out = await run_argv(argv, limit_seconds=max(spec.verify_timeout_seconds, 60.0))
        result["systemctl_output"] = out[-500:]
        if code != 0:
            raise ActionFailed(f"systemctl restart exited with {code}: {out[-300:]}", data=result)
    else:
        result["stop"] = await _stop(spec)
        result["started_pid"] = await _start_exec(spec)
    failing = await verify_checks(ctx.cfg, spec.verify, spec.verify_timeout_seconds)
    result["post_check"] = {"checks": list(spec.verify), "failing": failing}
    if failing:
        raise ActionFailed(
            f"service {name!r} did not come up: failing checks {failing}", data=result
        )
    return result
