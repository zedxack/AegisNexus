"""Experiment runner (ADR 0007): executes a plan injection by injection, records the ground truth
in the DB, is resumable and runs only once at a time (PostgreSQL advisory lock).

The physical side (docker exec, responder reconfiguration) is behind the `Environment` protocol:
`DockerEnvironment` is the real testbed; tests use a clearly labelled SimulatedEnvironment.
"""

import asyncio
import hashlib
import json
import logging
import random
import subprocess
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any, Protocol
from uuid import UUID

import yaml
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncConnection, AsyncEngine

from app.analyzer.lock import acquire_singleton_lock
from app.core.config import Settings, get_settings
from app.experiments import infra, injector
from app.experiments.plan import Plan, Scenario, load_plan, plan_from_text
from app.responder.approvals import decide

log = logging.getLogger("aegisnexus.experiments")

EXPERIMENT_LOCK_KEY = 0x41656769734E7A  # one per process kind (analyzer ..4E78, responder ..4E79)
OPEN_INCIDENT = ("open", "acknowledged", "mitigating")


class RunnerError(Exception):
    pass


class Environment(Protocol):
    """Everything that touches the physical testbed."""

    async def preflight(self, plan: Plan, mode: str) -> dict[str, Any]: ...
    async def set_profile(self, profile: str) -> None: ...
    async def inject(self, sc: Scenario) -> None: ...  # holds the fault for sc.duration_seconds
    async def cleanup(self, node: str) -> None: ...
    async def finish(self) -> None: ...


class DockerEnvironment:
    """The real Docker testbed (`make testbed-up`, `make up`)."""

    async def preflight(self, plan: Plan, mode: str) -> dict[str, Any]:
        missing = [
            n
            for n in (*(infra.NODE_CONTAINER.format(node=x) for x in infra.SERVICES),
                      infra.LOADGEN_CONTAINER, "aegisnexus-analyzer-1")
            if not await infra.container_running(n)
        ]  # fmt: skip
        if missing:
            raise RunnerError(f"containers not running: {missing} (make up / make testbed-up)")
        generated = generate_eval_playbooks()
        await infra.configure_responder(mode)
        for c in ("aegisnexus-responder-1", "aegisnexus-analyzer-1"):
            if await infra.container_env_value(c, "TELEGRAM_BOT_TOKEN"):
                raise RunnerError(f"{c}: Telegram is still enabled in the evaluation profile")
        kill = await infra.container_env_value("aegisnexus-responder-1", "AUTOREMEDIATION_ENABLED")
        want = "true" if mode == "full" else "false"
        if kill != want:
            raise RunnerError(f"responder AUTOREMEDIATION_ENABLED={kill}, expected {want}")
        return {"responder_autoremediation_enabled": kill, "eval_playbooks_sha256": generated}

    async def set_profile(self, profile: str) -> None:
        await infra.set_load_profile(profile)

    async def inject(self, sc: Scenario) -> None:
        await injector.hold(sc)

    async def cleanup(self, node: str) -> None:
        await infra.cleanup_node(node)

    async def finish(self) -> None:
        await infra.restore_responder_defaults()


def generate_eval_playbooks() -> dict[str, str]:
    """Copy deploy/playbooks/*.yml to experiments/.generated/playbooks/ changing ONLY
    cooldown_seconds (0) and max_runs_per_hour (100). Returns sha256 per generated file."""
    src = infra.REPO_ROOT / "deploy" / "playbooks"
    infra.GENERATED_PLAYBOOKS.mkdir(parents=True, exist_ok=True)
    for old in infra.GENERATED_PLAYBOOKS.glob("*.yml"):
        old.unlink()
    out: dict[str, str] = {}
    for f in sorted(src.glob("*.yml")):
        doc = yaml.safe_load(f.read_text())
        doc["cooldown_seconds"] = 0
        doc["max_runs_per_hour"] = 100
        body = "# GENERATED for the evaluation profile (ADR 0007). Do not edit.\n" + yaml.safe_dump(
            doc, allow_unicode=True, sort_keys=False
        )
        (infra.GENERATED_PLAYBOOKS / f.name).write_text(body)
        out[f.name] = hashlib.sha256(body.encode()).hexdigest()
    return out


