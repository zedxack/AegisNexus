"""Smoke check of the `disk` fault on web-01, run BETWEEN experiment runs (never during one).

    cd backend && PYTHONPATH=. uv run python ../scripts/smoke_disk_holder.py

Holds the real injector `disk` fault for ~30 s and asserts: the marker is found by the same check
that injector._verify_started uses (once while held, from a second probe, and via hold() itself),
/data is full while held, and after infra.cleanup_node there is no fill file, no marker process and
/data is back to its base usage. Exit code 0 = all passed; anything else stops the chain.
"""

import asyncio
import sys

from app.experiments import infra, injector
from app.experiments.plan import Scenario

NODE = "web-01"
HOLD_S = 30


async def used_percent() -> int:
    p = await infra.dexec(NODE, "sh", "-c", "df -m /data | tail -1 | awk '{print $5}'")
    return int(p.stdout.strip().rstrip("%"))


async def leftovers() -> str:
    p = await infra.dexec(NODE, "sh", "-c", "ls /data")
    return p.stdout.strip()


async def probe_while_held(failures: list[str]) -> None:
    await asyncio.sleep(15)  # well after the 8 s verification and the instant fill
    if not await injector.fault_process_running(NODE):
        failures.append("marker NOT found while the fault is held (second probe)")
    pct = await used_percent()
    print(
        f"while held: marker found={await injector.fault_process_running(NODE)}, /data {pct}%"
    )
    if pct < 99:
        failures.append(f"/data only {pct}% full while held")


async def main() -> int:
    failures: list[str] = []
    base = await used_percent()
    if base > 5 or await leftovers() or await injector.fault_process_running(NODE):
        print(f"FAIL: {NODE} not clean before the smoke check (/data {base}%)")
        return 2
    sc = Scenario(
        key="smoke_disk_holder", node=NODE, kind="disk", duration_seconds=HOLD_S
    )
    probe = asyncio.create_task(probe_while_held(failures))
    try:
        await injector.hold(sc)  # raises InfraError if its own verification fails
        print("hold(): verification passed")
    except Exception as e:  # noqa: BLE001 - any failure fails the check
        failures.append(f"hold() failed: {type(e).__name__}: {e}")
    finally:
        await asyncio.gather(probe, return_exceptions=True)
        await asyncio.shield(infra.cleanup_node(NODE))
    after, left = await used_percent(), await leftovers()
    marker = await injector.fault_process_running(NODE)
    running = await infra.service_running(NODE)
    print(f"after cleanup: /data {after}% (base {base}%), files={left!r}, marker={marker}, "
          f"service={running}")  # fmt: skip
    if left:
        failures.append(f"leftover files in /data: {left!r}")
    if after != base:
        failures.append(f"/data {after}% != base {base}%")
    if marker:
        failures.append("marker process still running after cleanup")
    if not running:
        failures.append("nginx not running after cleanup")
    for f in failures:
        print("FAIL:", f)
    print("SMOKE PASSED" if not failures else "SMOKE FAILED")
    return 1 if failures else 0


sys.exit(asyncio.run(main()))
