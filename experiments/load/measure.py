"""Measure one fixed 10-minute plateau in the isolated stack."""

import asyncio
import json
import os
import re
import time
from collections import Counter
from datetime import UTC, datetime, timedelta
from pathlib import Path

import httpx
from app.experiments.stats import percentile
from simulator import send_node
from stack import REAL, ROOT, command


def quantiles(values):
    return {
        f"p{p}": round(percentile(values, p / 100), 3) if values else None
        for p in (50, 95, 99)
    }


def available_mib():
    match = re.search(
        r"^MemAvailable:\s+(\d+)", Path("/proc/meminfo").read_text(), re.MULTILINE
    )
    return int(match[1]) / 1024


def mib(value):
    m = re.fullmatch(r"([\d.]+)(B|KiB|MiB|GiB)", value)
    return float(m[1]) * {"B": 2**-20, "KiB": 2**-10, "MiB": 1, "GiB": 1024}[m[2]]


async def resources(project):
    services = ("backend", "analyzer", "db")
    payload = await command(
        "docker",
        "stats",
        "--no-stream",
        "--format",
        "{{json .}}",
        *(f"{project}-{s}-1" for s in services),
    )
    out = {}
    for row in map(json.loads, payload.splitlines()):
        svc = row["Name"].removeprefix(project + "-").removesuffix("-1")
        usage, limit = map(mib, row["MemUsage"].split(" / "))
        out[svc] = {
            "cpu_pct": float(row["CPUPerc"].rstrip("%")),
            "ram_mib": usage,
            "ram_limit_mib": limit,
        }
    if set(out) != set(services):
        raise RuntimeError("missing Docker resource sample")
    return out


class Traces:
    def __init__(self, folder):
        self.files = {n: (folder / (n + ".jsonl")).open() for n in (*REAL, "analyzer")}
        for f in self.files.values():
            f.seek(0, 2)

    def records(self):
        for name, f in self.files.items():
            while True:
                pos = f.tell()
                line = f.readline()
                if not line.endswith("\n"):
                    f.seek(pos)
                    break
                yield name, json.loads(line)

    def close(self):
        for f in self.files.values():
            f.close()


async def fault(web):
    if not re.fullmatch(r"aegisl1[0-9a-f]{12}-nodes", web):
        raise ValueError("fault requires an isolated L1 testbed")
    proc = await asyncio.create_subprocess_exec(
        str(ROOT / "scripts/fault.sh"),
        "web-01",
        "cpu",
        "150",
        env=dict(os.environ, FAULT_TESTBED_PROJECT=web),
        stdout=asyncio.subprocess.PIPE,
        stderr=asyncio.subprocess.DEVNULL,
    )
    try:
        out, _ = await proc.communicate()
        if proc.returncode:
            raise RuntimeError("testbed CPU fault failed")
        start = re.search(rb"^start_utc=(\S+)", out, re.MULTILINE)
        return datetime.fromisoformat(start[1].decode())
    finally:
        if proc.returncode is None:
            proc.terminate()
            await proc.wait()


def stop_reason(free, stats, ingest, dashboard):
    if free < 512:
        return "WSL MemAvailable < 512 MiB"
    if stats and any(
        v["ram_mib"] > 0.95 * v["ram_limit_mib"] for v in stats[-1]["services"].values()
    ):
        return "container memory > 95% of limit"
    for name, attempts in (("ingest", ingest), ("dashboard", dashboard)):
        if sum(not ok for ok, _ in attempts) * 100 > len(attempts):
            return f"{name} errors > 1%"
    return None


