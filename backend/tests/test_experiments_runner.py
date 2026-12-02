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


class AlwaysFailsAfterFirst(SimulatedEnvironment):
    async def inject(self, sc):  # type: ignore[no-untyped-def]
        self.calls.append(sc.key)
        if len(self.calls) > 1:
            raise RuntimeError("simulated crash")


async def test_crash_then_resume(engine: AsyncEngine, tmp_path: Path) -> None:
    run_id, code = await runner.run_plan(
        engine, AlwaysFailsAfterFirst(), write_plan(tmp_path), "detection", 2
    )
    assert code == 1  # three consecutive failures stop the run
    async with engine.connect() as conn:
        assert (await conn.scalar(text("SELECT status FROM experiment_runs"))) == "failed"
    before = await runner.progress(engine, run_id)
    assert before["done"] == 1 and before["failed"] == 1 and before["aborted"] == 2

    env2 = SimulatedEnvironment()
    assert await runner.resume_run(engine, env2, run_id) == 0
    assert env2.finished and env2.cleanups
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

    env = SimulatedEnvironment(hold=1.0)

    def jumping_wall() -> datetime:  # the jump starts when the first injection starts
        return datetime.now(UTC) + (timedelta(seconds=600) if env.calls else timedelta(0))

    monkeypatch.setattr(runner, "_wall", jumping_wall)
    monkeypatch.setattr(runner, "WATCHDOG_PERIOD", 0.1)
    run_id, code = await runner.run_plan(engine, env, write_plan(tmp_path), "detection", 1)
    assert code == 0
    counts = await runner.progress(engine, run_id)
    assert counts == {"done": 3, "aborted": 1}  # first attempt aborted, then re-queued and done
    assert len(env.calls) == 4


async def test_refused_runner_leaves_no_orphan_run(engine: AsyncEngine, tmp_path: Path) -> None:
    from app.analyzer.lock import acquire_singleton_lock

    held = await acquire_singleton_lock(engine, runner.EXPERIMENT_LOCK_KEY)
    assert held is not None
    try:
        run_id, code = await runner.run_plan(
            engine, SimulatedEnvironment(), write_plan(tmp_path), "detection", 1
        )
    finally:
        await held.close()
    assert (run_id, code) == (None, 3)
    async with engine.connect() as conn:
        assert await conn.scalar(text("SELECT count(*) FROM experiment_runs")) == 0


async def test_failed_injection_is_requeued_and_run_completes(
    engine: AsyncEngine, tmp_path: Path
) -> None:
    env = SimulatedEnvironment(fail_on_call=1)  # e.g. "fault did not start"
    run_id, code = await runner.run_plan(engine, env, write_plan(tmp_path), "detection", 1)
    assert code == 0
    assert await runner.progress(engine, run_id) == {"done": 3, "aborted": 1}  # type: ignore[arg-type]


async def test_resume_records_gap_and_fresh_run_start(engine: AsyncEngine, tmp_path: Path) -> None:
    run_id, code = await runner.run_plan(
        engine, AlwaysFailsAfterFirst(), write_plan(tmp_path), "detection", 2
    )
    assert code == 1
    assert await runner.resume_run(engine, SimulatedEnvironment(), run_id) == 0
    async with engine.connect() as conn:
        cfg = await conn.scalar(text("SELECT config FROM experiment_runs"))
        fin = await conn.scalar(text("SELECT finished_at FROM experiment_runs"))
    assert len(cfg["gaps"]) == 1 and cfg["gaps"][0]["start"] < cfg["gaps"][0]["end"]
    assert "preflight" in cfg and fin is not None


def test_eval_playbooks_differ_only_in_cooldown_and_rate_limit() -> None:
    import yaml

    from app.experiments import infra

    hashes = runner.generate_eval_playbooks()
    src = infra.REPO_ROOT / "deploy" / "playbooks"
    assert set(hashes) == {f.name for f in src.glob("*.yml")}
    for f in src.glob("*.yml"):
        orig = yaml.safe_load(f.read_text())
        gen = yaml.safe_load((infra.GENERATED_PLAYBOOKS / f.name).read_text())
        assert gen.pop("cooldown_seconds") == 0 and gen.pop("max_runs_per_hour") == 100
        orig.pop("cooldown_seconds")
        orig.pop("max_runs_per_hour")
        assert gen == orig  # nothing else (risk level, triggers, steps...) changed


