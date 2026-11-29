"""process.kill_top {by: cpu|mem}

Targets the single top process. It is refused (rejected_by_agent, nothing killed) if that
process is the agent itself, PID 1, an ancestor of the agent, or has a protected name from
agent.yml. SIGTERM first, SIGKILL after the grace period.

Optional guard {expect_pid, expect_name} (both or neither): the action proceeds only if the
CURRENT top process has exactly that pid AND name (the playbook engine passes what the dry-run
showed to the approver); otherwise Rejected("target changed") and nothing is killed."""

import asyncio
import contextlib
import os
from collections.abc import Callable
from typing import Any

import psutil

from aegis_agent.actions.common import (
    EXIT_BAD_PARAMS,
    ActionContext,
    ActionFailed,
    Rejected,
)

CPU_SAMPLE_SECONDS = 1.0
# Always protected, whatever agent.yml says (it can only add to this set).
BUILTIN_PROTECTED = frozenset(
    {"systemd", "init", "sshd", "dockerd", "containerd", "tini", "kthreadd", "dbus-daemon"}
)


def _ancestors() -> set[int]:
    out: set[int] = set()
    try:
        p: psutil.Process | None = psutil.Process(os.getpid()).parent()
        while p is not None and p.pid not in out:
            out.add(p.pid)
            p = p.parent()
    except psutil.Error:
        pass
    return out


def _snapshot(by: str, allow: Callable[[int], bool] | None) -> list[dict[str, Any]]:
    procs = []
    for p in psutil.process_iter():
        try:
            if p.pid == 0 or (allow is not None and not allow(p.pid)):
                continue
            if p.status() == psutil.STATUS_ZOMBIE:
                continue
            if by == "cpu":
                p.cpu_percent(None)
            procs.append(p)
        except psutil.Error:
            continue
    return [{"proc": p} for p in procs]


def _read(items: list[dict[str, Any]], by: str) -> list[dict[str, Any]]:
    rows: list[dict[str, Any]] = []
    for item in items:
        p: psutil.Process = item["proc"]
        try:
            with p.oneshot():
                rows.append(
                    {
                        "proc": p,
                        "pid": p.pid,
                        "name": p.name(),
                        "cpu_percent": round(p.cpu_percent(None), 1) if by == "cpu" else None,
                        "rss_mb": round(p.memory_info().rss / 2**20, 1),
                    }
                )
        except psutil.Error:
            continue
    key = "cpu_percent" if by == "cpu" else "rss_mb"
    rows.sort(key=lambda r: float(r[key]), reverse=True)
    return rows


def _alive(p: psutil.Process) -> bool:
    try:
        return p.is_running() and p.status() != psutil.STATUS_ZOMBIE
    except psutil.Error:
        return False


async def _wait_gone(p: psutil.Process, seconds: float) -> bool:
    loop = asyncio.get_running_loop()
    deadline = loop.time() + seconds
    while _alive(p):
        if loop.time() >= deadline:
            return False
        await asyncio.sleep(0.1)
    return True


def _public(row: dict[str, Any]) -> dict[str, Any]:
    # name only, never the command line (it may contain secrets)
    return {k: v for k, v in row.items() if k != "proc"}


async def run(ctx: ActionContext, params: dict[str, Any], dry_run: bool) -> dict[str, Any]:
    by = params.get("by")
    keys = set(params)
    guarded = keys == {"by", "expect_pid", "expect_name"}
    if by not in ("cpu", "mem") or not (keys == {"by"} or guarded):
        raise Rejected(
            "params must be {by: cpu|mem} plus optionally both expect_pid and expect_name",
            EXIT_BAD_PARAMS,
        )
    expect_pid, expect_name = params.get("expect_pid"), params.get("expect_name")
    if guarded and (
        not isinstance(expect_pid, int)
        or isinstance(expect_pid, bool)
        or expect_pid < 1
        or not isinstance(expect_name, str)
        or not expect_name
    ):
        raise Rejected(
            "expect_pid must be a positive integer, expect_name a string", EXIT_BAD_PARAMS
        )
    pol = ctx.policy

    items = await asyncio.to_thread(_snapshot, by, ctx.process_filter)
    if by == "cpu":
        await asyncio.sleep(CPU_SAMPLE_SECONDS)
    rows = await asyncio.to_thread(_read, items, by)
    if not rows:
        raise ActionFailed("no processes visible")
    top = rows[0]
    target: psutil.Process = top["proc"]
    info = _public(top)

    if guarded and (top["pid"] != expect_pid or top["name"] != expect_name):
        raise Rejected(
            f"target changed: expected pid {expect_pid} ({expect_name}), current top process is "
            f"pid {top['pid']} ({top['name']}); nothing killed"
        )

    me, protected_pids = os.getpid(), _ancestors() | {1}
    if top["pid"] == me:
        raise Rejected(f"top process is the agent itself (pid {me}); refusing", 3)
    if top["pid"] in protected_pids:
        raise Rejected(
            f"top process pid {top['pid']} ({top['name']}) is PID 1 or an ancestor of the agent"
        )
    if top["name"] in pol.protected_names | BUILTIN_PROTECTED:
        raise Rejected(f"top process {top['name']!r} (pid {top['pid']}) is in protected_names")
    if by == "cpu" and top["cpu_percent"] < pol.kill_min_cpu_percent:
        raise ActionFailed(
            f"top process uses {top['cpu_percent']}% cpu, below min_cpu_percent "
            f"{pol.kill_min_cpu_percent}; nothing killed",
            data={"top": info},
        )

    plan = {
        "target": info,
        "signals": ["SIGTERM", f"SIGKILL after {pol.kill_grace_seconds:g}s if still alive"],
    }
    if dry_run:
        return {"dry_run": True, **plan}

    outcome = "sigterm"
    with contextlib.suppress(psutil.NoSuchProcess):
        target.terminate()
        if not await _wait_gone(target, pol.kill_grace_seconds):
            outcome = "sigkill"
            target.kill()
            if not await _wait_gone(target, 5):
                raise ActionFailed(f"pid {top['pid']} survived SIGKILL", data={"target": info})
    return {"dry_run": False, "target": info, "killed_with": outcome}
