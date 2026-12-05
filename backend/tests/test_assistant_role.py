"""The read-only `aegis_assistant` role (migration 0010): it can read exactly the granted columns,
nothing secret, and can write nowhere (read-only transactions AND no write grants)."""

import pytest
from sqlalchemy import text
from sqlalchemy.exc import DBAPIError
from sqlalchemy.ext.asyncio import AsyncEngine

from tests.assistant_helpers import ro_conn, seed


async def test_role_settings(engine: AsyncEngine) -> None:
    async with engine.connect() as conn:
        r = (
            await conn.execute(
                text(
                    "SELECT rolsuper, rolcreaterole, rolcreatedb, rolcanlogin, rolconfig "
                    "FROM pg_roles WHERE rolname = 'aegis_assistant'"
                )
            )
        ).one()
    assert (r.rolsuper, r.rolcreaterole, r.rolcreatedb, r.rolcanlogin) == (
        False,
        False,
        False,
        True,
    )
    assert "default_transaction_read_only=on" in r.rolconfig
    async with ro_conn() as ro:
        assert await ro.scalar(text("SHOW default_transaction_read_only")) == "on"
        assert await ro.scalar(text("SELECT current_user")) == "aegis_assistant"


async def test_reads_granted_columns(engine: AsyncEngine) -> None:
    s = await seed(engine)
    async with ro_conn() as ro:
        host = await ro.scalar(text("SELECT hostname FROM servers WHERE id = :i"), {"i": s.web})
        assert host == "web-01"
        n = await ro.scalar(text("SELECT count(id) FROM alerts WHERE state = 'firing'"))
        assert n == 2


@pytest.mark.parametrize(
    "sql",
    [
        "SELECT agent_token_hash FROM servers",
        "SELECT ip_address FROM servers",
        "SELECT * FROM servers",
        "SELECT username FROM users",
        "SELECT password_hash FROM users",
        "SELECT id FROM user_sessions",
        "SELECT details FROM audit_logs",
        "SELECT actor_id FROM audit_logs",
        "SELECT output FROM actions",
        "SELECT approval_text FROM actions",
        "SELECT definition FROM playbooks",
        "SELECT params FROM commands",
        "SELECT content FROM assistant_messages",
        "SELECT count(*) FROM runtime_settings",
        "SELECT count(*) FROM experiment_runs",
    ],
)
async def test_secret_and_unneeded_columns_are_invisible(engine: AsyncEngine, sql: str) -> None:
    async with ro_conn() as ro:
        with pytest.raises(DBAPIError, match="permission denied"):
            await ro.execute(text(sql))


@pytest.mark.parametrize(
    "sql",
    [
        "INSERT INTO assistant_proposals (session_id, requested_by, playbook_key, hostname, "
        "server_id, reason, expires_at) SELECT gen_random_uuid(), 'x', 'k', 'h', id, 'r', now() "
        "FROM servers LIMIT 1",
        "UPDATE alerts SET state = 'resolved'",
        "DELETE FROM incident_embeddings",
        "INSERT INTO incident_embeddings (incident_id, model, dim, vec, text_sha256) "
        "SELECT id, 'm', 1, '{1}', 'h' FROM incidents LIMIT 1",
        "UPDATE servers SET status = 'maintenance'",
    ],
)
async def test_writes_are_refused_twice(engine: AsyncEngine, sql: str) -> None:
    """Layer 1: the role's transactions are read-only. Layer 2: even in a read-write
    transaction it has no write privilege at all."""
    await seed(engine)
    async with ro_conn() as ro:
        with pytest.raises(DBAPIError, match="read-only transaction"):
            await ro.execute(text(sql))
        await ro.rollback()
        await ro.execute(text("SET TRANSACTION READ WRITE"))
        with pytest.raises(DBAPIError, match="permission denied"):
            await ro.execute(text(sql))
