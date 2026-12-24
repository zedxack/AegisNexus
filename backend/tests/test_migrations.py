import asyncio

from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncEngine

from alembic import command
from tests.conftest import alembic_config, ensure_test_partitions

EXPECTED_TABLES = {
    "users",
    "servers",
    "metric_samples",
    "alerts",
    "incidents",
    "playbooks",
    "actions",
    "audit_logs",
    "notifications",
    "commands",
    "experiment_runs",
    "fault_injections",
    "detector_state",
    "assistant_sessions",
    "telegram_links",
    "telegram_link_codes",
    "assistant_knowledge",
    "assistant_messages",
    "assistant_proposals",
    "assistant_feedback",
    "incident_embeddings",
}


async def _tables(engine: AsyncEngine) -> set[str]:
    async with engine.connect() as conn:
        rows = await conn.execute(
            text(
                "SELECT c.relname FROM pg_class c JOIN pg_namespace n ON n.oid = c.relnamespace "
                "WHERE n.nspname = 'public' AND c.relkind IN ('r', 'p') AND NOT c.relispartition"
            )
        )
        return {r[0] for r in rows}


async def test_upgrade_downgrade_upgrade_round_trip(engine: AsyncEngine) -> None:
    cfg = alembic_config()
    # Alembic's env.py uses asyncio.run(), so run it in a worker thread (no running loop there).
    assert EXPECTED_TABLES <= await _tables(engine)

    await asyncio.to_thread(command.downgrade, cfg, "base")
    assert not (EXPECTED_TABLES & await _tables(engine))
    async with engine.connect() as conn:
        # the role is cluster-wide (shared with the dev database): downgrade keeps it
        assert await conn.scalar(text("SELECT 1 FROM pg_roles WHERE rolname = 'aegis_assistant'"))

    await asyncio.to_thread(command.upgrade, cfg, "head")
    assert EXPECTED_TABLES <= await _tables(engine)

    async with engine.connect() as conn:
        n = await conn.scalar(
            text("SELECT count(*) FROM pg_inherits WHERE inhparent = 'metric_samples'::regclass")
        )
    assert n == 4  # today .. today+3
    # The rebuilt schema starts today: without this, later tests that write "a few minutes ago"
    # fail just after 00:00 UTC (seen in CI on 2026-12-23).
    await ensure_test_partitions()
