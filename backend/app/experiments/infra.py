"""Host-side access to the Docker testbed: `docker exec` into the nodes, loadgen control and
switching the responder between evaluation modes. Everything is a thin wrapper over the docker
CLI (no docker.sock mounted into any container)."""

import asyncio
import logging
import os
import shutil
from dataclasses import dataclass
from pathlib import Path

from app.experiments import faultcode

log = logging.getLogger("aegisnexus.experiments")

REPO_ROOT = Path(__file__).resolve().parents[3]
NODE_CONTAINER = "aegisnexus-testbed-{node}-1"
LOADGEN_CONTAINER = "aegisnexus-testbed-loadgen-1"
MAIN_COMPOSE = REPO_ROOT / "deploy" / "docker-compose.yml"
EVAL_COMPOSE = REPO_ROOT / "deploy" / "docker-compose.eval.yml"
GENERATED_PLAYBOOKS = REPO_ROOT / "experiments" / ".generated" / "playbooks"

# Per node: the real service process name and how to start it again (mirrors scripts/fault.sh).
SERVICES: dict[str, tuple[str, str]] = {
    "web-01": ("nginx", "nginx -g 'daemon off;'"),
    "db-01": (
        "postgres",
        "su-exec postgres postgres -D /var/lib/postgresql/data -c listen_addresses='*'",
    ),
    "file-01": ("httpd", "httpd -f -p 8080 -h /srv/files"),
}
MARK = "aegis-fault"  # appears in the command line of every injected process (pkill -f)


class InfraError(Exception):
    pass


@dataclass(frozen=True)
class Proc:
    returncode: int
    stdout: str
    stderr: str


async def run(
    *argv: str, max_seconds: float = 120, env: dict[str, str | None] | None = None
) -> Proc:
    """Run a command, never through a shell. `env` values of None REMOVE the variable.
    Raises InfraError on timeout."""
    full = {**os.environ, **{k: v for k, v in (env or {}).items() if v is not None}}
    for k, v in (env or {}).items():
        if v is None:
            full.pop(k, None)
    proc = await asyncio.create_subprocess_exec(
        *argv,
        stdout=asyncio.subprocess.PIPE,
        stderr=asyncio.subprocess.PIPE,
        env=full,
    )
    try:
        out, err = await asyncio.wait_for(proc.communicate(), max_seconds)
    except BaseException as e:  # timeout, cancellation (Ctrl-C), anything: never leak the child
        proc.kill()
        await proc.wait()
        if isinstance(e, TimeoutError):
            raise InfraError(f"timeout after {max_seconds}s: {' '.join(argv)[:200]}") from e
        raise
    return Proc(proc.returncode or 0, out.decode(errors="replace"), err.decode(errors="replace"))


async def dexec(node: str, *cmd: str, max_seconds: float = 120) -> Proc:
    return await run(
        "docker", "exec", NODE_CONTAINER.format(node=node), *cmd, max_seconds=max_seconds
    )


async def container_running(name: str) -> bool:
    p = await run("docker", "inspect", "-f", "{{.State.Running}}", name, max_seconds=20)
    return p.returncode == 0 and p.stdout.strip() == "true"


async def service_running(node: str) -> bool:
    name, _ = SERVICES[node]
    p = await dexec(
        node,
        "sh",
        "-c",
        f"ps -o stat=,comm= | awk '$1 !~ /^Z/ && $2 == \"{name}\" {{f=1}} END {{exit !f}}'",
        max_seconds=30,
    )
    return p.returncode == 0


async def start_service(node: str) -> None:
    if await service_running(node):
        return
    _, start = SERVICES[node]
    await run(
        "docker", "exec", "-d", NODE_CONTAINER.format(node=node), "sh", "-c", start, max_seconds=30
    )


async def kill_service(node: str) -> None:
    name, _ = SERVICES[node]
    # `pkill -x` does not match nginx (it rewrites its process title); select by comm via ps.
    p = await dexec(
        node,
        "sh",
        "-c",
        f"ps -o pid=,comm= | awk '$2 == \"{name}\" {{print $1}}' | xargs -r kill",
        max_seconds=30,
    )
    if p.returncode != 0:
        raise InfraError(f"could not kill {name} on {node}: {p.stderr.strip()}")


async def cleanup_node(node: str) -> None:
    """Idempotent: kill burners, remove the fill file, make sure the service runs."""
    await dexec(node, "pkill", "-f", MARK, max_seconds=30)  # rc 1 (nothing matched) is fine
    await dexec(node, "rm", "-f", "/data/aegis-fault.fill", "/data/aegis-fault.log",
                 faultcode.IO_FILE, max_seconds=30)  # fmt: skip
    await start_service(node)


# --------------------------------------------------------------------------------- loadgen


async def set_load_profile(profile: str) -> None:
    p = await run(
        "docker",
        "exec",
        LOADGEN_CONTAINER,
        "sh",
        "-c",
        f"echo {profile} > /run/loadgen/profile",
        max_seconds=30,
    )
    if p.returncode != 0:
        raise InfraError(f"cannot set load profile: {p.stderr.strip()}")


