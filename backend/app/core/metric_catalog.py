"""Catalog of metrics the ingestion API accepts. Unknown names are rejected with 422.

The agent has its own copy of the names (agent/aegis_agent/catalog.py); a backend test
asserts both lists are identical.
"""

from dataclasses import dataclass


@dataclass(frozen=True, slots=True)
class MetricDef:
    name: str
    unit: str
    description: str


_DEFS = [
    MetricDef(
        "cpu.percent", "%", "CPU usage (host, or share of the cgroup CPU quota in a container)"
    ),
    MetricDef("cpu.load1", "load", "1-minute load average (host only; not reported in containers)"),
    MetricDef("mem.percent", "%", "Memory in use (host, or cgroup working set / memory.max)"),
    MetricDef("mem.available_bytes", "bytes", "Memory still available"),
    MetricDef("swap.percent", "%", "Swap in use"),
    MetricDef("disk.used_percent", "%", "Filesystem usage; label = mount point"),
    MetricDef("disk.read_bps", "bytes/s", "Disk read throughput"),
    MetricDef("disk.write_bps", "bytes/s", "Disk write throughput"),
    MetricDef("net.rx_bps", "bytes/s", "Network receive throughput; label = interface"),
    MetricDef("net.tx_bps", "bytes/s", "Network transmit throughput; label = interface"),
    MetricDef("proc.count", "count", "Number of processes"),
    MetricDef("service.up", "bool", "1 if the monitored service is up, else 0; label = service"),
]

METRIC_CATALOG: dict[str, MetricDef] = {m.name: m for m in _DEFS}
