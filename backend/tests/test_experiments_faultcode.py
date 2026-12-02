"""Held-out fault payloads (faultcode.py): they are REALLY executed here (short runs, host python)
and their effect is measured; the in-container proof is the smoke run in docs/experiments.md."""

import ast
import socket
import subprocess
import sys
import threading
import time
from pathlib import Path

import pytest

from app.experiments import faultcode, infra, injector
from app.experiments.plan import PlanError, load_plan, plan_from_text

HOLDOUT = Path(__file__).resolve().parents[2] / "experiments" / "plans" / "holdout.yml"

# memory payloads read the cgroup files: feed them a fake 200 MB limit (the HOST cgroup is not ours)
FAKE_CGROUP = """
_real_open = open
def open(path, *a, **k):
    import io
    fake = {'/sys/fs/cgroup/memory.max': '209715200', '/sys/fs/cgroup/memory.current': '0'}
    return io.StringIO(fake[path]) if path in fake else _real_open(path, *a, **k)
"""


def run_payload(code: str, prelude: str = "") -> subprocess.Popen[str]:
    return subprocess.Popen(
        [sys.executable, "-c", prelude + code], text=True, stderr=subprocess.PIPE
    )


def rss_mb(pid: int) -> float:
    for line in Path(f"/proc/{pid}/status").read_text().splitlines():
        if line.startswith("VmRSS:"):
            return int(line.split()[1]) / 1024
    return 0.0


def sample_rss(p: subprocess.Popen[str], every: float = 0.2) -> list[float]:
    out: list[float] = []
    while p.poll() is None:
        try:
            out.append(rss_mb(p.pid))
        except OSError:
            break
        time.sleep(every)
    return out


@pytest.mark.parametrize("kind", sorted(faultcode.BODIES))
def test_payload_is_valid_python_with_marker_and_parameters(kind: str) -> None:
    code = faultcode.payload(kind, 30)
    ast.parse(code)
    assert code.startswith(f"# {infra.MARK}\n")  # pkill/pgrep -f marker, as for every fault
    assert '"secs": 30' in code
    with pytest.raises(ValueError):
        faultcode.payload("nope", 1)


def test_defaults_are_the_allowed_parameters_of_the_plan() -> None:
    from app.experiments.plan import ALLOWED_PARAMS

    for kind, d in faultcode.DEFAULTS.items():
        assert ALLOWED_PARAMS[kind] == set(d)
        assert injector.DEFAULTS[kind] == d


def test_cli_prints_payload_and_rejects_unknown_parameters(
    capsys: pytest.CaptureFixture[str],
) -> None:
    assert faultcode.main(["cpu-mem", "10", "cpu_percent=25"]) == 0
    assert '"cpu_percent": 25.0' in capsys.readouterr().out
    assert faultcode.main(["cpu-mem", "10", "bogus=1"]) == 64
    assert faultcode.main(["stop-service", "10"]) == 64
    assert faultcode.main(["cpu-mem"]) == 64


def cpu_seconds(pid: int) -> float:
    fields = Path(f"/proc/{pid}/stat").read_text().rsplit(")", 1)[1].split()
    return (int(fields[11]) + int(fields[12])) / __import__("os").sysconf("SC_CLK_TCK")


def test_cpu_mem_raises_cpu_and_memory_together_then_stops() -> None:
    code = faultcode.payload(
        "cpu-mem", 6, {"cpu_percent": 40, "mem_percent": 50, "ramp_seconds": 5}
    )
    t0 = time.monotonic()
    p = run_payload(code, FAKE_CGROUP)
    rss, cpu = [], 0.0
    while p.poll() is None:
        try:
            rss.append(rss_mb(p.pid))
            cpu = cpu_seconds(p.pid)
        except OSError:
            break
        time.sleep(0.2)
    p.wait()
    assert p.returncode == 0, p.stderr and p.stderr.read()
    assert 5.5 < time.monotonic() - t0 < 9  # self-limiting
    assert max(rss) > 70  # ~100 MB asked for (50 % of the fake 200 MB limit)
    assert cpu > 6 * 0.2 * 0.7  # duty = 40 % of 0.5 core = 0.2 core for 6 s => ~1.2 s (-30 %)


