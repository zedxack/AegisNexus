"""Shared pieces of the typed actions (ADR 0005). No shell anywhere: argv lists only."""

import asyncio
import contextlib
import os
import signal
from collections.abc import Callable, Sequence
from dataclasses import dataclass
from typing import Any

from aegis_agent.config import Config
from aegis_agent.services import run_check

# exit codes reported to the backend
EXIT_OK = 0
EXIT_FAILED = 1
EXIT_BAD_PARAMS = 2
EXIT_REFUSED = 3
EXIT_TIMEOUT = 124


class Rejected(Exception):
    """The agent's local policy says no. Nothing was executed (status rejected_by_agent)."""

    def __init__(self, reason: str, exit_code: int = EXIT_REFUSED) -> None:
        super().__init__(reason)
        self.exit_code = exit_code


class ActionFailed(Exception):
    """The action ran (or tried to) and did not reach its goal (status failed)."""

    def __init__(self, reason: str, exit_code: int = EXIT_FAILED, data: Any = None) -> None:
        super().__init__(reason)
        self.exit_code = exit_code
        self.data = data


@dataclass(frozen=True)
class ActionContext:
    cfg: Config
    # Optional candidate filter for process.kill_top. Production never sets it (None = every
    # process); tests use it to confine the real kill logic to their own child processes.
    process_filter: Callable[[int], bool] | None = None

    @property
    def policy(self) -> Any:
        return self.cfg.actions


def child_env() -> dict[str, str]:
    """Environment for processes the agent starts: never leak the agent's own token."""
    return {k: v for k, v in os.environ.items() if k != "AGENT_TOKEN"}


async def run_argv(argv: Sequence[str], limit_seconds: float) -> tuple[int, str]:
    """Run an external program (argv list, no shell) in its own process group.

    On timeout or cancellation the WHOLE group is killed, so no grandchild survives."""
    proc = await asyncio.create_subprocess_exec(
        *argv,
        stdin=asyncio.subprocess.DEVNULL,
        stdout=asyncio.subprocess.PIPE,
        stderr=asyncio.subprocess.STDOUT,
        start_new_session=True,
        env=child_env(),
    )
    try:
        out, _ = await asyncio.wait_for(proc.communicate(), limit_seconds)
    except BaseException:
        with contextlib.suppress(ProcessLookupError):
            os.killpg(proc.pid, signal.SIGKILL)
        await proc.wait()
        raise
    return proc.returncode if proc.returncode is not None else EXIT_FAILED, out.decode(
        errors="replace"
    )


async def verify_checks(cfg: Config, names: Sequence[str], limit_seconds: float) -> list[str]:
    """Wait until all named `services:` checks pass. Returns the names still failing at the
    deadline (empty list = all up)."""
    checks = [c for c in cfg.services if c.name in names]
    loop = asyncio.get_running_loop()
    deadline = loop.time() + limit_seconds
    while True:
        failing = [c.name for c in checks if not await asyncio.to_thread(run_check, c)]
        if not failing or loop.time() >= deadline:
            return failing
        await asyncio.sleep(0.5)
