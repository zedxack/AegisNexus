"""Experiment-only instrumentation, mounted solely in the temporary testbed."""

import json
import os
import sys
import time


def emit(record):
    fd = os.open(os.environ["L1_TRACE"], os.O_APPEND | os.O_WRONLY)
    with os.fdopen(fd, "a", encoding="utf-8") as stream:
        print(
            json.dumps(dict(at=time.time(), **record), separators=(",", ":")),
            file=stream,
        )


def observe_agent():
    import httpx
    from aegis_agent.buffer import SampleBuffer
    from wire import valid_ack

    original_add = SampleBuffer.add
    original_post = httpx.AsyncClient.post

    def add(self, samples):
        # Observe before persistence, thus local buffering losses are measurable too.
        if samples:
            emit(
                {
                    "kind": "collect",
                    "ts": samples[0].ts.isoformat(),
                    "keys": [(s.metric, s.label) for s in samples],
                }
            )
        return original_add(self, samples)

    async def post(self, url, **kwargs):
        if not str(url).endswith("/api/v1/ingest/metrics"):
            return await original_post(self, url, **kwargs)
        start = time.monotonic()
        ok = False
        try:
            response = await original_post(self, url, **kwargs)
            if response.status_code == 200:
                try:
                    data = response.json()
                except ValueError:
                    return response
                ok = valid_ack(data, len(kwargs["json"]["samples"]))
            return response
        finally:
            emit({"kind": "ingest", "ms": 1000 * (time.monotonic() - start), "ok": ok})

    SampleBuffer.add = add
    httpx.AsyncClient.post = post


def observe_analyzer():
    from app.analyzer import engine

    original_cycle = engine.run_cycle

    async def timed_cycle(*args, **kwargs):
        start = time.monotonic()
        ok = False
        try:
            result = await original_cycle(*args, **kwargs)
            ok = True
            return result
        finally:
            emit({"kind": "cycle", "ok": ok, "ms": 1000 * (time.monotonic() - start)})

    engine.run_cycle = timed_cycle


if os.getenv("L1_TRACE"):
    if "aegis_agent" in sys.orig_argv:
        observe_agent()
    elif "app.analyzer" in sys.orig_argv:
        observe_analyzer()