# ---------------------------------------------------------------------------- config snapshot


def _sha(path: Path) -> str | None:
    return hashlib.sha256(path.read_bytes()).hexdigest() if path.exists() else None


def _git(*args: str) -> str | None:
    try:
        r = subprocess.run(
            ["git", *args], cwd=infra.REPO_ROOT, capture_output=True, text=True, check=True
        )
        return r.stdout.strip()
    except (OSError, subprocess.CalledProcessError):
        return None


def build_config(
    plan: Plan, raw: str, sha: str, mode: str, settings: Settings, extra: dict[str, Any]
) -> dict[str, Any]:
    rules = infra.REPO_ROOT / "deploy" / "rules" / "static.yml"
    pbs = {
        f.name: _sha(f) for f in sorted((infra.REPO_ROOT / "deploy" / "playbooks").glob("*.yml"))
    }
    return {
        "plan_name": plan.name,
        "plan_sha256": sha,
        "plan_text": raw,
        "mode": mode,
        "load_profile": plan.profile,
        "settle_seconds": plan.settle_seconds,
        "tolerance_seconds": plan.tolerance_seconds,
        "operator_approval_seconds": plan.operator_approval_seconds if mode == "full" else None,
        "isolation": plan.isolation.model_dump(),
        "seed": int(sha[:8], 16),
        "rules_sha256": _sha(rules),
        "playbooks_sha256": pbs,
        "detector_versions": {
            "static": f"rules:{(_sha(rules) or '')[:12]}",
            "adaptive": None,
            "ml": None,
            "forecast": None,
        },
        "app_version": settings.app_version,
        "git_commit": _git("rev-parse", "HEAD"),
        "git_dirty": bool(_git("status", "--porcelain")),
        "synthetic": False,
        **extra,
    }


# ---------------------------------------------------------------------------- ordering


def order_sequence(seed: int, repeat: int, scenarios: list[Scenario]) -> list[tuple[int, Scenario]]:
    """Deterministic (seed) randomised order of every (repetition, scenario).

    Constraint: two consecutive injections avoid the same node whenever possible (also across
    repetition boundaries), so that the incident of one node can close (~5 min) while a scenario
    runs on another node instead of lengthening the run (isolation stays per node, ADR 0007
    section 6). Greedy: pick the node with the most remaining scenarios among those != the last
    node (ties random), then a random scenario of that node."""
    out: list[tuple[int, Scenario]] = []
    last: str | None = None
    for rep in range(1, repeat + 1):
        rng = random.Random(f"{seed}:{rep}")
        left = list(scenarios)
        while left:
            counts: dict[str, int] = {}
            for sc in left:
                counts[sc.node] = counts.get(sc.node, 0) + 1
            allowed = {n: c for n, c in counts.items() if n != last} or counts
            best = max(allowed.values())
            node = rng.choice(sorted(n for n, c in allowed.items() if c == best))
            pick = rng.choice([sc for sc in left if sc.node == node])
            left.remove(pick)
            out.append((rep, pick))
            last = node
    return out


# ---------------------------------------------------------------------------- DB helpers


async def create_run(
    engine: AsyncEngine, plan: Plan, mode: str, raw: str, sha: str, config: dict[str, Any],
    repeat: int, notes: str | None = None,
) -> UUID:  # fmt: skip
    seed = int(config["seed"])
    async with engine.begin() as conn:
        run_id = (
            await conn.execute(
                text(
                    "INSERT INTO experiment_runs (name, mode, plan_sha256, config, notes) "
                    "VALUES (:n, :m, :s, CAST(:c AS jsonb), :notes) RETURNING id"
                ),
                {
                    "n": plan.name,
                    "m": mode,
                    "s": sha,
                    "c": json.dumps({**config, "repeat": repeat}),
                    "notes": notes,
                },
            )
        ).scalar_one()
        for seq, (rep, sc) in enumerate(order_sequence(seed, repeat, plan.scenarios), start=1):
            await conn.execute(
                text(
                    "INSERT INTO fault_injections (run_id, seq, scenario_key, repetition, "
                    "node, kind, params, subtle, duration_seconds, expected_rules) VALUES "
                    "(:r, :q, :k, :rep, :node, :kind, CAST(:p AS jsonb), :sub, :d, :exp)"
                ),
                {
                    "r": run_id, "q": seq, "k": sc.key, "rep": rep, "node": sc.node,
                    "kind": sc.kind, "p": json.dumps(injector.effective_params(sc)),
                    "sub": sc.subtle, "d": sc.duration_seconds, "exp": sc.expected_rules,
                },
            )  # fmt: skip
    return run_id  # type: ignore[no-any-return]


