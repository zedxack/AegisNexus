import logging
import os
import time
from collections.abc import Callable, Iterator
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path

import psutil

from aegis_agent.cgroup import CGROUP_ROOT, CgroupV2
from aegis_agent.config import Config
from aegis_agent.rates import RateTracker
from aegis_agent.services import run_check

log = logging.getLogger("aegis_agent.collector")

REAL_FS = {
    "ext2", "ext3", "ext4", "xfs", "btrfs", "zfs", "f2fs", "vfat", "exfat", "ntfs", "ntfs3",
    "fuseblk", "overlay",
}  # fmt: skip


@dataclass(frozen=True)
class Sample:
    ts: datetime
    metric: str
    label: str
    value: float

    def to_json(self) -> dict[str, object]:
        return {
            "ts": self.ts.isoformat(),
            "metric": self.metric,
            "label": self.label,
            "value": self.value,
        }


def detect_container() -> str | None:
    if Path("/.dockerenv").exists():
        return "docker"
    if Path("/run/.containerenv").exists():
        return "podman"
    try:
        text = Path("/proc/1/cgroup").read_text()
    except OSError:
        return None
    for marker in ("docker", "kubepods", "containerd", "libpod"):
        if marker in text:
            return marker
    return None


def choose_source(configured: str, container: str | None, cgroup_ok: bool) -> tuple[str, str]:
    """Return (source, reason) where source is 'cgroup' or 'psutil'."""
    if configured == "psutil":
        return "psutil", "metric_source=psutil in config"
    if configured == "cgroup":
        if not cgroup_ok:
            raise RuntimeError("metric_source=cgroup but cgroup v2 is not usable here")
        return "cgroup", "metric_source=cgroup in config"
    if container and cgroup_ok:
        return "cgroup", f"container detected ({container}) with cgroup v2"
    if container:
        return "psutil", f"container detected ({container}) but cgroup v2 unavailable: HOST values!"
    return "psutil", "no container detected (real host)"


