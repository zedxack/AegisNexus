"""Typed actions against REAL processes and files in tmp dirs (no mocks).

Safety of the tests themselves: service names are unique per test, and process.kill_top is
confined (ActionContext.process_filter) to processes this test started - the kill logic is
real, but it can never pick a bystander on the developer's machine."""

import asyncio
import contextlib
import json
import os
import signal
import stat
import subprocess
import sys
import time
import uuid
from collections.abc import Iterator
from pathlib import Path
from typing import Any

import psutil
import pytest

from aegis_agent.actions import Command, Executor
from aegis_agent.actions.common import ActionContext, Rejected
from aegis_agent.actions.kill_top import run as kill_top_run
from aegis_agent.config import Config
from aegis_agent.policy import ActionsPolicy, ServiceRestartSpec
from aegis_agent.services import ServiceCheck

ALL_TYPES = frozenset(
    ["diagnostics.collect", "service.restart", "disk.cleanup", "process.kill_top"]
)


def cfg_with(policy: ActionsPolicy, **kw: Any) -> Config:
    return Config("http://unused", "t-01", "tok", actions=policy, **kw)


def cmd(
    type_: str, params: dict[str, Any] | None = None, dry_run: bool = False, timeout: float = 30
) -> Command:
    return Command(uuid.uuid4().hex, type_, params or {}, dry_run, timeout)


async def run(policy: ActionsPolicy, c: Command, **cfg_kw: Any) -> Any:
    return await Executor(cfg_with(policy, **cfg_kw)).execute(c)


def out(result: Any) -> dict[str, Any]:
    return json.loads(result.output)  # type: ignore[no-any-return]


def make_files(d: Path, names: dict[str, int], age_minutes: float) -> None:
    for name, size in names.items():
        f = d / name
        f.write_bytes(b"x" * size)
        t = time.time() - age_minutes * 60
        os.utime(f, (t, t))


@pytest.fixture
def spawned() -> Iterator[list[subprocess.Popen[bytes]]]:
    procs: list[subprocess.Popen[bytes]] = []
    yield procs
    for p in procs:
        if p.poll() is None:
            p.kill()
        p.wait()


# ----------------------------------------------------------------- policy (layer 2)


async def test_everything_is_rejected_without_a_policy() -> None:
    for t in sorted(ALL_TYPES):
        r = await run(ActionsPolicy(), cmd(t))
        assert r.status == "rejected_by_agent" and r.exit_code == 3, t
        assert "not allowed" in (r.error or "")


async def test_unknown_type_is_rejected_even_if_the_backend_asks() -> None:
    r = await run(ActionsPolicy(allowed=ALL_TYPES), cmd("shell.exec", {"cmd": "id"}))
    assert r.status == "rejected_by_agent" and r.output is None


async def test_only_listed_types_run() -> None:
    policy = ActionsPolicy(allowed=frozenset(["diagnostics.collect"]))
    assert (await run(policy, cmd("diagnostics.collect"))).status == "succeeded"
    r = await run(policy, cmd("process.kill_top", {"by": "mem"}))
    assert r.status == "rejected_by_agent"


async def test_undeclared_service_is_rejected_and_nothing_starts() -> None:
    policy = ActionsPolicy(allowed=frozenset(["service.restart"]))
    r = await run(policy, cmd("service.restart", {"service": "sshd"}))
    assert r.status == "rejected_by_agent" and "not declared" in (r.error or "")


async def test_bad_params_are_rejected_with_exit_2() -> None:
    policy = ActionsPolicy(allowed=ALL_TYPES, cleanup_paths=("/tmp",))
    for t, p in [
        ("service.restart", {"service": "x", "extra": 1}),
        ("process.kill_top", {"by": "pid"}),
        ("disk.cleanup", {"path": "/tmp", "older_than_minutes": -5}),
        ("disk.cleanup", {"path": "relative", "older_than_minutes": 1}),
        ("disk.cleanup", {"path": "/tmp", "older_than_minutes": 1, "glob": "a/b"}),
        ("disk.cleanup", {"path": "/tmp", "older_than_minutes": True}),
    ]:
        r = await run(policy, cmd(t, p))
        assert (r.status, r.exit_code) == ("rejected_by_agent", 2), (t, p, r.error)


# ----------------------------------------------------------------- diagnostics


