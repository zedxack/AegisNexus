"""Helpers for the experiment tests.

SYNTHETIC: `SimulatedEnvironment` performs no physical fault injection and the report fixtures
contain made-up alerts. They exist to test the runner state machine and the report maths; their
output must never be presented as a measurement (config.synthetic = true marks such runs).
"""

import asyncio
import json
from datetime import datetime
from typing import Any
from uuid import UUID

from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncConnection

from app.experiments.plan import Plan, Scenario


class SimulatedEnvironment:
    def __init__(self, fail_on_call: int | None = None, hold: float = 0.05) -> None:
        self.calls: list[str] = []
        self.cleanups: list[str] = []
        self.profiles: list[str] = []
        self.fail_on_call = fail_on_call
        self.hold = hold
        self.finished = False

    async def preflight(self, plan: Plan, mode: str) -> dict[str, Any]:
        return {}

    async def set_profile(self, profile: str) -> None:
        self.profiles.append(profile)

    async def inject(self, sc: Scenario) -> None:
        self.calls.append(sc.key)
        if self.fail_on_call is not None and len(self.calls) == self.fail_on_call:
            raise RuntimeError("simulated crash")
        await asyncio.sleep(self.hold)

    async def cleanup(self, node: str) -> None:
        self.cleanups.append(node)

    async def finish(self) -> None:
        self.finished = True


PLAN_YAML = """
name: unit
profile: normal
settle_seconds: 0
tolerance_seconds: 0
isolation: {scope: node, timeout_seconds: 30}
scenarios:
  - {key: web_cpu, node: web-01, kind: cpu, duration_seconds: 1, expected_rules: [cpu_high]}
  - {key: db_leak, node: db-01, kind: mem-leak, duration_seconds: 1, subtle: true}
  - {key: file_neg, node: file-01, kind: none, duration_seconds: 1}
"""


async def make_playbook(conn: AsyncConnection, key: str = "pb") -> UUID:
    return (
        await conn.execute(
            text(
                "INSERT INTO playbooks (key, name, risk_level, definition, source_sha256) "
                "VALUES (:k, :k, 'L1', '{}'::jsonb, 'x') RETURNING id"
            ),
            {"k": key},
        )
    ).scalar_one()


async def add_alert(
    conn: AsyncConnection, server_id: UUID, start: datetime, resolved: datetime | None,
    rule: str = "cpu_high", label: str = "",
) -> UUID:  # fmt: skip
    return (
        await conn.execute(
            text(
                "INSERT INTO alerts (server_id, rule_key, metric, label, severity, detector, "
                "state, message, observed_value, fingerprint, started_at, resolved_at) VALUES "
                "(:s, :r, 'm', :l, 'warning', 'static', :st, 'm', 1, :fp, :a, :b) RETURNING id"
            ),
            {
                "s": server_id, "r": rule, "l": label, "st": "resolved" if resolved else "firing",
                "fp": f"{server_id}:{rule}:{label}:{start.isoformat()}", "a": start, "b": resolved,
            },
        )
    ).scalar_one()  # fmt: skip


async def add_run(
    conn: AsyncConnection, started: datetime, finished: datetime, config: dict[str, Any]
) -> UUID:
    return (
        await conn.execute(
            text(
                "INSERT INTO experiment_runs (name, mode, plan_sha256, config, started_at, "
                "finished_at, status) VALUES ('synthetic', 'full', 'x', CAST(:c AS jsonb), :a, "
                ":b, 'completed') RETURNING id"
            ),
            {"c": json.dumps(config), "a": started, "b": finished},
        )
    ).scalar_one()


async def add_injection(
    conn: AsyncConnection, run_id: UUID, seq: int, key: str, rep: int, node: str, kind: str,
    at: datetime, cleared: datetime, dur: int, *, subtle: bool = False, status: str = "done",
    expected: list[str] | None = None,
) -> None:  # fmt: skip
    await conn.execute(
        text(
            "INSERT INTO fault_injections (run_id, seq, scenario_key, repetition, node, kind, "
            "subtle, duration_seconds, injected_at, cleared_at, expected_rules, status) VALUES "
            "(:r, :q, :k, :rep, :n, :kind, :sub, :d, :a, :b, :e, :st)"
        ),
        {
            "r": run_id, "q": seq, "k": key, "rep": rep, "n": node, "kind": kind, "sub": subtle,
            "d": dur, "a": at, "b": cleared, "e": expected or [], "st": status,
        },
    )  # fmt: skip
