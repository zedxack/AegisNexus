"""Single-instance guarantee and startup refusal, including the real `python -m app.analyzer`."""

import asyncio
import os
import sys
from pathlib import Path

from sqlalchemy.ext.asyncio import AsyncEngine

from app.analyzer.lock import acquire_singleton_lock

BACKEND = Path(__file__).resolve().parents[1]
RULES = BACKEND.parent / "deploy" / "rules" / "static.yml"


async def run_analyzer(env_extra: dict[str, str]) -> tuple[int, str]:
    env = (
        os.environ | {"POSTGRES_DB": "aegisnexus_test", "MAINTENANCE_ENABLED": "false"} | env_extra
    )
    proc = await asyncio.create_subprocess_exec(
        sys.executable,
        "-m",
        "app.analyzer",
        cwd=BACKEND,
        env=env,
        stdout=asyncio.subprocess.PIPE,
        stderr=asyncio.subprocess.STDOUT,
    )
    out, _ = await asyncio.wait_for(proc.communicate(), 30)
    assert proc.returncode is not None
    return proc.returncode, out.decode()


async def test_second_lock_holder_is_refused_until_first_releases(engine: AsyncEngine) -> None:
    first = await acquire_singleton_lock(engine)
    assert first is not None
    assert await acquire_singleton_lock(engine) is None
    await first.close()
    again = await acquire_singleton_lock(engine)
    assert again is not None
    await again.close()


async def test_second_analyzer_process_exits_3_while_lock_is_held(engine: AsyncEngine) -> None:
    held = await acquire_singleton_lock(engine)
    assert held is not None
    try:
        code, out = await run_analyzer({"RULES_FILE": str(RULES)})
    finally:
        await held.close()
    assert code == 3
    assert "another analyzer instance" in out


async def test_invalid_rules_file_refuses_to_start(tmp_path: Path) -> None:
    bad = tmp_path / "bad.yml"
    bad.write_text("rules:\n  - key: x\n    metric: nope\n")
    code, out = await run_analyzer({"RULES_FILE": str(bad)})
    assert code == 2
    assert "refusing to start" in out


async def test_analyzer_process_starts_and_stops_cleanly_on_sigterm() -> None:
    env = os.environ | {
        "POSTGRES_DB": "aegisnexus_test",
        "RULES_FILE": str(RULES),
        "TELEGRAM_BOT_TOKEN": "",
        "TELEGRAM_CHAT_ID": "",
        "ANALYZER_INTERVAL_SECONDS": "1",
    }
    proc = await asyncio.create_subprocess_exec(
        sys.executable,
        "-m",
        "app.analyzer",
        cwd=BACKEND,
        env=env,
        stdout=asyncio.subprocess.PIPE,
        stderr=asyncio.subprocess.STDOUT,
    )
    assert proc.stdout is not None
    seen = ""
    async with asyncio.timeout(30):
        while "DISABLED" not in seen:
            line = await proc.stdout.readline()
            assert line, f"analyzer exited early:\n{seen}"
            seen += line.decode()
    proc.terminate()
    out, _ = await asyncio.wait_for(proc.communicate(), 20)
    assert proc.returncode == 0
    assert "loaded 5 rules" in seen and "Telegram notifications DISABLED" in seen
    assert "analyzer stopped" in out.decode()