async def test_diagnostics_collect_is_read_only_and_bounded(tmp_path: Path) -> None:
    policy = ActionsPolicy(allowed=frozenset(["diagnostics.collect"]))
    before = sorted(p.name for p in tmp_path.iterdir())
    r = await run(policy, cmd("diagnostics.collect"), extra_disk_mounts=(str(tmp_path),))
    assert r.status == "succeeded" and r.exit_code == 0
    data = out(r)
    assert len(r.output.encode()) <= 8192  # type: ignore[union-attr]
    assert 1 <= len(data["top_cpu"]) <= 5 and 1 <= len(data["top_mem"]) <= 5
    assert {"pid", "name", "cpu_percent", "rss_mb"} <= set(data["top_mem"][0])
    assert "cmdline" not in r.output  # type: ignore[operator]  (may contain secrets)
    assert str(tmp_path) in [d["mount"] for d in data["disks"]]
    assert len(data["load_avg"]) == 3 and data["uptime_seconds"] > 0
    assert sorted(p.name for p in tmp_path.iterdir()) == before


# ----------------------------------------------------------------- disk.cleanup


def cleanup_policy(allowed: Path, **kw: Any) -> ActionsPolicy:
    return ActionsPolicy(allowed=frozenset(["disk.cleanup"]), cleanup_paths=(str(allowed),), **kw)


async def test_cleanup_dry_run_changes_nothing_then_real_run_frees_bytes(tmp_path: Path) -> None:
    make_files(tmp_path, {"old1.log": 1000, "old2.log": 2500, "keep.txt": 10}, age_minutes=120)
    make_files(tmp_path, {"new.log": 700}, age_minutes=1)
    (tmp_path / "subdir.log").mkdir()  # directory matching the glob: never deleted
    params = {"path": str(tmp_path), "older_than_minutes": 60, "glob": "*.log"}
    snapshot = sorted((p.name, p.stat().st_size) for p in tmp_path.iterdir())

    dry = await run(cleanup_policy(tmp_path), cmd("disk.cleanup", params, dry_run=True))
    d = out(dry)
    assert dry.status == "succeeded" and d["dry_run"] is True
    assert d["matched_files"] == 2 and d["matched_bytes"] == 3500
    assert sorted(f["name"] for f in d["files"]) == ["old1.log", "old2.log"]
    assert d["deleted_files"] == 0 and d["freed_bytes"] == 0
    assert d["skipped"]["too_recent"] == 1 and d["skipped"]["directory"] == 1
    assert sorted((p.name, p.stat().st_size) for p in tmp_path.iterdir()) == snapshot

    real = await run(cleanup_policy(tmp_path), cmd("disk.cleanup", params))
    r = out(real)
    assert real.status == "succeeded" and r["deleted_files"] == 2 and r["freed_bytes"] == 3500
    assert sorted(p.name for p in tmp_path.iterdir()) == ["keep.txt", "new.log", "subdir.log"]
    assert (tmp_path / "subdir.log").is_dir()


async def test_cleanup_rejects_dotdot_traversal(tmp_path: Path) -> None:
    allowed, secret = tmp_path / "data", tmp_path / "etc"
    allowed.mkdir()
    secret.mkdir()
    make_files(secret, {"passwd": 50}, age_minutes=999)
    for p in (f"{allowed}/../etc", f"{allowed}/../../{tmp_path.name}/etc"):
        r = await run(
            cleanup_policy(allowed), cmd("disk.cleanup", {"path": p, "older_than_minutes": 0})
        )
        assert r.status == "rejected_by_agent" and "outside" in (r.error or ""), p
    assert (secret / "passwd").exists()


async def test_cleanup_rejects_symlinked_directory_pointing_outside(tmp_path: Path) -> None:
    allowed, outside = tmp_path / "data", tmp_path / "outside"
    allowed.mkdir()
    outside.mkdir()
    make_files(outside, {"precious.db": 99}, age_minutes=999)
    (allowed / "escape").symlink_to(outside)
    r = await run(
        cleanup_policy(allowed),
        cmd("disk.cleanup", {"path": str(allowed / "escape"), "older_than_minutes": 0}),
    )
    assert r.status == "rejected_by_agent" and "outside" in (r.error or "")
    assert (outside / "precious.db").exists()


