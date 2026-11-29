"""Real `python -m app.responder`: refusal on bad config, single instance, clean stop."""

import asyncio
import os
import signal
import sys
from pathlib import Path

import yaml
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncEngine

from app.analyzer.lock import RESPONDER_LOCK_KEY, acquire_singleton_lock
from tests.responder_helpers import playbook_dict

BACKEND = Path(__file__).resolve().parents[1]
PLAYBOOKS = BACKEND.parent / "deploy" / "playbooks"
NO_TELEGRAM = {"TELEGRAM_BOT_TOKEN": "", "TELEGRAM_CHAT_ID": "", "RESPONDER_HMAC_KEY": ""}


def env_for(extra: dict[str, str]) -> dict[str, str]:
    return os.environ | {"POSTGRES_DB": "aegisnexus_test", "MAINTENANCE_ENABLED": "false"} | extra


async def run_responder(extra: dict[str, str]) -> tuple[int, str]:
    proc = await asyncio.create_subprocess_exec(
        sys.executable, "-m", "app.responder", cwd=BACKEND, env=env_for(extra),
        stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.STDOUT,
    )  # fmt: skip
    out, _ = await asyncio.wait_for(proc.communicate(), 30)
    assert proc.returncode is not None
    return proc.returncode, out.decode()


async def test_invalid_playbook_file_refuses_to_start(tmp_path: Path) -> None:
    (tmp_path / "bad.yml").write_text(
        yaml.safe_dump(playbook_dict(steps=[{"type": "shell.exec", "params": {}}]))
    )
    code, out = await run_responder(NO_TELEGRAM | {"PLAYBOOKS_DIR": str(tmp_path)})
    assert code == 2 and "refusing to start" in out and "unknown command type" in out


async def test_telegram_without_hmac_key_refuses_to_start() -> None:
    code, out = await run_responder(
        NO_TELEGRAM
        | {"PLAYBOOKS_DIR": str(PLAYBOOKS), "TELEGRAM_BOT_TOKEN": "x", "TELEGRAM_CHAT_ID": "1"}
    )
    assert code == 2 and "RESPONDER_HMAC_KEY" in out


async def test_second_responder_exits_3_while_the_lock_is_held(engine: AsyncEngine) -> None:
    held = await acquire_singleton_lock(engine, RESPONDER_LOCK_KEY)
    assert held is not None
    try:
        assert await acquire_singleton_lock(engine, RESPONDER_LOCK_KEY) is None
        code, out = await run_responder(NO_TELEGRAM | {"PLAYBOOKS_DIR": str(PLAYBOOKS)})
    finally:
        await held.close()
    assert code == 3 and "another responder instance" in out


async def test_responder_syncs_playbooks_runs_and_stops_cleanly_on_sigterm(
    engine: AsyncEngine,
) -> None:
    proc = await asyncio.create_subprocess_exec(
        sys.executable, "-m", "app.responder", cwd=BACKEND,
        env=env_for(NO_TELEGRAM | {"PLAYBOOKS_DIR": str(PLAYBOOKS),
                                   "AUTOREMEDIATION_ENABLED": "false",
                                   "RESPONDER_INTERVAL_SECONDS": "1"}),
        stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.STDOUT,
    )  # fmt: skip
    try:
        for _ in range(100):
            async with engine.connect() as conn:
                n = await conn.scalar(text("SELECT count(*) FROM playbooks"))
            if n == 5:
                break
            await asyncio.sleep(0.2)
        assert n == 5
        await asyncio.sleep(1.5)  # at least one tick
        proc.send_signal(signal.SIGTERM)
        out, _ = await asyncio.wait_for(proc.communicate(), 15)
    finally:
        if proc.returncode is None:
            proc.kill()
    log = out.decode()
    assert proc.returncode == 0, log
    assert "DISABLED (kill switch" in log and "responder stopped" in log
    assert "Traceback" not in log