@dataclass
class Pending:
    id: UUID
    seq: int
    scenario_key: str
    repetition: int
    node: str


async def next_pending(engine: AsyncEngine, run_id: UUID) -> Pending | None:
    async with engine.connect() as conn:
        r = (
            await conn.execute(
                text(
                    "SELECT id, seq, scenario_key, repetition, node FROM fault_injections "
                    "WHERE run_id = :r AND status = 'pending' ORDER BY seq LIMIT 1"
                ),
                {"r": run_id},
            )
        ).first()
    return None if r is None else Pending(r.id, r.seq, r.scenario_key, r.repetition, r.node)


async def progress(engine: AsyncEngine, run_id: UUID) -> dict[str, int]:
    async with engine.connect() as conn:
        rows = await conn.execute(
            text("SELECT status, count(*) c FROM fault_injections WHERE run_id = :r GROUP BY 1"),
            {"r": run_id},
        )
        return {r.status: r.c for r in rows}


# ---------------------------------------------------------------------------- isolation


async def node_is_clean(conn: AsyncConnection, nodes: list[str] | None, incident: bool) -> bool:
    """No firing alert (and, if `incident`, no open incident) on the given nodes (None = all)."""
    flt = "" if nodes is None else "AND s.hostname = ANY(:nodes)"
    params: dict[str, Any] = {} if nodes is None else {"nodes": nodes}
    n = await conn.scalar(
        text(
            "SELECT count(*) FROM alerts a JOIN servers s ON s.id = a.server_id "
            f"WHERE a.state = 'firing' {flt}"
        ),
        params,
    )
    if n:
        return False
    if incident:
        n = await conn.scalar(
            text(
                "SELECT count(*) FROM incidents i JOIN servers s ON s.id = i.server_id "
                f"WHERE i.status = ANY(:st) {flt}"
            ),
            {**params, "st": list(OPEN_INCIDENT)},
        )
        return not n
    return True


async def wait_until_clean(
    engine: AsyncEngine, plan: Plan, node: str, *, poll: float = 5.0
) -> float:
    """Isolation (ADR 0007 section 6.1). Returns the waited seconds; raises RunnerError."""
    nodes = [node] if plan.isolation.scope == "node" else None
    start = asyncio.get_running_loop().time()
    while True:
        async with engine.connect() as conn:
            if await node_is_clean(conn, nodes, plan.isolation.wait_incident_closed):
                return asyncio.get_running_loop().time() - start
        waited = asyncio.get_running_loop().time() - start
        if waited > plan.isolation.timeout_seconds:
            raise RunnerError(
                f"isolation timeout: {node} still has firing alerts/open incident after "
                f"{plan.isolation.timeout_seconds}s"
            )
        await asyncio.sleep(poll)


async def reset_circuit_breaker(engine: AsyncEngine, node: str) -> bool:
    async with engine.begin() as conn:
        r = await conn.execute(
            text(
                "UPDATE servers SET auto_remediation_paused = false, "
                "auto_remediation_resumed_at = now() "
                "WHERE hostname = :h AND auto_remediation_paused RETURNING id"
            ),
            {"h": node},
        )
        return r.first() is not None


# ---------------------------------------------------------------------------- operator (full)


