"""Runner: plan validation, deterministic order, isolation wait, crash + resume (all against the
real test Postgres; the physical environment is SIMULATED, see experiments_helpers)."""

import asyncio
from pathlib import Path

import pytest
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncEngine

from app.experiments import runner
from app.experiments.plan import PlanError, load_plan, plan_from_text
from tests.experiments_helpers import PLAN_YAML, SimulatedEnvironment
from tests.helpers import make_server


def write_plan(tmp_path: Path, body: str = PLAN_YAML) -> Path:
    p = tmp_path / "unit.yml"
    p.write_text(body)
    return p


def test_plan_validation(tmp_path: Path) -> None:
    plan, _, sha = load_plan(write_plan(tmp_path))
    assert plan.name == "unit" and len(sha) == 64
    for bad in (
        PLAN_YAML.replace("kind: cpu,", "kind: nope,"),
        PLAN_YAML.replace("web_cpu", "db_leak"),  # duplicate keys
        PLAN_YAML.replace("kind: cpu,", "kind: cpu, params: {target_percent: 5},"),  # unknown param
        PLAN_YAML.replace("kind: none,", "kind: none, subtle: true,"),
        "name: x\nscenarios: []\n",
    ):
        with pytest.raises(PlanError):
            plan_from_text(bad)


def test_order_is_deterministic_and_avoids_same_node_neighbours() -> None:
    from app.experiments.plan import Plan

    base = {"node": "web-01", "kind": "cpu", "duration_seconds": 1}
    sc = [{"key": f"web_{i}", **base} for i in range(3)] + [
        {"key": "db_a", **{**base, "node": "db-01"}},
        {"key": "file_a", **{**base, "node": "file-01"}},
        {"key": "db_b", **{**base, "node": "db-01"}},
    ]
    plan = Plan.model_validate({"name": "o", "scenarios": sc})
    a = runner.order_sequence(1, 3, plan.scenarios)
    assert a == runner.order_sequence(1, 3, plan.scenarios)  # deterministic
    assert len(a) == 18
    for rep in (1, 2, 3):  # every scenario exactly once per repetition
        assert sorted(s.key for r, s in a if r == rep) == sorted(s.key for s in plan.scenarios)
    nodes = [s.node for _, s in a]
    assert all(x != y for x, y in zip(nodes, nodes[1:], strict=False))  # 3 web of 6 can alternate
    orders = {
        tuple(s.key for r, s in runner.order_sequence(1, 6, plan.scenarios) if r == k)
        for k in range(1, 7)
    }
    assert len(orders) > 1


def test_order_when_one_node_dominates() -> None:
    from app.experiments.plan import Plan

    base = {"node": "web-01", "kind": "cpu", "duration_seconds": 1}
    sc = [{"key": f"w{i}", **base} for i in range(4)] + [{"key": "d", **{**base, "node": "db-01"}}]
    out = runner.order_sequence(5, 1, Plan.model_validate({"name": "o", "scenarios": sc}).scenarios)
    assert len(out) == 5  # impossible to separate all: it must still emit everything


async def test_full_run_records_ground_truth(engine: AsyncEngine, tmp_path: Path) -> None:
    env = SimulatedEnvironment()
    run_id, code = await runner.run_plan(engine, env, write_plan(tmp_path), "detection", 2)
    assert code == 0 and env.finished
    async with engine.connect() as conn:
        run = (
            await conn.execute(text("SELECT status, finished_at, config FROM experiment_runs"))
        ).one()
        rows = (
            await conn.execute(
                text(
                    "SELECT seq, status, injected_at, cleared_at, duration_seconds FROM fault_injections ORDER BY seq"
                )
            )
        ).all()
    assert run.status == "completed" and run.finished_at is not None
    assert run.config["plan_sha256"] and run.config["rules_sha256"] and run.config["seed"] >= 0
    assert [r.seq for r in rows] == [1, 2, 3, 4, 5, 6] and all(r.status == "done" for r in rows)
    for r in rows:  # (the simulated env does not hold for the duration; the real injector does)
        assert r.cleared_at >= r.injected_at
    assert len(env.calls) == 6 and set(env.profiles) == {"normal"}