async def test_cleanup_never_follows_file_symlinks_and_rejects_prefix_siblings(
    tmp_path: Path,
) -> None:
    allowed, outside = tmp_path / "data", tmp_path / "outside"
    allowed.mkdir()
    outside.mkdir()
    make_files(outside, {"target.bin": 500}, age_minutes=999)
    (allowed / "link.log").symlink_to(outside / "target.bin")
    make_files(allowed, {"real.log": 40}, age_minutes=999)
    r = await run(
        cleanup_policy(allowed),
        cmd("disk.cleanup", {"path": str(allowed), "older_than_minutes": 0, "glob": "*.log"}),
    )
    d = out(r)
    assert r.status == "succeeded" and d["deleted_files"] == 1 and d["skipped"]["symlink"] == 1
    assert (allowed / "link.log").is_symlink() and (outside / "target.bin").exists()
    # "/tmp/x/data-evil" must not count as "inside /tmp/x/data"
    sibling = tmp_path / "data-evil"
    sibling.mkdir()
    r2 = await run(
        cleanup_policy(allowed),
        cmd("disk.cleanup", {"path": str(sibling), "older_than_minutes": 0}),
    )
    assert r2.status == "rejected_by_agent"


async def test_cleanup_missing_dir_fails_and_max_files_caps_a_run(tmp_path: Path) -> None:
    r = await run(
        cleanup_policy(tmp_path),
        cmd("disk.cleanup", {"path": str(tmp_path / "nope"), "older_than_minutes": 0}),
    )
    assert r.status == "failed"
    make_files(tmp_path, {f"f{i}.tmp": 10 for i in range(5)}, age_minutes=10)
    capped = await run(
        cleanup_policy(tmp_path, cleanup_max_files=3),
        cmd("disk.cleanup", {"path": str(tmp_path), "older_than_minutes": 0, "glob": "*.tmp"}),
    )
    d = out(capped)
    assert d["deleted_files"] == 3 and d["truncated_by_max_files"] is True
    assert len(list(tmp_path.glob("*.tmp"))) == 2


# ----------------------------------------------------------------- service.restart


def unique_service(tmp_path: Path) -> tuple[str, Path]:
    """A real long-running 'service': a shell script (its process name = the unique file name)."""
    name = f"aegsvc{uuid.uuid4().hex[:6]}"
    exe = tmp_path / name
    exe.write_text("#!/bin/sh\nwhile :; do sleep 1; done\n")
    exe.chmod(0o755)
    return name, exe


def pids_named(name: str) -> list[int]:
    return [p.pid for p in psutil.process_iter(["name"]) if p.info["name"] == name]


@pytest.fixture
def svc(tmp_path: Path) -> Iterator[tuple[str, Path, ActionsPolicy]]:
    name, exe = unique_service(tmp_path)
    spec = ServiceRestartSpec(
        name="demo", method="exec", process=name, start=(str(exe),),
        stop_grace_seconds=3, verify=("demo-proc",), verify_timeout_seconds=5,
    )  # fmt: skip
    policy = ActionsPolicy(allowed=frozenset(["service.restart"]), restart_services={"demo": spec})
    yield name, exe, policy
    for pid in pids_named(name):
        with contextlib.suppress(psutil.NoSuchProcess):
            psutil.Process(pid).kill()


def svc_cfg(name: str) -> dict[str, Any]:
    return {"services": (ServiceCheck("demo-proc", "process", process=name),)}


async def test_restart_dry_run_changes_nothing_real_run_replaces_the_process(
    svc: tuple[str, Path, ActionsPolicy], spawned: list[subprocess.Popen[bytes]]
) -> None:
    name, exe, policy = svc
    old = subprocess.Popen([str(exe)])
    spawned.append(old)
    await asyncio.sleep(0.2)
    assert pids_named(name) == [old.pid]

    dry = await run(
        policy, cmd("service.restart", {"service": "demo"}, dry_run=True), **svc_cfg(name)
    )
    d = out(dry)
    assert dry.status == "succeeded" and d["dry_run"] is True
    assert d["would_stop_pids"] == [old.pid] and d["would_start"] == [str(exe)]
    assert pids_named(name) == [old.pid] and old.poll() is None  # untouched

    real = await run(policy, cmd("service.restart", {"service": "demo"}), **svc_cfg(name))
    r = out(real)
    assert real.status == "succeeded" and real.exit_code == 0, real.error
    assert r["post_check"] == {"checks": ["demo-proc"], "failing": []}
    assert old.wait(timeout=5) == -signal.SIGTERM
    new = pids_named(name)
    assert len(new) == 1 and new[0] != old.pid and new[0] == r["started_pid"]


