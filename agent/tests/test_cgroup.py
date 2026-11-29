from pathlib import Path

import pytest

from aegis_agent.cgroup import (
    CgroupV2,
    parse_cpu_max,
    parse_flat_keyed,
    parse_io_stat,
    parse_limit,
)
from aegis_agent.collector import Collector, choose_source
from aegis_agent.config import Config

# Verbatim formats of cgroup v2 files as served by the kernel.
CPU_STAT = """usage_usec 4821337
user_usec 3201000
system_usec 1620337
nice_usec 0
nr_periods 812
nr_throttled 37
throttled_usec 1450221
nr_bursts 0
burst_usec 0
"""
MEMORY_STAT = """anon 41934848
file 67108864
kernel 1179648
kernel_stack 98304
pagetables 262144
sock 0
shmem 0
file_mapped 12582912
file_dirty 0
inactive_anon 0
active_anon 41930752
inactive_file 52428800
active_file 14680064
unevictable 0
"""
IO_STAT = """259:0 rbytes=1048576 wbytes=2097152 rios=40 wios=77 dbytes=0 dios=0
8:16 rbytes=512 wbytes=1024 rios=1 wios=2 dbytes=0 dios=0
"""


def test_parse_flat_keyed() -> None:
    cpu = parse_flat_keyed(CPU_STAT)
    assert cpu["usage_usec"] == 4821337
    assert cpu["nr_throttled"] == 37
    assert parse_flat_keyed(MEMORY_STAT)["inactive_file"] == 52428800


def test_parse_limits_and_cpu_max() -> None:
    assert parse_limit("268435456\n") == 268435456
    assert parse_limit("max\n") is None
    assert parse_cpu_max("50000 100000\n") == (50000, 100000)
    assert parse_cpu_max("max 100000\n") == (None, 100000)


def test_parse_io_stat_sums_devices() -> None:
    assert parse_io_stat(IO_STAT) == (1048576 + 512, 2097152 + 1024)
    assert parse_io_stat("") == (0, 0)


def make_cgroup(root: Path, usage_usec: int, current: int = 100 * 2**20) -> CgroupV2:
    (root / "cgroup.controllers").write_text("cpu memory io pids\n")
    (root / "cpu.stat").write_text(CPU_STAT.replace("4821337", str(usage_usec)))
    (root / "cpu.max").write_text("50000 100000\n")  # 0.5 CPU
    (root / "memory.current").write_text(f"{current}\n")
    (root / "memory.max").write_text(f"{256 * 2**20}\n")
    (root / "memory.stat").write_text(MEMORY_STAT.replace("52428800", str(20 * 2**20)))
    (root / "memory.swap.max").write_text(f"{256 * 2**20}\n")
    (root / "memory.swap.current").write_text(f"{64 * 2**20}\n")
    return CgroupV2(root)


def test_collector_cpu_and_memory_from_cgroup(tmp_path: Path) -> None:
    cg = make_cgroup(tmp_path, usage_usec=1_000_000)
    clock = {"t": 100.0}
    c = Collector(
        Config("http://x", "web-01", "t"),
        cgroup=cg,
        monotonic=lambda: clock["t"],
    )
    first = {s.metric: s for s in c.collect()}
    assert "cpu.percent" not in first  # needs two readings
    assert "cpu.load1" not in first  # host-wide value, never reported from a container

    # 1 s later the cgroup consumed 250 ms of CPU; quota is 0.5 CPU -> 50 %
    (tmp_path / "cpu.stat").write_text(CPU_STAT.replace("4821337", "1250000"))
    clock["t"] = 101.0
    second = {s.metric: s for s in c.collect()}
    assert second["cpu.percent"].value == pytest.approx(50.0)
    # working set = 100 MiB - 20 MiB inactive file = 80 MiB of 256 MiB
    assert second["mem.percent"].value == pytest.approx(80 / 256 * 100)
    assert second["mem.available_bytes"].value == 176 * 2**20
    assert second["swap.percent"].value == pytest.approx(25.0)


def test_cpu_clamped_and_unlimited_uses_cpu_count(tmp_path: Path) -> None:
    cg = make_cgroup(tmp_path, usage_usec=0)
    (tmp_path / "cpu.max").write_text("max 100000\n")
    assert cg.cpu_limit_cpus(fallback_cpus=4) == 4
    (tmp_path / "cpu.max").write_text("50000 100000\n")
    clock = {"t": 0.0}
    c = Collector(Config("http://x", "h", "t"), cgroup=cg, monotonic=lambda: clock["t"])
    c.collect()
    (tmp_path / "cpu.stat").write_text(CPU_STAT.replace("4821337", "9000000"))
    clock["t"] = 1.0
    cpu = next(s for s in c.collect() if s.metric == "cpu.percent")
    assert cpu.value == 100.0  # 9 s of CPU in 1 s on a 0.5 CPU quota: clamped, not 1800 %


def test_unlimited_memory_falls_back_to_host_total_and_swap_skipped(tmp_path: Path) -> None:
    cg = make_cgroup(tmp_path, usage_usec=0)
    (tmp_path / "memory.max").write_text("max\n")
    (tmp_path / "memory.swap.max").write_text("max\n")
    c = Collector(Config("http://x", "h", "t"), cgroup=cg)
    metrics = {s.metric for s in c.collect()}
    assert "mem.percent" in metrics
    assert "swap.percent" not in metrics  # cannot compute a percentage without a limit


def test_cgroup_usable_detection(tmp_path: Path) -> None:
    assert not CgroupV2.usable(tmp_path)
    make_cgroup(tmp_path, 1)
    assert CgroupV2.usable(tmp_path)
    (tmp_path / "memory.current").unlink()  # what the root cgroup of a real host looks like
    assert not CgroupV2.usable(tmp_path)


@pytest.mark.parametrize(
    ("configured", "container", "ok", "expected"),
    [
        ("auto", "docker", True, "cgroup"),
        ("auto", "docker", False, "psutil"),
        ("auto", None, True, "psutil"),
        ("psutil", "docker", True, "psutil"),
        ("cgroup", None, True, "cgroup"),
    ],
)
def test_choose_source(configured: str, container: str | None, ok: bool, expected: str) -> None:
    source, reason = choose_source(configured, container, ok)
    assert source == expected
    assert reason


def test_choose_source_cgroup_forced_but_unavailable() -> None:
    with pytest.raises(RuntimeError):
        choose_source("cgroup", "docker", False)
