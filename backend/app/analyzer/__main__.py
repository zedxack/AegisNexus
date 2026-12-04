"""Analyzer process: `python -m app.analyzer`. Exactly one instance may run (advisory lock).

Exit codes: 0 clean stop, 2 invalid rules file, 3 another analyzer already running,
4 lost the lock connection.
"""

import asyncio
import contextlib
import logging
import signal
import sys
from typing import TYPE_CHECKING

from sqlalchemy.ext.asyncio import AsyncConnection

from app.analyzer.adaptive.config import AdaptiveConfig, AdaptiveConfigError, load_config
from app.analyzer.engine import run_cycle
from app.analyzer.lock import acquire_singleton_lock, lock_still_held
from app.analyzer.notifier import describe_startup, run_notifier
from app.analyzer.rules import RulesError, StaticRule, load_rules
from app.core.config import Settings, get_settings
from app.db.session import dispose_engine, get_engine

if TYPE_CHECKING:
    from app.analyzer.ml.runner import MlRuntime

log = logging.getLogger("aegisnexus.analyzer")

EXIT_BAD_RULES = 2
EXIT_ALREADY_RUNNING = 3
EXIT_LOCK_LOST = 4


class LockLost(Exception):
    pass


async def run_evaluator(
    rules: list[StaticRule],
    settings: Settings,
    lock_conn: AsyncConnection,
    adaptive: AdaptiveConfig | None = None,
    ml: "MlRuntime | None" = None,
) -> None:
    engine = get_engine()
    while True:
        if not await lock_still_held(lock_conn):
            raise LockLost
        try:
            result = await run_cycle(engine, rules, settings, adaptive=adaptive, ml=ml)
            if result:
                log.info("cycle: %s", result)
        except asyncio.CancelledError:
            raise
        except Exception:
            log.exception("evaluation cycle failed; will retry")
        await asyncio.sleep(settings.analyzer_interval_seconds)


async def amain() -> int:
    stop = asyncio.Event()
    loop = asyncio.get_running_loop()
    for sig in (signal.SIGTERM, signal.SIGINT):
        loop.add_signal_handler(sig, stop.set)

    settings = get_settings()
    try:
        rules = load_rules(settings.rules_file)
    except RulesError as e:
        log.error("refusing to start: %s", e)
        return EXIT_BAD_RULES
    log.info("loaded %d rules from %s", len(rules), settings.rules_file)
    adaptive: AdaptiveConfig | None = None
    if settings.adaptive_enabled:
        if settings.adaptive_file.exists():
            try:
                adaptive = load_config(settings.adaptive_file, frozenset(r.key for r in rules))
            except AdaptiveConfigError as e:
                log.error("refusing to start: %s", e)
                return EXIT_BAD_RULES
            log.info(
                "adaptive detection ON: %s", ", ".join(d.key for d in adaptive.enabled()) or "none"
            )
        else:
            log.warning(
                "adaptive config %s not found: adaptive detection OFF", settings.adaptive_file
            )
    else:
        log.info("adaptive detection OFF (ADAPTIVE_ENABLED=false)")

    ml: MlRuntime | None = None
    if settings.ml_enabled:
        # Imported only now: with ML_ENABLED=false numpy/scikit-learn are never loaded.
        from app.analyzer.ml.config import MlConfigError
        from app.analyzer.ml.loader import load_runtime

        try:
            reserved = frozenset(r.key for r in rules) | frozenset(
                d.key for d in (adaptive.detectors if adaptive else [])
            )
            ml = load_runtime(settings, reserved)
        except MlConfigError as e:
            log.error("refusing to start: %s", e)
            return EXIT_BAD_RULES
    else:
        log.info("ML detection OFF (ML_ENABLED=false)")

    engine = get_engine()
    lock_conn = await acquire_singleton_lock(engine)
    if lock_conn is None:
        log.error("another analyzer instance holds the advisory lock; exiting")
        await dispose_engine()
        return EXIT_ALREADY_RUNNING
    log.info(describe_startup(settings))

    tasks = [
        asyncio.create_task(
            run_evaluator(rules, settings, lock_conn, adaptive, ml), name="evaluator"
        ),
        asyncio.create_task(run_notifier(engine, settings), name="notifier"),
        asyncio.create_task(stop.wait(), name="stop"),
    ]
    code = 0
    try:
        done, _ = await asyncio.wait(tasks, return_when=asyncio.FIRST_COMPLETED)
        for t in done:
            if t.get_name() != "stop" and (exc := t.exception()):
                if isinstance(exc, LockLost):
                    log.error("lost the advisory-lock connection; exiting")
                    code = EXIT_LOCK_LOST
                else:
                    raise exc
    finally:
        for t in tasks:
            t.cancel()
        for t in tasks:
            with contextlib.suppress(asyncio.CancelledError, LockLost):
                await t
        with contextlib.suppress(Exception):
            await lock_conn.close()
        await dispose_engine()
    log.info("analyzer stopped")
    return code


def main() -> None:
    logging.basicConfig(
        level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s: %(message)s"
    )
    # httpx logs every request URL at INFO; for Telegram the URL contains the bot token.
    logging.getLogger("httpx").setLevel(logging.WARNING)
    logging.getLogger("httpcore").setLevel(logging.WARNING)
    sys.exit(asyncio.run(amain()))


if __name__ == "__main__":
    main()