class Collector:
    def __init__(
        self,
        cfg: Config,
        cgroup: CgroupV2 | None = None,
        monotonic: Callable[[], float] = time.monotonic,
    ) -> None:
        self.cfg = cfg
        self.cgroup = cgroup
        self._mono = monotonic
        self._rates = RateTracker()
        self._cpu_prev: tuple[float, int] | None = None
        self._host_cpus = psutil.cpu_count() or 1
        psutil.cpu_percent(interval=None)  # prime psutil's internal baseline

    @property
    def source(self) -> str:
        return "cgroup" if self.cgroup else "psutil"

    def collect(self) -> list[Sample]:
        """One sample set. A failing collector is logged and skipped, never fatal."""
        now = datetime.now(UTC)
        mono = self._mono()
        out: list[Sample] = []
        parts = [
            ("cpu", self._cpu),
            ("memory", self._memory),
            ("disk-usage", self._disk_usage),
            ("disk-io", self._disk_io),
            ("network", self._network),
            ("processes", self._procs),
            ("services", self._services),
        ]
        for name, fn in parts:
            try:
                for metric, label, value in fn(mono):
                    out.append(Sample(now, metric, label, float(value)))
            except Exception:
                log.exception("collector %s failed; skipping it this round", name)
        return out

    # --- each collector yields (metric, label, value) -------------------------------------

    def _cpu(self, mono: float) -> Iterator[tuple[str, str, float]]:
        if self.cgroup is None:
            yield "cpu.percent", "", psutil.cpu_percent(interval=None)
            yield "cpu.load1", "", os.getloadavg()[0]
            return
        usage = self.cgroup.cpu_usage_usec()
        prev, self._cpu_prev = self._cpu_prev, (mono, usage)
        if prev is None:
            return
        wall_usec = (mono - prev[0]) * 1e6
        if wall_usec <= 0 or usage < prev[1]:
            return
        cpus = self.cgroup.cpu_limit_cpus(self._host_cpus)
        pct = (usage - prev[1]) / (wall_usec * cpus) * 100
        yield "cpu.percent", "", min(max(pct, 0.0), 100.0)
        # cpu.load1 is host-wide inside a container, so it is deliberately not reported.

    def _memory(self, mono: float) -> Iterator[tuple[str, str, float]]:
        if self.cgroup is None:
            vm = psutil.virtual_memory()
            yield "mem.percent", "", vm.percent
            yield "mem.available_bytes", "", vm.available
            yield "swap.percent", "", psutil.swap_memory().percent
            return
        used = self.cgroup.memory_working_set()
        limit = self.cgroup.memory_limit() or psutil.virtual_memory().total
        yield "mem.percent", "", min(used / limit * 100, 100.0)
        yield "mem.available_bytes", "", max(limit - used, 0)
        swap = self.cgroup.swap()
        if swap is not None and swap[1] > 0:
            yield "swap.percent", "", min(swap[0] / swap[1] * 100, 100.0)

    def _disk_usage(self, mono: float) -> Iterator[tuple[str, str, float]]:
        seen: set[str] = set()
        for part in psutil.disk_partitions(all=True):
            mp = part.mountpoint
            if part.fstype not in REAL_FS or mp in seen or not os.path.isdir(mp):
                continue
            if mp.startswith(("/proc", "/sys", "/dev", "/run/docker", "/var/lib/docker")):
                continue
            seen.add(mp)
            yield "disk.used_percent", mp, psutil.disk_usage(mp).percent
        for mp in self.cfg.extra_disk_mounts:
            if mp not in seen and os.path.isdir(mp):
                seen.add(mp)
                yield "disk.used_percent", mp, psutil.disk_usage(mp).percent

    def _disk_io(self, mono: float) -> Iterator[tuple[str, str, float]]:
        if self.cgroup is not None:
            io = self.cgroup.io_bytes()
            read, write = io if io else (None, None)
        else:
            counters = psutil.disk_io_counters()
            read, write = (counters.read_bytes, counters.write_bytes) if counters else (None, None)
        if read is None or write is None:
            return
        for metric, key, value in (("disk.read_bps", "dr", read), ("disk.write_bps", "dw", write)):
            rate = self._rates.update(key, value, mono)
            if rate is not None:
                yield metric, "", rate

    def _network(self, mono: float) -> Iterator[tuple[str, str, float]]:
        for nic, c in psutil.net_io_counters(pernic=True).items():
            if nic == "lo":
                continue
            for metric, counter in (("net.rx_bps", c.bytes_recv), ("net.tx_bps", c.bytes_sent)):
                rate = self._rates.update(f"{metric}:{nic}", counter, mono)
                if rate is not None:
                    yield metric, nic, rate

    def _procs(self, mono: float) -> Iterator[tuple[str, str, float]]:
        yield "proc.count", "", len(psutil.pids())

    def _services(self, mono: float) -> Iterator[tuple[str, str, float]]:
        for check in self.cfg.services:
            try:
                up = run_check(check)
            except Exception:
                log.exception("service check %s failed", check.name)
                up = False
            yield "service.up", check.name, 1.0 if up else 0.0


def build_collector(cfg: Config, root: Path = CGROUP_ROOT) -> Collector:
    container = detect_container()
    source, reason = choose_source(cfg.metric_source, container, CgroupV2.usable(root))
    log.info("metric source: %s (%s)", source, reason)
    if source == "cgroup":
        cg = CgroupV2(root)
        limit = cg.cpu_limit_cpus(psutil.cpu_count() or 1)
        mem = cg.memory_limit()
        log.info(
            "cgroup limits: cpus=%.2f memory=%s (cpu.load1 not reported in containers)",
            limit,
            f"{mem} bytes" if mem else "unlimited (host total used)",
        )
        return Collector(cfg, cg)
    return Collector(cfg, None)
