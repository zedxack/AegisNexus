from datetime import UTC, datetime

import pytest
from sqlalchemy import text
from sqlalchemy.exc import DBAPIError, IntegrityError
from sqlalchemy.ext.asyncio import AsyncEngine

from app.services.partitions import utc_today
from tests.helpers import make_server

ALERT_SQL = text(
    "INSERT INTO alerts (server_id, rule_key, metric, severity, detector, state, message, "
    "observed_value, fingerprint) "
    "VALUES (:s, 'cpu_high', 'cpu.percent', 'critical', 'static', :state, 'cpu high', 97.5, :fp)"
)


async def test_second_firing_alert_with_same_fingerprint_is_rejected(engine: AsyncEngine) -> None:
    async with engine.begin() as conn:
        sid = await make_server(conn)
        await conn.execute(ALERT_SQL, {"s": sid, "state": "firing", "fp": "fp-1"})
    with pytest.raises(IntegrityError, match="uq_alerts_fingerprint_firing"):
        async with engine.begin() as conn:
            await conn.execute(ALERT_SQL, {"s": sid, "state": "firing", "fp": "fp-1"})


async def test_new_firing_alert_allowed_after_resolve(engine: AsyncEngine) -> None:
    async with engine.begin() as conn:
        sid = await make_server(conn)
        await conn.execute(ALERT_SQL, {"s": sid, "state": "firing", "fp": "fp-2"})
        await conn.execute(
            text(
                "UPDATE alerts SET state = 'resolved', resolved_at = now() "
                "WHERE fingerprint = 'fp-2'"
            )
        )
        await conn.execute(ALERT_SQL, {"s": sid, "state": "firing", "fp": "fp-2"})
        # resolved duplicates of the same fingerprint are fine too
        await conn.execute(ALERT_SQL, {"s": sid, "state": "resolved", "fp": "fp-2"})
        n = await conn.scalar(text("SELECT count(*) FROM alerts WHERE fingerprint = 'fp-2'"))
    assert n == 3


async def test_audit_logs_reject_update_delete_and_truncate(engine: AsyncEngine) -> None:
    async with engine.begin() as conn:
        await conn.execute(
            text("INSERT INTO audit_logs (actor_type, action) VALUES ('system', 'test.insert')")
        )
    for stmt in (
        "UPDATE audit_logs SET action = 'tampered'",
        "DELETE FROM audit_logs",
        "TRUNCATE audit_logs",
    ):
        with pytest.raises(DBAPIError, match="audit_logs is append-only"):
            async with engine.begin() as conn:
                await conn.execute(text(stmt))
    async with engine.connect() as conn:
        n = await conn.scalar(text("SELECT count(*) FROM audit_logs WHERE action = 'test.insert'"))
    assert n >= 1


@pytest.mark.parametrize(
    ("sql", "constraint"),
    [
        (
            "INSERT INTO users (username, password_hash, role) VALUES ('u', 'h', 'root')",
            "ck_users_role",
        ),
        (
            "INSERT INTO servers (hostname, agent_token_hash, status) VALUES ('h', 't', 'bogus')",
            "ck_servers_status",
        ),
        (
            "INSERT INTO playbooks (key, name, risk_level, definition, source_sha256) "
            "VALUES ('k', 'n', 'L9', '{}', 'x')",
            "ck_playbooks_risk_level",
        ),
        (
            "INSERT INTO audit_logs (actor_type, action) VALUES ('alien', 'a')",
            "ck_audit_logs_actor_type",
        ),
    ],
)
async def test_check_constraints_reject_invalid_values(
    engine: AsyncEngine, sql: str, constraint: str
) -> None:
    with pytest.raises(IntegrityError, match=constraint):
        async with engine.begin() as conn:
            await conn.execute(text(sql))


async def test_check_constraints_on_dependent_tables(engine: AsyncEngine) -> None:
    now = datetime.now(UTC)
    async with engine.begin() as conn:
        sid = await make_server(conn)
        pid = await conn.scalar(
            text(
                "INSERT INTO playbooks (key, name, risk_level, definition, source_sha256) "
                "VALUES ('k', 'n', 'L1', '{}', 'x') RETURNING id"
            )
        )
    bad = [
        (
            "INSERT INTO incidents (server_id, title, severity, status, detected_at) "
            "VALUES (:s, 't', 'critical', 'exploded', :now)",
            "ck_incidents_status",
        ),
        (
            "INSERT INTO incidents (server_id, title, severity, detected_at) "
            "VALUES (:s, 't', 'apocalyptic', :now)",
            "ck_incidents_severity",
        ),
        (
            "INSERT INTO alerts (server_id, rule_key, metric, severity, detector, message, "
            "observed_value, fingerprint) VALUES (:s, 'r', 'm', 'info', 'magic', 'x', 1, 'f')",
            "ck_alerts_detector",
        ),
        (
            "INSERT INTO alerts (server_id, rule_key, metric, severity, detector, state, message, "
            "observed_value, fingerprint) "
            "VALUES (:s, 'r', 'm', 'info', 'static', 'zombie', 'x', 1, 'f')",
            "ck_alerts_state",
        ),
        (
            "INSERT INTO actions (playbook_id, server_id, status) VALUES (:p, :s, 'vibing')",
            "ck_actions_status",
        ),
    ]
    for sql, constraint in bad:
        with pytest.raises(IntegrityError, match=constraint):
            async with engine.begin() as conn:
                await conn.execute(text(sql), {"s": sid, "p": pid, "now": now})


async def test_deleting_server_cascades_to_metric_samples(engine: AsyncEngine) -> None:
    ts = datetime(*utc_today().timetuple()[:3], 12, tzinfo=UTC)
    async with engine.begin() as conn:
        keep = await make_server(conn, "keep")
        gone = await make_server(conn, "gone")
        for sid in (keep, gone):
            await conn.execute(
                text(
                    "INSERT INTO metric_samples (server_id, ts, metric, label, value) "
                    "VALUES (:s, :ts, 'disk.used_percent', '/', 42), "
                    "(:s, :ts, 'cpu.percent', '', 7)"
                ),
                {"s": sid, "ts": ts},
            )
    async with engine.begin() as conn:
        await conn.execute(text("DELETE FROM servers WHERE id = :s"), {"s": gone})
        left_gone = await conn.scalar(
            text("SELECT count(*) FROM metric_samples WHERE server_id = :s"), {"s": gone}
        )
        left_keep = await conn.scalar(
            text("SELECT count(*) FROM metric_samples WHERE server_id = :s"), {"s": keep}
        )
    assert left_gone == 0
    assert left_keep == 2
