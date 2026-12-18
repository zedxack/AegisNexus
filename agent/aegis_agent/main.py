import argparse
import asyncio
import logging
import os
import signal
import sqlite3
import sys
import time
from pathlib import Path

from aegis_agent import __version__
from aegis_agent.buffer import SampleBuffer
from aegis_agent.collector import build_collector
from aegis_agent.commands import CommandWorker
from aegis_agent.config import Config, ConfigError, load_config
from aegis_agent.sender import Sender

log = logging.getLogger("aegis_agent")


async def run(cfg: Config) -> None:
    collector = build_collector(cfg)
    log.info(
        "agent %s starting: host=%s backend=%s interval=%ss services=%s",
        __version__,
        cfg.hostname,
        cfg.backend_url,
        cfg.interval_seconds,
        [s.name for s in cfg.services],
    )
    allowed = sorted(cfg.actions.allowed) or "none (all commands rejected)"
    log.info(
        "command channel: poll every %ss, allowed actions: %s", cfg.command_poll_seconds, allowed
    )
    await asyncio.to_thread(collector.collect)  # prime rate baselines; result discarded

    buffer = SampleBuffer(cfg)
    sender = Sender(cfg, buffer)
    sender_task = asyncio.create_task(sender.run(), name="sender")
    worker = CommandWorker(cfg)
    worker_task = asyncio.create_task(worker.run(), name="commands")

    next_tick = time.monotonic() + cfg.interval_seconds
    try:
        while True:
            await asyncio.sleep(max(0.0, next_tick - time.monotonic()))
            next_tick += cfg.interval_seconds
            if next_tick < time.monotonic():  # fell behind (suspend, long stall): do not burst
                next_tick = time.monotonic() + cfg.interval_seconds
            try:
                samples = await asyncio.to_thread(collector.collect)
            except Exception:
                log.exception("collection cycle failed; continuing")
                continue
            try:
                buffer.add(samples)
            except sqlite3.Error as error:
                log.error(
                    "disk buffer failed to persist %d collected samples: %s", len(samples), error
                )
            sender.wake.set()
    finally:
        sender_task.cancel()
        worker_task.cancel()
        await asyncio.gather(sender_task, worker_task, return_exceptions=True)
        try:
            await sender.aclose()
            await worker.aclose()
        finally:
            buffer.close()


def main(argv: list[str] | None = None) -> None:
    parser = argparse.ArgumentParser(prog="aegis-agent")
    parser.add_argument(
        "--config", default=os.environ.get("AGENT_CONFIG", "/etc/aegis-agent/agent.yml")
    )
    args = parser.parse_args(argv)
    logging.basicConfig(
        level=os.environ.get("AGENT_LOG_LEVEL", "INFO"),
        format="%(asctime)s %(levelname)s %(name)s: %(message)s",
    )
    try:
        cfg = load_config(Path(args.config))
    except ConfigError as e:
        print(f"config error: {e}", file=sys.stderr)
        sys.exit(2)

    async def _main() -> None:
        task = asyncio.create_task(run(cfg))
        loop = asyncio.get_running_loop()
        for sig in (signal.SIGTERM, signal.SIGINT):
            loop.add_signal_handler(sig, task.cancel)
        try:
            await task
        except asyncio.CancelledError:
            log.info("agent stopped")

    try:
        asyncio.run(_main())
    except (OSError, sqlite3.Error) as e:
        log.error("cannot run agent with its disk buffer: %s", e)
        sys.exit(1)


if __name__ == "__main__":
    main()