async def simulated_operator(
    engine: AsyncEngine, node: str, delay: int, stop: asyncio.Event
) -> None:
    """Approves pending L3 actions of `node` `delay` seconds after they were requested
    (actor system:experiment-runner, visible in the audit log). ADR 0007 section 9."""
    settings = get_settings()
    while not stop.is_set():
        try:
            async with engine.begin() as conn:
                rows = (
                    await conn.execute(
                        text(
                            "SELECT x.id FROM actions x JOIN servers s ON s.id = x.server_id "
                            "WHERE s.hostname = :h AND x.status = 'pending_approval' "
                            "AND x.requested_at <= now() - make_interval(secs => :d)"
                        ),
                        {"h": node, "d": delay},
                    )
                ).all()
                for r in rows:
                    d = await decide(
                        conn, settings, datetime.now(UTC), r.id, approve=True,
                        actor_type="system", actor_id="experiment-runner",
                    )  # fmt: skip
                    log.info("simulated operator: approve %s -> %s", str(r.id)[:8], d.message)
        except Exception:
            log.exception("simulated operator failed (continuing)")
        try:
            await asyncio.wait_for(stop.wait(), 2.0)
        except TimeoutError:
            pass


# ---------------------------------------------------------------------------- one injection


async def execute_injection(
    engine: AsyncEngine, env: Environment, plan: Plan, mode: str, p: Pending
) -> None:
    sc = next(s for s in plan.scenarios if s.key == p.scenario_key)
    await env.cleanup(p.node)  # known-good starting point (also after a crash)
    waited = await wait_until_clean(engine, plan, p.node)
    resumed = await reset_circuit_breaker(engine, p.node)
    await asyncio.sleep(plan.settle_seconds)
    await env.set_profile(sc.profile or plan.profile)
    log.info(
        "[%d] %s rep %d on %s: isolation wait %.0fs, settle %ds%s",
        p.seq, sc.key, p.repetition, p.node, waited, plan.settle_seconds,
        ", circuit breaker reset" if resumed else "",
    )  # fmt: skip

    injected_at = datetime.now(UTC)
    async with engine.begin() as conn:
        await conn.execute(
            text(
                "UPDATE fault_injections SET status = 'running', injected_at = :t, "
                "params = params || CAST(:extra AS jsonb) WHERE id = :id"
            ),
            {
                "t": injected_at, "id": p.id,
                "extra": json.dumps({"isolation_wait_s": round(waited), "cb_reset": resumed}),
            },
        )  # fmt: skip
    stop = asyncio.Event()
    operator: asyncio.Task[None] | None = None
    if mode == "full" and plan.operator_approval_seconds is not None:
        operator = asyncio.create_task(
            simulated_operator(engine, p.node, plan.operator_approval_seconds, stop)
        )
    error: str | None = None
    try:
        await env.inject(sc)
    except asyncio.CancelledError:
        raise
    except Exception as e:
        error = f"{type(e).__name__}: {e}"
        log.exception("injection %s failed", sc.key)
    finally:
        stop.set()
        if operator is not None:
            await operator
        await asyncio.shield(env.cleanup(p.node))
        cleared_at = datetime.now(UTC)
        async with engine.begin() as conn:
            await conn.execute(
                text(
                    "UPDATE fault_injections SET cleared_at = :t, status = :s, error = :e "
                    "WHERE id = :id"
                ),
                {"t": cleared_at, "s": "failed" if error else "done", "e": error, "id": p.id},
            )
    if error:
        raise RunnerError(f"injection {sc.key} failed: {error}")


# ---------------------------------------------------------------------------- run / resume


async def _loop(engine: AsyncEngine, env: Environment, run_id: UUID) -> None:
    async with engine.connect() as conn:
        row = (
            await conn.execute(
                text("SELECT mode, config FROM experiment_runs WHERE id = :r"), {"r": run_id}
            )
        ).one()
    mode: str = row.mode
    plan = plan_from_text(row.config["plan_text"])
    while (p := await next_pending(engine, run_id)) is not None:
        await execute_injection(engine, env, plan, mode, p)
        counts = await progress(engine, run_id)
        log.info("progress: %s", counts)
    # Let the last alerts/incidents settle so that late alerts are attributed correctly.
    await asyncio.sleep(plan.tolerance_seconds)


async def _set_status(engine: AsyncEngine, run_id: UUID, status: str, note: str | None) -> None:
    finished = datetime.now(UTC) if status in ("completed", "failed", "interrupted") else None
    async with engine.begin() as conn:
        await conn.execute(
            text(
                "UPDATE experiment_runs SET status = :s, finished_at = :f, "
                "notes = COALESCE(:n, notes) WHERE id = :id"
            ),
            {"s": status, "f": finished, "n": note, "id": run_id},
        )