async def phase(scope, client, agent_client, tokens):
    db, project, web, folder, _ = scope
    n = len(tokens)
    count_nodes = await db.fetchval("SELECT count(*) FROM servers WHERE is_active")
    if count_nodes != 3 + n:
        raise RuntimeError("unexpected active server count")
    size_sql = "SELECT pg_database_size(current_database())"
    size_before = await db.fetchval(size_sql)
    traces = Traces(folder)
    start = time.monotonic()
    begin = datetime.now(UTC)
    end = start + 600
    ledger, attempts, real_attempts, cycles, dashboard, stats = {}, [], [], [], [], []
    fault_task = None
    boundary = None
    min_free = available_mib()

    def drain():
        for host, row in traces.records():
            if row["kind"] == "cycle":
                cycles.append(row["ms"])
            elif row["kind"] == "ingest":
                real_attempts.append((row["ok"], row["ms"]))
            elif row["kind"] == "collect":
                ts = datetime.fromisoformat(row["ts"])
                if ts >= begin:
                    ledger[(host, ts)] = {tuple(pair) for pair in row["keys"]}

    async def probe():
        next_poll = start
        while next_poll < end:
            await asyncio.sleep(max(0, next_poll - time.monotonic()))
            before = time.monotonic()
            ok = False
            try:
                response = await client.get("/api/v1/overview")
                ok = response.status_code == 200 and isinstance(response.json(), dict)
            except (httpx.HTTPError, ValueError):
                pass
            dashboard.append((ok, 1000 * (time.monotonic() - before)))
            stats.append(
                {
                    "elapsed_s": round(time.monotonic() - start, 2),
                    "services": await resources(project),
                }
            )
            next_poll += 15

    senders = [
        asyncio.create_task(
            send_node(agent_client, name, token, i, n, start, end, ledger, attempts)
        )
        for i, (name, token) in enumerate(tokens.items(), 1)
    ]
    monitor = asyncio.create_task(probe())
    try:
        while time.monotonic() < end:
            drain()
            for task in [monitor, *senders]:
                if task.done():
                    task.result()
            min_free = min(min_free, available_mib())
            boundary = stop_reason(min_free, stats, real_attempts + attempts, dashboard)
            if boundary:
                break
            if fault_task is None and time.monotonic() >= start + 150:
                if await db.fetchval(
                    "SELECT count(*) FROM alerts a JOIN servers s ON s.id=a.server_id "
                    "WHERE s.hostname='web-01' AND rule_key='cpu_high' AND state='firing'"
                ):
                    raise RuntimeError("web-01 already has a firing cpu_high")
                fault_task = asyncio.create_task(fault(web))
            if fault_task and fault_task.done():
                fault_task.result()
            await asyncio.sleep(min(1, max(0, end - time.monotonic())))
        finish = datetime.now(UTC)
        elapsed = time.monotonic() - start
        drain()
        if not boundary:
            await asyncio.gather(*senders, monitor)
            boundary = stop_reason(
                min(min_free, available_mib()),
                stats,
                real_attempts + attempts,
                dashboard,
            )
        fault_start = await fault_task if fault_task and not boundary else None
    finally:
        for t in [monitor, *senders, *([fault_task] if fault_task else [])]:
            if not t.done():
                t.cancel()
        await asyncio.gather(
            monitor,
            *senders,
            *([fault_task] if fault_task else []),
            return_exceptions=True,
        )
        traces.close()
    size_after = await db.fetchval(size_sql)
    # Allow the last real collection to finish its HTTP transaction before reconciliation.
    await asyncio.sleep(2)
    rows = await db.fetch(
        "SELECT s.hostname,m.ts,m.metric,m.label FROM metric_samples m "
        "JOIN servers s ON s.id=m.server_id WHERE ts BETWEEN $1 AND $2",
        begin,
        finish,
    )
    stored = {(r["hostname"], r["ts"], r["metric"], r["label"]) for r in rows}
    real_pts = virtual_pts = real_lost = virtual_lost = 0
    for (host, ts), keys in ledger.items():
        missing = sum((host, ts, m, l) not in stored for m, l in keys)
        if host in REAL:
            real_pts += len(keys)
            real_lost += missing
        else:
            virtual_pts += len(keys)
            virtual_lost += missing
    detected = None
    if fault_start:
        detected = await db.fetchval(
            "SELECT min(a.started_at) FROM alerts a JOIN servers s ON s.id=a.server_id "
            "WHERE s.hostname='web-01' AND a.rule_key='cpu_high' "
            "AND a.started_at BETWEEN $1 AND $2",
            fault_start,
            fault_start + timedelta(seconds=180),
        )
    both = real_attempts + attempts
    batches = Counter(host for host, ts in ledger)
    if not boundary and (
        any(batches[h] < 39 for h in REAL)
        or any(batches[h] != 40 for h in tokens)
        or not cycles
        or not real_attempts
        or not stats
    ):
        raise RuntimeError("incomplete plateau measurements")

    def calls(data):
        return {
            "n": len(data),
            "errors": sum(not ok for ok, _ in data),
            "ms": quantiles([ms for ok, ms in data if ok]),
        }

    return {
        "virtual": n,
        "total": n + 3,
        "begin": begin.isoformat(),
        "end": finish.isoformat(),
        "elapsed_s": round(elapsed, 3),
        "boundary": boundary,
        "ingest": calls(both),
        "real_ingest": calls(real_attempts),
        "virtual_ingest": calls(attempts),
        "dashboard": calls(dashboard),
        "cycle_ms": quantiles(cycles),
        "cycles": len(cycles),
        "pg_growth_bytes": size_after - size_before,
        "min_available_mib": round(min_free, 1),
        "real_points": real_pts,
        "virtual_points": virtual_pts,
        "real_missing": real_lost,
        "virtual_missing": virtual_lost,
        "fault_at": fault_start.isoformat() if fault_start else None,
        "detected_at": detected.isoformat() if detected else None,
        "mttd_s": round((detected - fault_start).total_seconds(), 3)
        if detected
        else None,
        "resources": stats,
    }
