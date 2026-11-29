"""cgroup v2 readers, used when the agent runs inside a container.

Inside a container psutil reports HOST cpu/memory, so the numbers come from the container's
own cgroup instead (cpu.stat, cpu.max, memory.current, memory.max, memory.stat, io.stat).
"""

from pathlib import Path

CGROUP_ROOT = Path("/sys/fs/cgroup")


def parse_flat_keyed(text: str) -> dict[str, int]:
    """Parse ``key value`` lines (cpu.stat, memory.stat)."""
    out: dict[str, int] = {}
    for line in text.splitlines():
        parts = line.split()
        if len(parts) == 2:
            try:
                out[parts[0]] = int(parts[1])
            except ValueError:
                continue
    return out


def parse_limit(text: str) -> int | None:
    """Parse a single-value limit file: an integer, or ``max`` (= unlimited -> None)."""
    value = text.strip()
    return None if value == "max" else int(value)


def parse_cpu_max(text: str) -> tuple[int | None, int]:
    """Parse cpu.max ``<quota|max> <period>`` -> (quota_usec or None, period_usec)."""
    quota, period = text.split()
    return (None if quota == "max" else int(quota)), int(period)


def parse_io_stat(text: str) -> tuple[int, int]:
    """Sum rbytes / wbytes over all devices in io.stat."""
    rbytes = wbytes = 0
    for line in text.splitlines():
        for field in line.split()[1:]:
            key, _, val = field.partition("=")
            if key == "rbytes":
                rbytes += int(val)
            elif key == "wbytes":
                wbytes += int(val)
    return rbytes, wbytes


class CgroupV2:
    def __init__(self, root: Path = CGROUP_ROOT) -> None:
        self.root = root

    def _read(self, name: str) -> str:
        return (self.root / name).read_text()

    @staticmethod
    def usable(root: Path = CGROUP_ROOT) -> bool:
        """cgroup v2 with the controllers we need visible at our own cgroup root.

        On a real host the root cgroup has no memory.current, so this is False there.
        """
        return all(
            (root / f).exists() for f in ("cgroup.controllers", "cpu.stat", "memory.current")
        )

    def cpu_usage_usec(self) -> int:
        return parse_flat_keyed(self._read("cpu.stat"))["usage_usec"]

    def cpu_limit_cpus(self, fallback_cpus: float) -> float:
        """CPUs the cgroup may use: quota/period, or the fallback (host CPU count) if unlimited."""
        try:
            quota, period = parse_cpu_max(self._read("cpu.max"))
        except FileNotFoundError:
            return fallback_cpus
        return fallback_cpus if quota is None else quota / period

    def memory_limit(self) -> int | None:
        try:
            return parse_limit(self._read("memory.max"))
        except FileNotFoundError:
            return None

    def memory_working_set(self) -> int:
        """memory.current minus inactive page cache (what ``docker stats`` reports)."""
        current = int(self._read("memory.current"))
        try:
            inactive = parse_flat_keyed(self._read("memory.stat")).get("inactive_file", 0)
        except FileNotFoundError:
            inactive = 0
        return max(current - inactive, 0)

    def swap(self) -> tuple[int, int] | None:
        """(used, limit) if a numeric swap limit exists, else None."""
        try:
            limit = parse_limit(self._read("memory.swap.max"))
            used = int(self._read("memory.swap.current"))
        except FileNotFoundError:
            return None
        return None if limit is None else (used, limit)

    def io_bytes(self) -> tuple[int, int] | None:
        try:
            return parse_io_stat(self._read("io.stat"))
        except FileNotFoundError:
            return None
