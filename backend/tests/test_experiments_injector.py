"""The `disk` fault must stay visible to `pgrep -f <MARK>` (the injector verifies it that way).
Regression: BusyBox ash execs the last command of `sh -c`, which erased the `# MARK` comment, so
every web_disk_full injection was rejected with "injected disk process is not running"."""

import os
import shutil
import subprocess
import time
from pathlib import Path

import pytest

from app.experiments import infra
from app.experiments.injector import DISK_FILL


def test_disk_fill_process_keeps_its_marker(tmp_path: Path) -> None:
    busybox = shutil.which("busybox")  # the testbed's shell (Alpine); dash does not exec-optimise
    if busybox is None:
        pytest.skip("busybox not installed")
    # same script, but a tiny file in tmp_path instead of filling /data
    script = DISK_FILL.format(dir=tmp_path, secs=5, mark=infra.MARK).replace(
        "dd if=/dev/zero", "dd count=1 if=/dev/zero"
    )
    proc = subprocess.Popen([busybox, "sh", "-c", script])
    try:
        deadline = time.monotonic() + 4
        found = False
        while time.monotonic() < deadline and not found:
            for pid in os.listdir("/proc"):
                if pid.isdigit() and int(pid) != os.getpid():
                    try:
                        cmd = Path(f"/proc/{pid}/cmdline").read_bytes()
                    except OSError:
                        continue
                    if infra.MARK.encode() in cmd and b"sleep" in cmd:
                        found = True
            time.sleep(0.1)
        assert found, "no process carries the marker while the disk fault is held"
        assert (tmp_path / "aegis-fault.log").exists()
    finally:
        proc.kill()
        proc.wait()


def test_disk_fill_script_is_not_exec_optimised() -> None:
    body = DISK_FILL.split("#")[0].rstrip()
    assert body.endswith("; :"), "last command must not be an external program"


@pytest.mark.parametrize("secs", [30, 600])
def test_disk_fill_formats(secs: int) -> None:
    assert f"sleep {secs}" in DISK_FILL.format(dir="/data", secs=secs, mark=infra.MARK)