async def test_crash_then_resume(engine: AsyncEngine, tmp_path: Path) -> None:
    env = SimulatedEnvironment(fail_on_call=2)
    run_id, code = await runner.run_plan(engine, env, write_plan(tmp_path), "detection", 2)
    assert code == 1
    async with engine.connect() as conn:
        assert (await conn.scalar(text("SELECT status FROM experiment_runs"))) == "failed"
    before = await runner.progress(engine, run_id)
    assert before == {"done": 1, "failed": 1, "pending": 4}

    env2 = SimulatedEnvironment()
    assert await runner.resume_run(engine, env2, run_id) == 0
    after = await runner.progress(engine, run_id)
    assert after == {"done": 6, "aborted": 1}  # the failed row became aborted and was re-queued
    assert len(env2.calls) == 5 and env2.finished and env2.cleanups  # 4 pending + 1 re-queued
    async with engine.connect() as conn:
        assert (await conn.scalar(text("SELECT status FROM experiment_runs"))) == "completed"
        keys = (
            await conn.execute(
                text(
                    "SELECT scenario_key, repetition, count(*) c FROM fault_injections "
                    "WHERE status = 'done' GROUP BY 1, 2"
                )
            )
        ).all()
    assert len(keys) == 6 and all(k.c == 1 for k in keys)  # every (scenario, rep) done exactly once


async def test_second_runner_is_refused(engine: AsyncEngine, tmp_path: Path) -> None:
    from app.analyzer.lock import acquire_singleton_lock

    held = await acquire_singleton_lock(engine, runner.EXPERIMENT_LOCK_KEY)
    assert held is not None
    try:
        _, code = await runner.run_plan(
            engine, SimulatedEnvironment(), write_plan(tmp_path), "detection", 1
        )
        assert code == 3
    finally:
        await held.close()


async def test_isolation_waits_for_alert_and_incident(engine: AsyncEngine, tmp_path: Path) -> None:
    plan, _, _ = load_plan(write_plan(tmp_path))
    async with engine.begin() as conn:
        sid = await make_server(conn, "web-01")
        await make_server(conn, "db-01")
        await conn.execute(
            text(
                "INSERT INTO alerts (server_id, rule_key, metric, severity, detector, message, "
                "observed_value, fingerprint) VALUES (:s, 'r', 'm', 'warning', 'static', 'm', 1, 'fp1')"
            ),
            {"s": sid},
        )
    # a firing alert on ANOTHER node does not block web-01
    assert await runner.wait_until_clean(engine, plan, "db-01", poll=0.05) < 0.5

    async def resolve_later() -> None:
        await asyncio.sleep(0.4)
        async with engine.begin() as conn:
            await conn.execute(text("UPDATE alerts SET state = 'resolved', resolved_at = now()"))
            await conn.execute(
                text("INSERT INTO incidents (server_id, title, severity, status, detected_at) "
                     "VALUES (:s, 't', 'warning', 'open', now())"), {"s": sid},
            )  # fmt: skip
        await asyncio.sleep(0.4)
        async with engine.begin() as conn:
            await conn.execute(text("UPDATE incidents SET status = 'resolved'"))

    t = asyncio.create_task(resolve_later())
    waited = await runner.wait_until_clean(engine, plan, "web-01", poll=0.05)
    await t
    assert 0.75 <= waited < 3  # alert (0.4 s) AND the open incident (another 0.4 s)

    plan.isolation.timeout_seconds = 0
    async with engine.begin() as conn:
        await conn.execute(text("UPDATE incidents SET status = 'open'"))
    with pytest.raises(runner.RunnerError, match="isolation timeout"):
        await runner.wait_until_clean(engine, plan, "web-01", poll=0.05)


async def test_suspend_aborts_and_requeues_injection(
    engine: AsyncEngine, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A wall-clock jump (laptop suspend) during an injection aborts it; it is re-queued and the
    run still completes. The jump is SIMULATED by shifting the clock the watchdog reads."""
    from datetime import UTC, datetime, timedelta

    t0 = asyncio.get_running_loop().time()

    def jumping_wall() -> datetime:
        jumped = asyncio.get_running_loop().time() - t0 > 0.3
        return datetime.now(UTC) + (timedelta(seconds=600) if jumped else timedelta(0))

    monkeypatch.setattr(runner, "_wall", jumping_wall)
    monkeypatch.setattr(runner, "WATCHDOG_PERIOD", 0.1)
    env = SimulatedEnvironment(hold=1.0)
    run_id, code = await runner.run_plan(engine, env, write_plan(tmp_path), "detection", 1)
    assert code == 0
    counts = await runner.progress(engine, run_id)
    assert counts == {"done": 3, "aborted": 1}  # first attempt aborted, then re-queued and done
    assert len(env.calls) == 4