async def test_restart_starts_a_service_that_is_not_running(
    svc: tuple[str, Path, ActionsPolicy],
) -> None:
    name, _, policy = svc
    assert pids_named(name) == []
    r = await run(policy, cmd("service.restart", {"service": "demo"}), **svc_cfg(name))
    assert r.status == "succeeded" and out(r)["stop"]["was_running"] is False
    assert len(pids_named(name)) == 1


async def test_restart_escalates_to_sigkill_and_reports_failed_start(
    tmp_path: Path, spawned: list[subprocess.Popen[bytes]]
) -> None:
    name = f"aegsvc{uuid.uuid4().hex[:6]}"
    wrapper = tmp_path / name  # a "service" that ignores SIGTERM
    wrapper.write_text("#!/bin/sh\ntrap '' TERM\nwhile :; do sleep 1; done\n")
    wrapper.chmod(wrapper.stat().st_mode | stat.S_IXUSR)
    victim = subprocess.Popen([str(wrapper)])
    spawned.append(victim)
    await asyncio.sleep(0.3)
    spec = ServiceRestartSpec(
        name="demo", method="exec", process=name, start=("/bin/false",),
        stop_grace_seconds=0.5, verify=("demo-proc",), verify_timeout_seconds=1,
    )  # fmt: skip
    policy = ActionsPolicy(allowed=frozenset(["service.restart"]), restart_services={"demo": spec})
    r = await run(policy, cmd("service.restart", {"service": "demo"}), **svc_cfg(name))
    assert victim.wait(timeout=5) == -signal.SIGKILL  # TERM ignored -> KILL after the grace
    assert r.status == "failed" and r.exit_code == 1
    assert "right away" in (r.error or "")  # /bin/false exits immediately


