"""Keeps the model's prompt cache warm (11a-3 A3).

A llama-server that starts (or restarts: `docker restart`, a crash, the experiment runner's
`docker start`) has an empty prompt cache, so the first question would pay the cold system
prompt (~60 s measured in 11a-2). The backend therefore watches the model's /health and runs the
same warm-up as `make assistant-up` on every unhealthy -> healthy transition, and logs it.

Runs whenever the assistant is deployed (read-only role password configured), independent of
ASSISTANT_ENABLED: warming a cache answers no question, and an operator who enables the
assistant later gets a warm model.
"""

import asyncio
import logging
import time
from collections.abc import Awaitable, Callable
from typing import Any

from sqlalchemy.ext.asyncio import AsyncEngine

from app.assistant.llm import LlmClient
from app.core.config import Settings

log = logging.getLogger("aegisnexus.assistant.warm")

POLL_SECONDS = 2.0  # a restart (port closed, then 503 while loading) lasts longer than this


async def keep_warm(
    settings: Settings,
    engine: AsyncEngine,
    *,
    poll_seconds: float = POLL_SECONDS,
    warm: Callable[[Settings, AsyncEngine], Awaitable[dict[str, Any]]] | None = None,
    on_warm: Callable[[dict[str, Any]], None] | None = None,
) -> None:
    """Runs until cancelled. `warm` defaults to service.warmup (the CLI's warm-up)."""
    if warm is None:
        from app.assistant.service import warmup

        warm = warmup
    do_warm = warm

    llm = LlmClient(settings.assistant_llm_url, timeout=10)
    warmed = False  # the cache of the CURRENT server process is filled
    failed_once = False
    while True:
        healthy = await llm.health()
        if not healthy:
            if warmed:
                log.info("assistant model went away: cache will be warmed when it is back")
            warmed = False
        elif not warmed:
            t0 = time.monotonic()
            try:
                info = await do_warm(settings, engine)
            except Exception as e:  # logged once per outage, retried every poll
                if not failed_once:
                    log.warning("assistant warm-up failed: %s: %s", type(e).__name__, e)
                failed_once = True
            else:
                warmed, failed_once = True, False
                log.info(
                    "assistant warm-up after (re)start: system prompt %s tokens, processed %s "
                    "/ from cache %s, %.1f s",
                    info.get("system_prompt_tokens"),
                    info.get("prompt_n"),
                    info.get("cache_n"),
                    time.monotonic() - t0,
                )
                if on_warm is not None:
                    on_warm(info)
        await asyncio.sleep(poll_seconds)
