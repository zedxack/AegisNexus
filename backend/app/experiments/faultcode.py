"""Python payloads of the held-out fault kinds (Stage 9, experiments/plans/holdout.yml).

Single source of truth for BOTH the experiment injector and scripts/fault.sh (which prints the
payload with `python -m app.experiments.faultcode KIND SECONDS [key=value ...]` and runs it inside
the testbed container). Pure: no I/O, no imports from the rest of the package.

Every payload is a self-limiting python program that starts with `# aegis-fault` (so `pkill -f` /
`pgrep -f` find it) and ends by itself after `secs`. Parameters travel as a `P = {...}` literal in
front of a constant body, so the bodies need no brace escaping.

Kinds (what the agent measures -> what moves):
  cpu-mem        cpu.percent +cpu_percent AND mem.percent -> mem_percent, both below the static
                 thresholds (90 %): a MULTIVARIATE deviation
  disk-io        disk.read_bps / disk.write_bps ~ target_mbps each (cgroup io.stat, real block
                 I/O: O_SYNC-style fsync + fadvise(DONTNEED)); a bounded file_mb file in
                 /var/tmp, so the disk is NOT filled
  net-burst      net.tx_bps of the node ~ target_mbps (UDP datagrams to the `loadgen` container,
                 which drops them: no other monitored node is touched)
  mem-sawtooth   mem.percent rises linearly to high_percent over 80 % of each period, is
                 released at once, idles 20 % of the period; repeated until the end
"""

import json
import sys

MARK = "aegis-fault"
IO_FILE = "/var/tmp/aegis-fault-io.bin"  # removed by infra.cleanup_node / fault.sh

# kind -> defaults of the parameters (also the complete list of allowed parameter names)
DEFAULTS: dict[str, dict[str, float]] = {
    "cpu-mem": {"cpu_percent": 20, "mem_percent": 45, "ramp_seconds": 60},
    "disk-io": {"target_mbps": 30, "file_mb": 32},
    "net-burst": {"target_mbps": 4},
    "mem-sawtooth": {"high_percent": 60, "period_seconds": 120},
}

_CPU_LIMIT_CORES = 0.5  # the testbed nodes' compose limit (injector.CPU_LIMIT_CORES)

CPU_MEM = r"""
import time
limit = int(open('/sys/fs/cgroup/memory.max').read())
start = int(open('/sys/fs/cgroup/memory.current').read())
want = max(0, int(limit * P['mem_percent'] / 100) - start)
step = 5.0
steps = max(1, int(P['ramp_seconds'] / step))
per = want // steps
duty = P['duty']
chunks = []
t0 = time.monotonic()
end = t0 + P['secs']
while time.monotonic() < end:
    due = min(steps, int((time.monotonic() - t0) / step) + 1)
    while len(chunks) < due:
        b = bytearray(per)
        b[::4096] = b'\x01' * len(b[::4096])   # touch every page => really resident
        chunks.append(b)
    t = time.monotonic()
    while time.monotonic() - t < 0.1 * duty:
        pass
    time.sleep(0.1 * (1 - duty))
"""

DISK_IO = r"""
import os, time
mb = int(P['file_mb'])
chunk = 1024 * 1024
buf = b'\x01' * chunk
period = mb / P['target_mbps']          # one cycle = mb MiB written + mb MiB read back
end = time.monotonic() + P['secs']
fd = os.open(P['path'], os.O_RDWR | os.O_CREAT, 0o600)
try:
    while time.monotonic() < end:
        t = time.monotonic()
        os.lseek(fd, 0, 0)
        for _ in range(mb):
            os.write(fd, buf)
        os.fsync(fd)
        os.posix_fadvise(fd, 0, 0, os.POSIX_FADV_DONTNEED)   # the read-back must hit the device
        os.lseek(fd, 0, 0)
        for _ in range(mb):
            os.read(fd, chunk)
        os.posix_fadvise(fd, 0, 0, os.POSIX_FADV_DONTNEED)
        time.sleep(max(0.0, period - (time.monotonic() - t)))
finally:
    os.close(fd)
    os.unlink(P['path'])
"""

NET_BURST = r"""
import socket, time
tick, size = 0.05, 1200
per_tick = max(1, int(P['target_mbps'] * 1e6 * tick / size))
addr = (socket.gethostbyname('loadgen'), 9)   # discard port; the kernel drops it
s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
payload = b'\x00' * size
t0 = time.monotonic()
end = t0 + P['secs']
n = 0
while time.monotonic() < end:
    for _ in range(per_tick):
        s.sendto(payload, addr)
    n += 1
    time.sleep(max(0.0, t0 + n * tick - time.monotonic()))
"""

MEM_SAWTOOTH = r"""
import gc, time
limit = int(open('/sys/fs/cgroup/memory.max').read())
start = int(open('/sys/fs/cgroup/memory.current').read())
want = max(0, int(limit * P['high_percent'] / 100) - start)
period = P['period_seconds']
rise = 0.8 * period
step = max(0.5, min(5.0, rise / 8))     # >= 8 steps per rise (period 120 s -> 5 s steps)
steps = max(1, int(rise / step))
per = want // steps
end = time.monotonic() + P['secs']
while time.monotonic() < end:
    chunks = []
    t0 = time.monotonic()
    for i in range(steps):
        if time.monotonic() >= end:
            break
        b = bytearray(per)
        b[::4096] = b'\x01' * len(b[::4096])
        chunks.append(b)
        time.sleep(max(0.0, min(t0 + (i + 1) * step, end) - time.monotonic()))
    chunks.clear()                 # the release: memory drops at once
    del chunks
    gc.collect()
    time.sleep(max(0.0, min(t0 + period, end) - time.monotonic()))
"""

BODIES = {
    "cpu-mem": CPU_MEM,
    "disk-io": DISK_IO,
    "net-burst": NET_BURST,
    "mem-sawtooth": MEM_SAWTOOTH,
}


def effective(kind: str, params: dict[str, float] | None = None) -> dict[str, float]:
    return {**DEFAULTS[kind], **(params or {})}


def payload(kind: str, secs: int, params: dict[str, float] | None = None) -> str:
    """The complete python program for `kind` (a self-limiting process of `secs` seconds)."""
    if kind not in BODIES:
        raise ValueError(f"unknown held-out fault kind {kind!r}")
    p: dict[str, float | str | int] = {**effective(kind, params), "secs": secs}
    if kind == "cpu-mem":
        p["duty"] = float(p["cpu_percent"]) / 100 * _CPU_LIMIT_CORES  # busy share of one core
    if kind == "disk-io":
        p["path"] = IO_FILE
    return f"# {MARK}\nP = {json.dumps(p)}\n{BODIES[kind]}"


def main(argv: list[str]) -> int:
    if len(argv) < 2 or argv[0] not in BODIES or not argv[1].isdigit():
        print(f"usage: faultcode <{'|'.join(BODIES)}> <seconds> [key=value ...]", file=sys.stderr)
        return 64
    params: dict[str, float] = {}
    for kv in argv[2:]:
        k, _, v = kv.partition("=")
        if k not in DEFAULTS[argv[0]]:
            print(f"unknown parameter {k!r} for {argv[0]}", file=sys.stderr)
            return 64
        try:
            params[k] = float(v)
        except ValueError:
            params[k] = float("nan")
        if not 0 < params[k] <= (99 if k.endswith("_percent") else 1000):  # same bounds as plan.py
            print(f"parameter {k}={v!r} out of range", file=sys.stderr)
            return 64
    print(payload(argv[0], int(argv[1]), params))
    return 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))
