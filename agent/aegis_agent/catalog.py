"""Metric names the agent emits. Must stay identical to the backend catalog
(backend/app/core/metric_catalog.py); a backend test enforces this."""

METRIC_NAMES = (
    "cpu.percent",
    "cpu.load1",
    "mem.percent",
    "mem.available_bytes",
    "swap.percent",
    "disk.used_percent",
    "disk.read_bps",
    "disk.write_bps",
    "net.rx_bps",
    "net.tx_bps",
    "proc.count",
    "service.up",
)