async def test_restart_child_does_not_inherit_the_agent_token(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("AGENT_TOKEN", "super-secret-token")
    monkeypatch.setenv("HARMLESS", "visible")
    envfile = tmp_path / "env.txt"
    script = tmp_path / "start.sh"
    script.write_text(f"#!/bin/sh\nenv > {envfile}\nsleep 1\n")
    script.chmod(0o755)
    spec = ServiceRestartSpec(
        name="demo", method="exec", process=f"nobody{uuid.uuid4().hex[:6]}", start=(str(script),),
        verify=(),
    )  # fmt: skip
    policy = ActionsPolicy(allowed=frozenset(["service.restart"]), restart_services={"demo": spec})
    r = await run(policy, cmd("service.restart", {"service": "demo"}))
    assert r.status == "succeeded"
    await asyncio.sleep(0.3)
    text = envfile.read_text()
    assert "HARMLESS=visible" in text and "super-secret-token" not in text


def stub_systemctl(tmp_path: Path, body: str) -> Path:
    path = tmp_path / "systemctl"
    path.write_text(f"#!/bin/sh\n{body}\n")
    path.chmod(0o755)
    return path


def systemd_policy(stub: Path, **spec_kw: Any) -> ActionsPolicy:
    spec = ServiceRestartSpec(name="demo", method="systemd", unit="demo.service", **spec_kw)
    return ActionsPolicy(
        allowed=frozenset(["service.restart"]),
        restart_services={"demo": spec},
        systemctl_path=str(stub),
    )


async def test_systemd_method_runs_systemctl_with_an_argv_list_not_a_shell(tmp_path: Path) -> None:
    argv_file = tmp_path / "argv.txt"
    stub = stub_systemctl(tmp_path, f'printf "%s\\n" "$@" > {argv_file}')
    policy = systemd_policy(stub)
    dry = await run(policy, cmd("service.restart", {"service": "demo"}, dry_run=True))
    assert out(dry)["would_run"] == [str(stub), "restart", "--", "demo.service"]
    assert not argv_file.exists()  # dry-run executed nothing
    r = await run(policy, cmd("service.restart", {"service": "demo"}))
    assert r.status == "succeeded"
    assert argv_file.read_text().split() == ["restart", "--", "demo.service"]


async def test_systemd_failure_is_reported(tmp_path: Path) -> None:
    stub = stub_systemctl(tmp_path, 'echo "Unit demo.service not found." >&2; exit 5')
    r = await run(systemd_policy(stub), cmd("service.restart", {"service": "demo"}))
    assert (
        r.status == "failed"
        and "exited with 5" in (r.error or "")
        and "not found" in (r.error or "")
    )


async def test_timeout_kills_the_whole_process_group(tmp_path: Path) -> None:
    pidfile = tmp_path / "pids.txt"
    # the stub forks a background grandchild AND blocks itself: both must die on timeout
    stub = stub_systemctl(tmp_path, f"sleep 300 &\necho $$ $! > {pidfile}\nsleep 300")
    t0 = time.monotonic()
    r = await run(
        systemd_policy(stub, verify_timeout_seconds=1),
        cmd("service.restart", {"service": "demo"}, timeout=1.5),
    )
    assert time.monotonic() - t0 < 5
    assert r.status == "failed" and r.exit_code == 124 and "timeout" in (r.error or "")
    parent, child = map(int, pidfile.read_text().split())
    await asyncio.sleep(0.3)
    for pid in (parent, child):
        assert not psutil.pid_exists(pid) or psutil.Process(pid).status() == psutil.STATUS_ZOMBIE, (
            pid
        )


async def test_policy_timeout_caps_the_backend_timeout(tmp_path: Path) -> None:
    stub = stub_systemctl(tmp_path, "sleep 30")
    policy = systemd_policy(stub)
    capped = ActionsPolicy(
        allowed=policy.allowed, restart_services=policy.restart_services,
        systemctl_path=policy.systemctl_path, timeout_seconds={"service.restart": 1.0},
    )  # fmt: skip
    t0 = time.monotonic()
    r = await run(capped, cmd("service.restart", {"service": "demo"}, timeout=3600))
    assert time.monotonic() - t0 < 6 and r.exit_code == 124


# ----------------------------------------------------------------- process.kill_top


BURN = "import time\nwhile True:\n    pass\n"
BURN_IGNORING_TERM = (
    "import signal\nsignal.signal(signal.SIGTERM, signal.SIG_IGN)\nwhile True:\n    pass\n"
)


def burner(spawned: list[subprocess.Popen[bytes]], code: str = BURN) -> subprocess.Popen[bytes]:
    p = subprocess.Popen([sys.executable, "-c", code])
    spawned.append(p)
    return p


def kill_ctx(policy: ActionsPolicy, allow: set[int]) -> ActionContext:
    return ActionContext(cfg_with(policy), process_filter=lambda pid: pid in allow)


def kill_policy(**kw: Any) -> ActionsPolicy:
    return ActionsPolicy(
        allowed=frozenset(["process.kill_top"]),
        kill_grace_seconds=0.5,
        kill_min_cpu_percent=5,
        **kw,
    )


async def test_kill_top_dry_run_then_real_kill(spawned: list[subprocess.Popen[bytes]]) -> None:
    b = burner(spawned)
    ctx = kill_ctx(kill_policy(), {b.pid})
    dry = await kill_top_run(ctx, {"by": "cpu"}, True)
    assert dry["dry_run"] is True and dry["target"]["pid"] == b.pid
    assert "cmdline" not in dry["target"]
    assert b.poll() is None  # still burning
    real = await kill_top_run(ctx, {"by": "cpu"}, False)
    assert real["killed_with"] == "sigterm" and real["target"]["pid"] == b.pid
    assert b.wait(timeout=5) == -signal.SIGTERM


async def test_kill_top_escalates_to_sigkill(spawned: list[subprocess.Popen[bytes]]) -> None:
    b = burner(spawned, BURN_IGNORING_TERM)
    await asyncio.sleep(0.3)
    real = await kill_top_run(kill_ctx(kill_policy(), {b.pid}), {"by": "cpu"}, False)
    assert real["killed_with"] == "sigkill"
    assert b.wait(timeout=5) == -signal.SIGKILL


async def test_kill_top_by_mem_picks_the_biggest(spawned: list[subprocess.Popen[bytes]]) -> None:
    big = burner(
        spawned,
        "x = bytearray(80 * 2**20)\nx[::4096] = b'1' * len(x[::4096])\nimport time\ntime.sleep(60)",
    )
    small = burner(spawned, "import time\ntime.sleep(60)")
    await asyncio.sleep(1.0)
    res = await kill_top_run(kill_ctx(kill_policy(), {big.pid, small.pid}), {"by": "mem"}, False)
    assert res["target"]["pid"] == big.pid
    big.wait(timeout=5)
    assert small.poll() is None


async def test_kill_top_refuses_protected_names(spawned: list[subprocess.Popen[bytes]]) -> None:
    b = burner(spawned)
    name = psutil.Process(b.pid).name()
    policy = kill_policy(protected_names=frozenset([name]))
    from aegis_agent.actions.common import Rejected

    with pytest.raises(Rejected, match="protected_names"):
        await kill_top_run(kill_ctx(policy, {b.pid}), {"by": "cpu"}, False)
    assert b.poll() is None  # untouched


async def test_kill_top_never_targets_the_agent_pid1_or_its_ancestors() -> None:
    from aegis_agent.actions.common import Rejected

    me = os.getpid()
    ancestors = {p.pid for p in psutil.Process(me).parents()}
    with pytest.raises(Rejected, match="agent itself"):
        await kill_top_run(kill_ctx(kill_policy(), {me}), {"by": "mem"}, False)
    for pid in {1} | ancestors:
        with pytest.raises(Rejected, match="PID 1 or an ancestor"):
            await kill_top_run(kill_ctx(kill_policy(), {pid}), {"by": "mem"}, False)
    assert psutil.pid_exists(me)


async def test_kill_top_idle_system_kills_nothing(spawned: list[subprocess.Popen[bytes]]) -> None:
    from aegis_agent.actions.common import ActionFailed

    idle = burner(spawned, "import time\ntime.sleep(60)")
    with pytest.raises(ActionFailed, match="min_cpu_percent"):
        await kill_top_run(kill_ctx(kill_policy(), {idle.pid}), {"by": "cpu"}, False)
    assert idle.poll() is None


async def test_kill_top_builtin_protected_names_cannot_be_removed(
    spawned: list[subprocess.Popen[bytes]],
) -> None:
    from aegis_agent.actions import kill_top
    from aegis_agent.actions.common import Rejected

    b = burner(spawned)
    name = psutil.Process(b.pid).name()
    orig = kill_top.BUILTIN_PROTECTED
    kill_top.BUILTIN_PROTECTED = orig | {name}
    try:
        with pytest.raises(Rejected, match="protected_names"):
            await kill_top_run(kill_ctx(kill_policy(), {b.pid}), {"by": "cpu"}, False)
    finally:
        kill_top.BUILTIN_PROTECTED = orig
    assert b.poll() is None


async def test_kill_top_guard_matches_then_kills(spawned: list[subprocess.Popen[bytes]]) -> None:
    b = burner(spawned)
    ctx = kill_ctx(kill_policy(), {b.pid})
    dry = await kill_top_run(ctx, {"by": "cpu"}, True)
    guard = {"by": "cpu", "expect_pid": b.pid, "expect_name": dry["target"]["name"]}
    real = await kill_top_run(ctx, guard, False)
    assert real["target"]["pid"] == b.pid
    assert b.wait(timeout=5) == -signal.SIGTERM


async def test_kill_top_guard_wrong_pid_or_name_kills_nothing(
    spawned: list[subprocess.Popen[bytes]],
) -> None:
    b = burner(spawned)
    ctx = kill_ctx(kill_policy(), {b.pid})
    name = (await kill_top_run(ctx, {"by": "cpu"}, True))["target"]["name"]
    for pid, nm in ((b.pid + 1, name), (b.pid, name + "x")):
        with pytest.raises(Rejected, match="target changed"):
            await kill_top_run(ctx, {"by": "cpu", "expect_pid": pid, "expect_name": nm}, False)
    time.sleep(0.3)
    assert b.poll() is None  # still alive: nothing was killed


@pytest.mark.parametrize(
    "extra",
    [{"expect_pid": 5}, {"expect_name": "x"}, {"expect_pid": 0, "expect_name": "x"},
     {"expect_pid": True, "expect_name": "x"}, {"expect_pid": 5, "expect_name": ""}],
)  # fmt: skip
async def test_kill_top_guard_must_be_complete_and_valid(
    spawned: list[subprocess.Popen[bytes]], extra: dict[str, Any]
) -> None:
    b = burner(spawned)
    with pytest.raises(Rejected):
        await kill_top_run(kill_ctx(kill_policy(), {b.pid}), {"by": "cpu", **extra}, False)
    assert b.poll() is None
