"""LIMIT: this reproduces the race with the host's `bash -c` (execs the last command like the
testbed's BusyBox 1.37 ash), not with Alpine itself; the in-container proof is
scripts/smoke_disk_holder.py (run between experiment runs, not in CI).

The `disk` fault must stay visible to `pgrep -f <MARK>` (the injector verifies it that way).

Regression: the fill is instant and the shell exec()s the LAST command of `sh -c`
(BusyBox ash, bash -c), so a `# MARK` comment vanished from the command line before the
verification looked: every web_disk_full injection was rejected with "injected disk process is
not running". The marker must be a real argv element of the long-lived process."""

import os
import shlex
import shutil
import subprocess
import sys
import time
from pathlib import Path

import pytest

from app.experiments import infra
from app.experiments.injector import DISK_FILL

# the previous script: marker only in a trailing comment
LEGACY = "dd count=1 if=/dev/zero of={dir}/aegis-fault.log 2>/dev/null; sleep {secs} # {mark}"


def marker_visible(mark: str) -> bool:
    """What `pgrep -f` sees: a process other than us whose command line contains the marker."""
    for pid in os.listdir("/proc"):
        if pid.isdigit() and int(pid) != os.getpid():
            try:
                cmd = Path(f"/proc/{pid}/cmdline").read_bytes()
            except OSError:
                continue
            if mark.encode() in cmd and b"pgrep" not in cmd:
                return True
    return False


def run_after_fill(bash: str, script: str) -> subprocess.Popen[bytes]:
    return subprocess.Popen([bash, "-c", script])


def test_race_marker_survives_a_shell_that_execs_the_last_command(tmp_path: Path) -> None:
    bash = shutil.which("bash")  # `bash -c` execs the last simple command, like BusyBox ash
    if bash is None or not sys.platform.startswith("linux"):
        pytest.skip("needs bash + /proc")
    mark = f"{infra.MARK}-test-{os.getpid()}"

    # 1. the old script loses its marker once the (instant) fill is done => the race is real
    old = run_after_fill(bash, LEGACY.format(dir=tmp_path, secs=6, mark=mark))
    try:
        time.sleep(1.0)  # fill long finished, verification happens "late"
        legacy_visible = marker_visible(mark)
    finally:
        old.kill()
        old.wait()
    if legacy_visible:
        pytest.skip(
            "this shell does not exec the last command; race not reproducible here"
        )  # documented limit

    # 2. the fixed script keeps it
    script = DISK_FILL.format(
        dir=tmp_path, secs=6, mark=mark, py=shlex.quote(sys.executable)
    ).replace("dd if=", "dd count=1 if=")
    new = run_after_fill(bash, script)
    try:
        time.sleep(1.0)
        assert (tmp_path / "aegis-fault.log").exists()
        assert marker_visible(mark), "marker lost after the fill finished (exec race)"
    finally:
        new.kill()
        new.wait()
        subprocess.run(["pkill", "-f", mark], check=False)


def test_disk_fill_marker_is_an_argv_element_not_a_comment() -> None:
    assert "#" not in DISK_FILL.replace("'+%Y-%m-%d", "")  # no comment-only marker
    assert DISK_FILL.rstrip().endswith("{secs} {mark}")