async def _guarded(
    engine: AsyncEngine, env: Environment, run_id: UUID, plan: Plan, mode: str
) -> int:
    lock = await acquire_singleton_lock(engine, EXPERIMENT_LOCK_KEY)
    if lock is None:
        log.error("another experiment runner holds the lock; exiting")
        return 3
    try:
        await env.preflight(plan, mode)
        await _set_status(engine, run_id, "running", None)
        await _loop(engine, env, run_id)
        await _set_status(engine, run_id, "completed", None)
        log.info("run %s completed: %s", run_id, await progress(engine, run_id))
        return 0
    except asyncio.CancelledError:
        await _set_status(engine, run_id, "interrupted", "interrupted by signal")
        raise
    except Exception as e:
        log.exception("run failed")
        await _set_status(engine, run_id, "failed", f"{type(e).__name__}: {e}")
        return 1
    finally:
        try:
            await asyncio.shield(env.finish())
        finally:
            await lock.close()


async def run_plan(
    engine: AsyncEngine, env: Environment, plan_path: Path, mode: str, repeat: int,
    notes: str | None = None,
) -> tuple[UUID, int]:  # fmt: skip
    plan, raw, sha = load_plan(plan_path)
    # Acquire the lock FIRST for a clear message, then create the run in the same process.
    config = build_config(plan, raw, sha, mode, get_settings(), {})
    run_id = await create_run(engine, plan, mode, raw, sha, config, repeat, notes)
    log.info("run %s created: plan=%s mode=%s repeat=%d", run_id, plan.name, mode, repeat)
    return run_id, await _guarded(engine, env, run_id, plan, mode)


async def resume_run(engine: AsyncEngine, env: Environment, run_id: UUID) -> int:
    async with engine.connect() as conn:
        row = (
            await conn.execute(
                text("SELECT mode, config, status FROM experiment_runs WHERE id = :r"),
                {"r": run_id},
            )
        ).first()
    if row is None:
        raise RunnerError(f"run {run_id} not found")
    plan = plan_from_text(row.config["plan_text"])
    lock_probe = await acquire_singleton_lock(engine, EXPERIMENT_LOCK_KEY)
    if lock_probe is None:
        log.error("another experiment runner holds the lock; exiting")
        return 3
    await lock_probe.close()  # _guarded takes it again; this was only a fast pre-check
    async with engine.begin() as conn:
        stale = (
            await conn.execute(
                text(
                    "UPDATE fault_injections SET status = 'aborted', "
                    "cleared_at = COALESCE(cleared_at, now()), "
                    "error = COALESCE(error, 'aborted by resume') "
                    "WHERE run_id = :r AND status IN ('running', 'failed') "
                    "RETURNING scenario_key, repetition, node, kind, params, subtle, "
                    "duration_seconds, expected_rules"
                ),
                {"r": run_id},
            )
        ).all()
        seq = await conn.scalar(
            text("SELECT COALESCE(max(seq), 0) FROM fault_injections WHERE run_id = :r"),
            {"r": run_id},
        )
        for s in stale:  # re-queue each aborted injection as a NEW pending row (ADR 0007 s.11)
            seq += 1
            await conn.execute(
                text(
                    "INSERT INTO fault_injections (run_id, seq, scenario_key, repetition, node, "
                    "kind, params, subtle, duration_seconds, expected_rules) VALUES (:r, :q, :k, "
                    ":rep, :node, :kind, CAST(:p AS jsonb), :sub, :d, :exp)"
                ),
                {
                    "r": run_id, "q": seq, "k": s.scenario_key, "rep": s.repetition,
                    "node": s.node, "kind": s.kind, "p": json.dumps(s.params), "sub": s.subtle,
                    "d": s.duration_seconds, "exp": s.expected_rules,
                },
            )  # fmt: skip
    if stale:
        log.warning("resume: %d unfinished injection(s) marked aborted and re-queued", len(stale))
    for node in {s.node for s in stale}:
        await env.cleanup(node)
    return await _guarded(engine, env, run_id, plan, row.mode)


def timedelta_s(seconds: float) -> timedelta:
    return timedelta(seconds=seconds)