def test_mem_sawtooth_rises_and_is_released_repeatedly() -> None:
    code = faultcode.payload("mem-sawtooth", 13, {"high_percent": 50, "period_seconds": 4})
    p = run_payload(code, FAKE_CGROUP)
    rss = sample_rss(p, every=0.1)
    assert p.returncode == 0, p.stderr and p.stderr.read()
    base = rss[1]  # interpreter after start-up, before the first leak step
    peaks = [i for i in range(1, len(rss) - 1) if rss[i] > base + 60 and rss[i] >= rss[i - 1]]
    assert max(rss) > base + 70  # ~100 MB leak
    # at least 3 cycles: count "falls back to near the baseline after having been high"
    falls, high = 0, False
    for v in rss:
        if v > base + 50:
            high = True
        elif high and v < base + 20:
            falls += 1
            high = False
    assert peaks and falls >= 2, (base, falls, [round(x) for x in rss])


def test_disk_io_moves_bytes_at_the_target_rate_and_cleans_its_file(tmp_path: Path) -> None:
    code = faultcode.payload("disk-io", 4, {"target_mbps": 8, "file_mb": 8})
    code = code.replace(faultcode.IO_FILE, str(tmp_path / "io.bin"))
    t0 = time.monotonic()
    p = run_payload(code)
    sizes = []
    while p.poll() is None:
        f = tmp_path / "io.bin"
        sizes.append(f.stat().st_size if f.exists() else 0)
        time.sleep(0.2)
    assert p.returncode == 0, p.stderr and p.stderr.read()
    assert max(sizes) <= 8 * 1024 * 1024  # bounded: the disk is not filled
    assert not (tmp_path / "io.bin").exists()  # removed at the end
    # a 4 s run at 8 MB/s: ~4 cycles of (8 MiB write + 8 MiB read) => bounded below by pacing
    assert 3.5 < time.monotonic() - t0 < 7


def test_net_burst_sends_about_the_target_rate_and_nothing_else() -> None:
    rx = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
    rx.bind(("127.0.0.1", 0))
    rx.settimeout(0.3)
    port = rx.getsockname()[1]
    got = [0]
    stop = threading.Event()

    def sink() -> None:
        while not stop.is_set():
            try:
                got[0] += len(rx.recv(65535))
            except TimeoutError:
                pass

    th = threading.Thread(target=sink)
    th.start()
    code = faultcode.payload("net-burst", 3, {"target_mbps": 2})
    code = code.replace("socket.gethostbyname('loadgen'), 9", f"'127.0.0.1', {port}")
    assert "127.0.0.1" in code
    p = run_payload(code)
    p.wait()
    time.sleep(0.5)
    stop.set()
    th.join()
    rx.close()
    assert p.returncode == 0, p.stderr and p.stderr.read()
    assert 0.6 * 6e6 < got[0] < 1.3 * 6e6  # 2 MB/s x 3 s (UDP loss on loopback is possible)


def test_holdout_plan_is_valid_and_has_the_intended_scenarios() -> None:
    plan, _, sha = load_plan(HOLDOUT)
    assert plan.name == "holdout" and len(sha) == 64
    by = {s.key: s for s in plan.scenarios}
    assert {s.kind for s in plan.scenarios} == {
        "cpu-mem", "disk-io", "net-burst", "mem-sawtooth", "disk-trend", "none"
    }  # fmt: skip
    # two linear disk-fill rates to ~95 % over 25-40 min
    fills = [s for s in plan.scenarios if s.kind == "disk-trend"]
    assert sorted(s.duration_seconds for s in fills) == [1500, 2400]
    assert all(s.params["target_percent"] == 95 for s in fills)
    # negatives: normal load + a benign level shift (profile override)
    assert by["neg_normal_web"].profile is None and by["neg_level_shift"].profile == "busy"
    assert {s.key for s in plan.scenarios if s.kind == "none"} == {
        "neg_normal_web",
        "neg_level_shift",
    }
    # the multivariate fault stays below the static thresholds (90 %): base + added
    cm = by["web_cpu_mem"].params
    assert cm["mem_percent"] < 90 and cm["cpu_percent"] < 50


@pytest.mark.parametrize(
    "bad",
    [
        "kind: cpu-mem, params: {cpu_percent: 120}",
        "kind: cpu-mem, params: {target_mbps: 5}",  # belongs to another kind
        "kind: disk-io, params: {target_mbps: 0}",
        "kind: net-burst, params: {target_mbps: 5000}",
        "kind: mem-sawtooth, params: {high_percent: 100}",
    ],
)
def test_new_kinds_reject_bad_parameters(bad: str) -> None:
    text = f"name: x\nscenarios:\n  - {{key: a, node: web-01, duration_seconds: 5, {bad}}}\n"
    with pytest.raises(PlanError):
        plan_from_text(text)
