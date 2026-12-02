"""Fault catalogue (ADR 0007). Every fault runs INSIDE a testbed container, is self-limiting
(`timeout`/duration inside the container process) and is cleaned up idempotently by
`infra.cleanup_node` - also after a runner crash (`resume`).

Obvious faults (static rules are expected to detect them): stop-service, cpu, mem, disk.
Subtle faults (static rules are expected to MISS at least some): cpu-sustained (~65%), mem-leak
(slow growth, stays < 90%), disk-trend (slow growth, stays < 85%), service-flap (down/up ~20 s).
`none` = negative scenario: no fault, only the background load (optionally forced benign bursts).

`hold(...)` always returns only AFTER the scheduled duration, even if the responder already
killed the burner - so `cleared_at` is the scheduled end (ADR 0007 section 3).
"""

import asyncio
import logging
import time

from app.experiments import faultcode, infra
from app.experiments.plan import Scenario

log = logging.getLogger("aegisnexus.experiments")

# The agent reports cpu.percent relative to the container's CPU limit (compose: cpus 0.5).
CPU_LIMIT_CORES = 0.5

DEFAULTS: dict[str, dict[str, float]] = {
    "cpu-sustained": {"target_percent": 65},
    "mem-leak": {"target_percent": 80},
    "disk-trend": {"target_percent": 80},
    "service-flap": {"down_seconds": 20, "up_seconds": 20},
    **faultcode.DEFAULTS,
    "none": {"burst_count": 0, "burst_seconds": 25, "burst_gap_seconds": 60},
}


def effective_params(sc: Scenario) -> dict[str, float]:
    return {**DEFAULTS.get(sc.kind, {}), **sc.params}


async def _exec_python(node: str, code: str, hold_seconds: float) -> None:
    """Run python code in the node; `# aegis-fault` in the code makes it pkill-able."""
    p = await infra.dexec(
        node, "python", "-c", f"# {infra.MARK}\n{code}", max_seconds=hold_seconds + 60
    )
    if p.returncode not in (0, 124, 137, 143):  # 137/143: killed by the responder or by cleanup
        log.warning("%s: injector exited %s: %s", node, p.returncode, p.stderr.strip()[-200:])


CPU_DUTY = """
import time
duty, secs = {duty}, {secs}
end = time.monotonic() + secs
while time.monotonic() < end:
    t = time.monotonic()
    while time.monotonic() - t < 0.1 * duty:
        pass
    time.sleep(0.1 * (1 - duty))
"""

MEM_RAMP = """
import time
secs, target = {secs}, {target}
limit = int(open('/sys/fs/cgroup/memory.max').read())
start = int(open('/sys/fs/cgroup/memory.current').read())
want = max(0, int(limit * target / 100) - start)
step_s, chunks = {step}, []
steps = max(1, int(secs / step_s))
per = want // steps
t0 = time.monotonic()
for i in range(steps):
    b = bytearray(per)
    b[::4096] = b'\\x01' * len(b[::4096])   # touch every page => really resident
    chunks.append(b)
    nxt = t0 + (i + 1) * step_s
    if i < steps - 1:
        time.sleep(max(0, nxt - time.monotonic()))
time.sleep(max(0, t0 + secs - time.monotonic()))
"""

# A stale (mtime 2 h ago) *.log file fills {dir}: the situation that the cleanup_old_logs
# playbook is designed for (ADR 0007: scenario `disk`). The fill is instant; what is held is the
# LAST command. It must stay identifiable by `pgrep -f {mark}` however the shell treats it: a
# comment (`# {mark}`) is lost when the shell exec()s the last command (BusyBox ash, bash -c,
# newer dash), so the marker is a real argv element of a long-lived python process instead.
DISK_FILL = (
    "dd if=/dev/zero of={dir}/aegis-fault.log bs=1M 2>/dev/null; "
    "touch -d \"$(date -d @$(( $(date +%s) - 7200 )) '+%Y-%m-%d %H:%M:%S')\" "
    "{dir}/aegis-fault.log; "
    "{py} -c 'import sys, time; time.sleep(int(sys.argv[1]))' {secs} {mark}"
)

DISK_RAMP = """
import os, time
secs, target = {secs}, {target}
path = '/data/aegis-fault.fill'
st = os.statvfs('/data')
total = st.f_blocks * st.f_frsize
used = (st.f_blocks - st.f_bfree) * st.f_frsize
want = max(0, int(total * target / 100) - used)
step_s = {step}
steps = max(1, int(secs / step_s))
per = want // steps
t0 = time.monotonic()
with open(path, 'wb') as f:
    for i in range(steps):
        f.write(b'\\0' * per)
        f.flush()
        os.fsync(f.fileno())
        if i < steps - 1:
            time.sleep(max(0, t0 + (i + 1) * step_s - time.monotonic()))
time.sleep(max(0, t0 + secs - time.monotonic()))
"""