async def load_burst(seconds: float, multiplier: float) -> None:
    await run(
        "docker",
        "exec",
        LOADGEN_CONTAINER,
        "sh",
        "-c",
        f"echo '{seconds:g} {multiplier:g}' > /run/loadgen/burst",
        max_seconds=30,
    )


# --------------------------------------------------------------------------------- responder


def compose_argv(*, eval_profile: bool) -> list[str]:
    argv = ["docker", "compose", "--env-file", str(REPO_ROOT / ".env"), "-f", str(MAIN_COMPOSE)]
    if eval_profile:
        argv += ["-f", str(EVAL_COMPOSE)]
    return argv


async def configure_responder(mode: str) -> None:
    """detection => kill switch on (nothing is remediated); full => responder enabled. Both use the
    evaluation profile (deploy/docker-compose.eval.yml: relaxed cooldown/rate limits, Telegram
    off). Recreates only `analyzer` and `responder`; the defaults in deploy/ are never modified."""
    if shutil.which("docker") is None:
        raise InfraError("docker not found")
    enabled = "true" if mode == "full" else "false"
    argv = compose_argv(eval_profile=True) + [
        "up",
        "-d",
        "--no-deps",
        "--force-recreate",
        "analyzer",
        "responder",
    ]
    p = await run(*argv, env={"AUTOREMEDIATION_ENABLED": enabled}, max_seconds=180)
    if p.returncode != 0:
        raise InfraError(f"cannot configure responder: {p.stderr.strip()[-500:]}")
    log.info("responder configured: mode=%s AUTOREMEDIATION_ENABLED=%s", mode, enabled)


async def restore_responder_defaults() -> None:
    """Back to the standard configuration (default playbooks, kill switch from .env)."""
    argv = compose_argv(eval_profile=False) + [
        "up",
        "-d",
        "--no-deps",
        "--force-recreate",
        "analyzer",
        "responder",
    ]
    # Unset the override so the value from the root .env (or the compose default) applies again.
    p = await run(*argv, env={"AUTOREMEDIATION_ENABLED": None}, max_seconds=180)
    if p.returncode != 0:
        log.error("could not restore responder defaults: %s", p.stderr.strip()[-300:])


# --------------------------------------------------------------------------------- assistant

# The local LLM assistant (ADR 0011) shares the CPU with the analyzer/responder: it must not run
# during a measured experiment (its model would steal CPU and distort MTTD/MTTR). Nor its speech.
ASSISTANT_CONTAINERS = (
    "aegisnexus-assistant-llm-1",
    "aegisnexus-assistant-embed-1",
    "aegisnexus-assistant-voice-1",
)


async def stop_assistant() -> list[str]:
    """Stops the running assistant containers; returns the ones that were running (to restore)."""
    stopped = []
    for name in ASSISTANT_CONTAINERS:
        if await container_running(name):
            p = await run("docker", "stop", name, max_seconds=60)
            if p.returncode != 0:
                raise InfraError(f"cannot stop {name}: {p.stderr.strip()[-300:]}")
            stopped.append(name)
    if stopped:
        log.info("assistant stopped for the experiment: %s", ", ".join(stopped))
    return stopped


async def restore_assistant(names: list[str]) -> None:
    """Starts again exactly the containers stop_assistant() stopped (no others)."""
    for name in names:
        p = await run("docker", "start", name, max_seconds=60)
        if p.returncode != 0:
            log.error("could not restart %s: %s", name, p.stderr.strip()[-300:])
        else:
            log.info("assistant restored: %s", name)
    if ASSISTANT_CONTAINERS[0] in names:
        await warm_assistant()


BACKEND_CONTAINER = "aegisnexus-backend-1"


async def warm_assistant(max_wait: float = 300.0) -> bool:
    """11a-3 A3: after a restore, wait until the model is healthy and fill its prompt cache with
    the same warm-up as `make assistant-up` (the backend's watcher would do it too; doing it here
    makes it part of the run's own log)."""
    llm = ASSISTANT_CONTAINERS[0]
    loop = asyncio.get_running_loop()
    deadline = loop.time() + max_wait
    while True:
        p = await run("docker", "inspect", "-f", "{{.State.Health.Status}}", llm, max_seconds=20)
        if p.stdout.strip() == "healthy":
            break
        if loop.time() >= deadline:
            log.error("assistant not healthy %.0f s after restore: cache not warmed", max_wait)
            return False
        await asyncio.sleep(3)
    p = await run(
        "docker", "exec", BACKEND_CONTAINER, "python", "-m", "app.cli", "assistant", "warmup",
        max_seconds=600,
    )  # fmt: skip
    line = (p.stdout.strip() or p.stderr.strip()).splitlines()[-1:] or ["(no output)"]
    (log.info if p.returncode == 0 else log.error)("assistant %s", line[0][:300])
    return p.returncode == 0


async def container_env_value(name: str, key: str) -> str | None:
    p = await run(
        "docker", "inspect", "-f", "{{range .Config.Env}}{{println .}}{{end}}", name, max_seconds=20
    )
    for line in p.stdout.splitlines():
        if line.startswith(key + "="):
            return line.split("=", 1)[1]
    return None
