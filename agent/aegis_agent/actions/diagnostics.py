"""diagnostics.collect - read-only snapshot. Never includes command lines (may hold secrets)."""

import asyncio
import os
import time
from typing import Any

import psutil

from aegis_agent.actions.common import ActionContext

TOP_N = 5
CPU_SAMPLE_SECONDS = 1.0


def _prime() -> list[psutil.Process]:
    procs = []
    for p in psutil.process_iter():
        try:
            p.cpu_percent(None)  # first call only sets the baseline
            procs.append(p)
        except psutil.Error:
            continue
    return procs


def _read(procs: list[psutil.Process]) -> list[dict[str, Any]]:
    rows = []
    for p in procs:
        try:
            with p.oneshot():
                rows.append(
                    {
                        "pid": p.pid,
                        "name": p.name(),
                        "cpu_percent": round(p.cpu_percent(None), 1),
                        "rss_mb": round(p.memory_info().rss / 2**20, 1),
                    }
                )
        except psutil.Error:
            continue
    return rows


def _disks(extra: tuple[str, ...]) -> list[dict[str, Any]]:
    mounts = [p.mountpoint for p in psutil.disk_partitions(all=False)]
    mounts += [m for m in extra if m not in mounts]
    out = []
    for mp in mounts:
        try:
            u = psutil.disk_usage(mp)
        except OSError:
            continue
        out.append(
            {
                "mount": mp,
                "used_percent": u.percent,
                "free_mb": round(u.free / 2**20, 1),
                "total_mb": round(u.total / 2**20, 1),
            }
        )
    return out


async def run(ctx: ActionContext, params: dict[str, Any], dry_run: bool) -> dict[str, Any]:
    # Read-only already: dry_run changes nothing, but we still do the full collection so the
    # operator sees exactly what the real run would return.
    procs = await asyncio.to_thread(_prime)
    await asyncio.sleep(CPU_SAMPLE_SECONDS)
    rows = await asyncio.to_thread(_read, procs)
    load = os.getloadavg()
    return {
        "dry_run": dry_run,
        "top_cpu": sorted(rows, key=lambda r: r["cpu_percent"], reverse=True)[:TOP_N],
        "top_mem": sorted(rows, key=lambda r: r["rss_mb"], reverse=True)[:TOP_N],
        "disks": await asyncio.to_thread(_disks, ctx.cfg.extra_disk_mounts),
        "load_avg": [round(x, 2) for x in load],
        "uptime_seconds": int(time.time() - psutil.boot_time()),
    }