class OneBadScenario(SimulatedEnvironment):
    """`db_leak` never starts (like the disk injection whose process marker was invisible)."""

    async def inject(self, sc):  # type: ignore[no-untyped-def]
        self.calls.append(sc.key)
        if sc.key == "db_leak":
            raise RuntimeError("fault did not start")
        await asyncio.sleep(self.hold)


async def test_injection_failing_twice_is_aborted_and_run_continues(
    engine: AsyncEngine, tmp_path: Path
) -> None:
    env = OneBadScenario()
    run_id, code = await runner.run_plan(engine, env, write_plan(tmp_path), "detection", 2)
    assert code == 0  # the run is NOT killed
    assert env.calls.count("db_leak") == 2 * runner.MAX_ATTEMPTS  # 2 repetitions x 2 attempts
    counts = await runner.progress(engine, run_id)  # type: ignore[arg-type]
    assert counts == {"done": 4, "aborted": 4}  # no `pending`/`failed` left behind
    async with engine.connect() as conn:
        status = await conn.scalar(text("SELECT status FROM experiment_runs"))
        reasons = (
            (
                await conn.execute(
                    text(
                        "SELECT error FROM fault_injections WHERE scenario_key = 'db_leak' "
                        "AND status = 'aborted'"
                    )
                )
            )
            .scalars()
            .all()
        )
    assert status == "completed"
    assert len(reasons) == 4 and all("fault did not start" in r for r in reasons)


async def test_different_injections_failing_in_a_row_still_stop_the_run(
    engine: AsyncEngine, tmp_path: Path
) -> None:
    run_id, code = await runner.run_plan(
        engine, AlwaysFailsAfterFirst(), write_plan(tmp_path), "detection", 2
    )
    assert code == 1 and run_id is not None
    async with engine.connect() as conn:
        keys = (
            (
                await conn.execute(
                    text(
                        "SELECT DISTINCT scenario_key, repetition FROM fault_injections "
                        "WHERE status IN ('aborted', 'failed')"
                    )
                )
            )
            .scalars()
            .all()
        )
    assert len(keys) >= runner.MAX_CONSECUTIVE_FAILURES  # three DIFFERENT injections failed


ONE_SCENARIO_PLAN = """
name: one
profile: normal
settle_seconds: 0
tolerance_seconds: 0
isolation: {scope: node, timeout_seconds: 30}
scenarios:
  - {key: web_cpu, node: web-01, kind: cpu, duration_seconds: 1, expected_rules: [cpu_high]}
"""


async def test_suspend_loop_on_one_injection_is_bounded(
    engine: AsyncEngine, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Repeated clock jumps re-queue the same injection forever (suspends never count as its
    own failures, and one injection never reaches the consecutive-failure breaker); the hard cap
    MAX_TOTAL_ATTEMPTS gives it up so the run completes."""
    from datetime import UTC, datetime, timedelta

    env = SimulatedEnvironment(hold=1.0)

    def skewed_wall() -> datetime:  # every attempt sees a NEW jump (the laptop keeps sleeping)
        return datetime.now(UTC) + timedelta(seconds=600 * len(env.calls))

    monkeypatch.setattr(runner, "_wall", skewed_wall)
    monkeypatch.setattr(runner, "WATCHDOG_PERIOD", 0.1)
    monkeypatch.setattr(runner, "MAX_TOTAL_ATTEMPTS", 3)
    plan = write_plan(tmp_path, ONE_SCENARIO_PLAN)
    run_id, code = await runner.run_plan(engine, env, plan, "detection", 1)
    assert code == 0
    assert await runner.progress(engine, run_id) == {"aborted": 3}  # type: ignore[arg-type]
    assert len(env.calls) == 3


async def test_level_shift_scenario_restores_the_profile_after_its_window(
    engine: AsyncEngine, tmp_path: Path
) -> None:
    body = PLAN_YAML.replace(
        "file_neg, node: file-01, kind: none, duration_seconds: 1",
        "file_neg, node: file-01, kind: none, duration_seconds: 1, profile: busy",
    )
    env = SimulatedEnvironment()
    _, code = await runner.run_plan(engine, env, write_plan(tmp_path, body), "detection", 1)
    assert code == 0
    # every scenario sets its own profile first; right after the `busy` window `normal` is restored
    i = env.profiles.index("busy")
    assert env.profiles[i + 1] == "normal"
    assert env.profiles.count("busy") == 1
    assert len(env.profiles) == 4  # 3 scenario starts + 1 restore
