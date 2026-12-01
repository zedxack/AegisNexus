"""Replay == live: the same samples through the real analyzer cycle (database, run_adaptive) and
through the offline replay give the same alerts (rule, series, start, resolve time) for the same
parameters. Cycles run at now = the newest sample's ts, so live start/resolve times (the cycle
time) equal the replay's (the sample time)."""

import random
from datetime import UTC, datetime, timedelta

import pytest
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncEngine

from app.analyzer.adaptive.config import AdaptiveConfig
from app.analyzer.adaptive.replay import replay_config
from app.analyzer.engine import run_cycle
from app.core.config import Settings
from tests.adaptive.helpers import cusum_cfg, ewma_cfg, flap_cfg, seasonality
from tests.helpers import make_server

N = 240
STEP = 15


def _series() -> dict[tuple[str, str], list[float]]:
    rng = random.Random(7)
    cpu = [(70.0 if 120 <= i < 160 else 20.0) + rng.gauss(0, 1.0) for i in range(N)]
    mem = [
        40.0 + min(max(i - 100, 0), 80) * 0.25 - max(i - 180, 0) * 0.25 + rng.gauss(0, 0.3)
        for i in range(N)
    ]
    mem = [min(v, 60.0) if i < 180 else 40.0 + rng.gauss(0, 0.3) for i, v in enumerate(mem)]
    up = [0.0 if 130 <= i < 170 and (i // 2) % 2 else 1.0 for i in range(N)]
    return {("cpu.percent", ""): cpu, ("mem.percent", ""): mem, ("service.up", "nginx"): up}


@pytest.mark.parametrize("parameters", ["initial", "other"])
async def test_replay_equals_live(engine: AsyncEngine, parameters: str) -> None:
    other = parameters == "other"
    cfg = AdaptiveConfig(
        detectors=[
            ewma_cfg(
                key="cpu_a", warmup_samples=40, seasonality=seasonality(),
                k=3.0 if other else 4.0, for_seconds=30 if other else 60, min_delta=10,
            ),
            cusum_cfg(key="mem_d", warmup_samples=40, h=6.0 if other else 12.0),
            flap_cfg(key="flap"),
        ]
    )  # fmt: skip
    settings = Settings(telegram_bot_token=None, telegram_chat_id="123")  # type: ignore[call-arg]
    end = datetime.now(UTC).replace(microsecond=0)
    t0 = end - timedelta(seconds=STEP * (N - 1))
    series = _series()

    async with engine.begin() as conn:
        sid = await make_server(conn, "web-01")
    for i in range(N):
        ts = t0 + timedelta(seconds=STEP * i)
        async with engine.begin() as conn:
            for (metric, label), values in series.items():
                await conn.execute(
                    text(
                        "INSERT INTO metric_samples (server_id, ts, metric, label, value) "
                        "VALUES (:s, :ts, :m, :l, :v)"
                    ),
                    {"s": sid, "ts": ts, "m": metric, "l": label, "v": values[i]},
                )
        await run_cycle(engine, [], settings, now=ts, adaptive=cfg)

    async with engine.connect() as conn:
        rows = (
            await conn.execute(
                text(
                    "SELECT rule_key, label, started_at, resolved_at FROM alerts "
                    "WHERE detector = 'adaptive' ORDER BY started_at, rule_key, label"
                )
            )
        ).all()
    live = [(r.rule_key, "web-01", r.label, r.started_at, r.resolved_at) for r in rows]

    data = {
        ("web-01", metric, label): [(t0 + timedelta(seconds=STEP * i), v) for i, v in enumerate(vs)]
        for (metric, label), vs in series.items()
    }
    replayed = replay_config(
        cfg, data, max_gap=settings.sample_gap_seconds, tolerance=settings.window_tolerance_seconds
    )
    got = [(a.rule_key, a.hostname, a.label, a.started_at, a.resolved_at) for a in replayed]

    assert live == sorted(got, key=lambda x: (x[3], x[0], x[2]))
    # the scenario is not vacuous: every detector family fired
    assert {r[0] for r in live} == {"cpu_a", "mem_d", "flap"}
    assert any(r[4] is not None for r in live)  # and at least one alert resolved
