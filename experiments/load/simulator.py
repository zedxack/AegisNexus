"""One local asyncio client for the isolated L1 HTTPS endpoint."""

import asyncio
import hashlib
import math
import re
import secrets
import time
from datetime import UTC, datetime

import httpx
from aegis_agent import __version__
from observer.wire import valid_ack


async def register(db, names, marker):
    if await db.fetchval("SELECT current_database()") != "aegis_l1":
        raise RuntimeError("registration requires the disposable aegis_l1 database")
    if any(re.fullmatch(r"sim-[0-9]{3}", name) is None for name in names):
        raise ValueError("invalid virtual server name")
    tokens = {}
    async with db.transaction():
        for name in names:
            token = secrets.token_urlsafe(32)
            await db.execute(
                "INSERT INTO servers(hostname,role,display_name,agent_token_hash) VALUES($1,$2,$3,$4)",
                name,
                "l1-virtual",
                marker,
                hashlib.sha256(token.encode()).hexdigest(),
            )
            tokens[name] = token
    return tokens


async def cleanup(db, marker):
    # Refuse any other database, untagged server, or name outside the virtual namespace.
    if await db.fetchval("SELECT current_database()") != "aegis_l1":
        raise RuntimeError("cleanup requires the disposable aegis_l1 database")
    async with db.transaction():
        rows = await db.fetch(
            "SELECT id FROM servers WHERE display_name=$1 AND role='l1-virtual' "
            "AND hostname ~ '^sim-[0-9]{3}$' FOR UPDATE",
            marker,
        )
        ids = [r["id"] for r in rows]
        for table in ("commands", "actions", "alerts", "incidents"):
            await db.execute(
                f"DELETE FROM {table} WHERE server_id=ANY($1::uuid[])", ids
            )
        await db.execute("DELETE FROM servers WHERE id=ANY($1::uuid[])", ids)
    return len(ids)


# Same wire names, labels and units as a steady-state web node. Fixed normal values
# vary slightly across nodes and ticks, independently of the real web-01 CPU fault.
def samples(node, tick, ts):
    phase = math.sin(node + tick / 4)
    metrics = [
        ("cpu.percent", "", 20 + 4 * phase),
        ("mem.percent", "", 35 + phase),
        ("mem.available_bytes", "", 174000000 - phase * 1000000),
        ("swap.percent", "", 0),
        ("disk.used_percent", "/", 25),
        ("disk.used_percent", "/data", 8),
        ("disk.read_bps", "", 1200 + 80 * phase),
        ("disk.write_bps", "", 1400 + 70 * phase),
        ("net.rx_bps", "eth0", 4000 + 100 * phase),
        ("net.tx_bps", "eth0", 3000 + 90 * phase),
        ("proc.count", "", 12),
        ("service.up", "nginx", 1),
        ("service.up", "http", 1),
    ]
    return [{"ts": ts, "metric": m, "label": l, "value": v} for m, l, v in metrics]


async def send_node(
    client, name, token, index, count, start, deadline, ledger, attempts
):
    tick = 0
    due = start + (index - 1) * 15 / count
    while due < deadline:
        await asyncio.sleep(max(0, due - time.monotonic()))
        woke = time.monotonic()
        if woke >= deadline:
            break
        # Skip elapsed slots after host suspension; never replay them in a burst.
        skipped = max(0, int((woke - due) // 15))
        tick += skipped
        due += 15 * skipped
        now = datetime.now(UTC)
        batch = samples(index, tick, now.isoformat())
        ledger[(name, now)] = {(s["metric"], s["label"]) for s in batch}
        body = {
            "hostname": name,
            "agent_version": __version__,
            "sent_at": now.isoformat(),
            "samples": batch,
        }
        before = time.monotonic()
        ok = False
        try:
            response = await client.post(
                "/api/v1/ingest/metrics",
                json=body,
                headers={"Authorization": "Bearer " + token},
            )
            if response.status_code == 200:
                ok = valid_ack(response.json(), len(batch))
        except (httpx.HTTPError, ValueError):
            pass  # Record the failed attempt; the safety monitor stops the ramp at >1%.
        attempts.append((ok, (time.monotonic() - before) * 1000))
        tick += 1
        due += 15