async def _sleep_until(deadline: float) -> None:
    await asyncio.sleep(max(0.0, deadline - time.monotonic()))


VERIFY_AFTER_S = 8.0


async def fault_process_running(node: str) -> bool:
    """The check that decides whether an injected fault is alive: some process in the node
    carries the marker in its command line (shared with scripts/smoke_disk_holder.py)."""
    p = await infra.dexec(node, "pgrep", "-f", infra.MARK, max_seconds=30)
    return p.returncode == 0


async def _verify_started(sc: Scenario) -> None:
    """A fault that never took effect must not be recorded as `done` (it would show up as a
    missed detection). Raises InfraError so that the row becomes `failed` (reviewer finding)."""
    await asyncio.sleep(VERIFY_AFTER_S)
    if sc.kind in ("stop-service", "service-flap"):
        # flapping may be in its "up" phase at this instant: only the first kill is verified
        if sc.kind == "stop-service" and await infra.service_running(sc.node):
            raise infra.InfraError(f"{sc.node}: service still running after the kill")
        return
    if sc.kind == "none":
        return
    if not await fault_process_running(sc.node):
        raise infra.InfraError(f"{sc.node}: injected {sc.kind} process is not running")


async def hold(sc: Scenario) -> None:
    """Apply the fault (verified after a few seconds), keep it for the duration, return."""
    check = asyncio.create_task(_verify_started(sc))
    try:
        await _hold(sc)
    finally:
        if not check.done():
            check.cancel()
    if not check.cancelled():
        check.result()  # raises the verification error, if any


async def _hold(sc: Scenario) -> None:
    """Apply the fault, keep it for sc.duration_seconds, return. Cleanup is the caller's job
    (infra.cleanup_node) so it also runs when this raises or is cancelled."""
    node, secs = sc.node, sc.duration_seconds
    params = effective_params(sc)
    deadline = time.monotonic() + secs
    match sc.kind:
        case "stop-service":
            await infra.kill_service(node)
            await _sleep_until(deadline)
        case "cpu":
            # one core of busy loop; the node's limit is 0.5 CPU => cpu.percent ~ 100
            await infra.dexec(
                node, "timeout", str(secs), "sh", "-c", f"while :; do :; done # {infra.MARK}",
                max_seconds=secs + 60,
            )  # fmt: skip
            await _sleep_until(deadline)
        case "cpu-sustained":
            # busy fraction of ONE core so that usage = target% of the 0.5-CPU limit
            duty = params["target_percent"] / 100 * CPU_LIMIT_CORES
            await _exec_python(node, CPU_DUTY.format(duty=duty, secs=secs), secs)
            await _sleep_until(deadline)
        case "mem":
            # allocate up to ~93% of the cgroup limit at once and keep it for the whole duration
            await _exec_python(node, MEM_RAMP.format(secs=secs, target=93, step=secs), secs)
            await _sleep_until(deadline)
        case "mem-leak":
            await _exec_python(
                node,
                MEM_RAMP.format(secs=secs, target=params["target_percent"], step=10),
                secs,
            )
            await _sleep_until(deadline)
        case "disk":
            await infra.dexec(
                node, "sh", "-c",
                DISK_FILL.format(dir="/data", secs=secs, mark=infra.MARK, py="python"),
                max_seconds=secs + 60,
            )  # fmt: skip
            await _sleep_until(deadline)
        case "disk-trend":
            await _exec_python(
                node,
                DISK_RAMP.format(secs=secs, target=params["target_percent"], step=10),
                secs,
            )
            await _sleep_until(deadline)
        case "cpu-mem" | "disk-io" | "net-burst" | "mem-sawtooth":
            code = faultcode.payload(sc.kind, secs, sc.params)
            await _exec_python(node, code, secs)
            await _sleep_until(deadline)
        case "service-flap":
            down, up = params["down_seconds"], params["up_seconds"]
            while time.monotonic() < deadline:
                await infra.kill_service(node)
                await asyncio.sleep(min(down, max(0.0, deadline - time.monotonic())))
                await infra.start_service(node)
                await asyncio.sleep(min(up, max(0.0, deadline - time.monotonic())))
        case "none":
            bursts = int(params["burst_count"])
            for i in range(bursts):
                await infra.load_burst(params["burst_seconds"], 4)
                await asyncio.sleep(params["burst_seconds"] + params["burst_gap_seconds"])
                if time.monotonic() >= deadline and i < bursts - 1:
                    break
            await _sleep_until(deadline)
        case _:
            raise ValueError(f"unknown fault kind {sc.kind!r}")
