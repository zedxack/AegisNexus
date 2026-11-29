import os
import socket
from dataclasses import dataclass

import psutil


@dataclass(frozen=True)
class ServiceCheck:
    name: str
    type: str  # "process" | "tcp"
    process: str | None = None
    host: str = "127.0.0.1"
    port: int | None = None


def check_process(name: str) -> bool:
    for proc in psutil.process_iter(["name", "cmdline", "status"]):
        info = proc.info
        if info["status"] == psutil.STATUS_ZOMBIE:  # dead, only waiting to be reaped
            continue
        if info["name"] == name:
            return True
        cmdline = info["cmdline"]
        if cmdline and os.path.basename(cmdline[0]) == name:
            return True
    return False


def check_tcp(host: str, port: int, timeout: float = 2.0) -> bool:
    try:
        with socket.create_connection((host, port), timeout=timeout):
            return True
    except OSError:
        return False


def run_check(check: ServiceCheck) -> bool:
    if check.type == "process":
        return check_process(check.process or check.name)
    if check.type == "tcp":
        assert check.port is not None
        return check_tcp(check.host, check.port)
    raise ValueError(f"unknown service check type {check.type!r}")
