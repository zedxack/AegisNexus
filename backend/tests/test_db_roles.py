"""Stage 12b (G10): least-privilege login roles per service (migration 0014).

The roles are tested for real: a connection of the owner does `SET ROLE <role>` before any
statement, so every privilege check is the role's own (SET ROLE drops the superuser's rights).
Three layers:
  1. the catalog: each role has EXACTLY the privileges of migration 0014's GRANTS, nothing else;
  2. denials: writes and secret reads a role must never do fail with InsufficientPrivilege;
  3. the real code paths of each process run under its role (analyzer cycle incl. the adaptive
     detectors, notifier; responder tick, approval; backend partition maintenance).
The backend's HTTP API is covered by re-running the API test modules under `aegis_backend`
(`make test-roles`, conftest AEGIS_TEST_APP_ROLE).
"""

import importlib.util
from collections.abc import AsyncIterator, Callable
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any

import httpx
import pytest
import pytest_asyncio
from sqlalchemy import event, text
from sqlalchemy.exc import DBAPIError, ProgrammingError
from sqlalchemy.ext.asyncio import AsyncEngine, create_async_engine
from sqlalchemy.pool import NullPool

from app.analyzer.adaptive.config import load_config
from app.analyzer.engine import run_cycle
from app.analyzer.notifier import process_outbox
from app.analyzer.rules import load_rules
from app.core.config import Settings, get_settings
from app.db.roles import ANALYZER_ROLE, BACKEND_ROLE, RESPONDER_ROLE, SERVICE_ROLES
from app.responder.approvals import decide
from app.responder.engine import tick
from app.responder.playbooks import LoadedPlaybook, Playbook, sync_playbooks
from app.services.maintenance import (
    mark_stale_servers_offline,
    run_ensure_partitions,
    run_expire_commands,
    run_prune,
)
from tests.helpers import add_samples, make_server
from tests.responder_helpers import (
    add_alert,
    add_server,
    agent_finishes,
    one_action,
    playbook_dict,
    settings_for,
    utcnow,
)

L3 = {  # as in test_responder.py
    "key": "kill_cpu_hog",
    "risk_level": "L3",
    "trigger": {"rule_keys": ["cpu_high"]},
    "steps": [{"type": "process.kill_top", "params": {"by": "cpu"}}],
    "approval_timeout_seconds": 600,
    "post_check": {"within_seconds": 120, "expect": "alert_resolved"},
}
DRY = {"dry_run": True, "target": {"pid": 4321, "name": "yes", "cpu_percent": 98.5, "rss_mb": 3.0}}
REPO = Path(__file__).resolve().parents[2]
RULES = load_rules(REPO / "deploy" / "rules" / "static.yml")


def _migration() -> Any:
    path = REPO / "backend" / "alembic" / "versions" / "0014_service_roles.py"
    spec = importlib.util.spec_from_file_location("m0014", path)
    assert spec and spec.loader
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


M = _migration()


def role_engine(role: str, pooled: bool = False) -> AsyncEngine:
    url = get_settings().database_url
    eng = create_async_engine(url) if pooled else create_async_engine(url, poolclass=NullPool)

    @event.listens_for(eng.sync_engine, "connect")
    def _set_role(dbapi_conn: Any, _: Any) -> None:
        cur = dbapi_conn.cursor()
        cur.execute(f'SET ROLE "{role}"')
        cur.close()
        dbapi_conn.commit()  # or the first rollback undoes SET ROLE

    return eng


@pytest_asyncio.fixture
async def as_role() -> AsyncIterator[Callable[[str], AsyncEngine]]:
    made: list[AsyncEngine] = []

    def make(role: str) -> AsyncEngine:
        made.append(role_engine(role))
        return made[-1]

    yield make
    for e in made:
        await e.dispose()


def denied(e: BaseException) -> bool:
    """SQLSTATE 42501 insufficient_privilege ("permission denied", "must be owner")."""
    return getattr(getattr(e, "orig", None), "sqlstate", None) == "42501"


async def expect_denied(eng: AsyncEngine, sql: str, params: dict[str, Any] | None = None) -> None:
    with pytest.raises((ProgrammingError, DBAPIError)) as ei:
        async with eng.begin() as conn:
            await conn.execute(text(sql), params or {})
    assert denied(ei.value), f"not a privilege error: {ei.value}"


# ------------------------------------------------------------------------------ 1. catalog


async def test_roles_are_plain_noinherit_logins_without_special_rights(engine: AsyncEngine) -> None:
    async with engine.connect() as c:
        rows = (
            await c.execute(
                text(
                    "SELECT rolname, rolsuper, rolcreatedb, rolcreaterole, rolinherit, "
                    "rolreplication, rolbypassrls FROM pg_roles WHERE rolname = ANY(:r)"
                ),
                {"r": list(SERVICE_ROLES)},
            )
        ).all()
        members = await c.scalar(
            text(
                "SELECT count(*) FROM pg_auth_members m JOIN pg_roles r ON r.oid = m.member "
                "WHERE r.rolname = ANY(:r)"
            ),
            {"r": list(SERVICE_ROLES)},
        )
    assert {r.rolname for r in rows} == set(SERVICE_ROLES)
    for r in rows:
        assert not any(
            (r.rolsuper, r.rolcreatedb, r.rolcreaterole, r.rolinherit, r.rolreplication,
             r.rolbypassrls)
        ), r  # fmt: skip
    assert members == 0  # member of no other role


async def test_each_role_has_exactly_the_migration_grants(engine: AsyncEngine) -> None:
    """Every table and view of the schema, every privilege, every column: what has_*_privilege
    says equals GRANTS (no extra table, no extra column, no TRUNCATE/REFERENCES/TRIGGER)."""
    async with engine.connect() as c:
        rels = (
            await c.execute(
                text(
                    "SELECT c.relname, c.relkind, c.relispartition FROM pg_class c "
                    "JOIN pg_namespace n ON n.oid = c.relnamespace "
                    "WHERE n.nspname = 'public' AND c.relkind IN ('r', 'p', 'v')"
                )
            )
        ).all()
        cols: dict[str, list[str]] = {}
        for t, col in await c.execute(
            text(
                "SELECT table_name, column_name FROM information_schema.columns "
                "WHERE table_schema = 'public'"
            )
        ):
            cols.setdefault(t, []).append(col)
        problems: list[tuple[Any, ...]] = []
        for role in SERVICE_ROLES:
            grants = M.GRANTS[role]
            for rel in rels:
                want = {} if rel.relispartition else grants.get(rel.relname, {})
                for priv in ("SELECT", "INSERT", "UPDATE", "DELETE", "TRUNCATE", "REFERENCES",
                             "TRIGGER"):  # fmt: skip
                    has_t = await c.scalar(
                        text("SELECT has_table_privilege(:r, :t, :p)"),
                        {"r": role, "t": f"public.{rel.relname}", "p": priv},
                    )
                    exp_t = priv in want and want[priv] is None
                    if has_t != exp_t:
                        problems.append((role, rel.relname, priv, "table", has_t))
                    if priv in ("SELECT", "INSERT", "UPDATE") and not exp_t:
                        exp_cols = set(want.get(priv) or ())
                        got = set()
                        for col in cols.get(rel.relname, []):
                            if await c.scalar(
                                text("SELECT has_column_privilege(:r, :t, :c, :p)"),
                                {"r": role, "t": f"public.{rel.relname}", "c": col, "p": priv},
                            ):
                                got.add(col)
                        if got != exp_cols:
                            problems.append((role, rel.relname, priv, sorted(got ^ exp_cols)))
    assert problems == []


async def test_only_the_backend_may_run_the_partition_functions(engine: AsyncEngine) -> None:
    async with engine.connect() as c:
        for sig in M.FUNCTION_SIGNATURES:
            for role in (*SERVICE_ROLES, get_settings().assistant_db_user):
                ok = await c.scalar(
                    text("SELECT has_function_privilege(:r, :f, 'EXECUTE')"), {"r": role, "f": sig}
                )
                assert ok == (role == BACKEND_ROLE), (role, sig)


# ------------------------------------------------------------------------------ 2. denials

DENIED: list[tuple[str, str]] = [
    # nobody creates or drops objects, empties tables or changes roles
    *[(r, "CREATE TABLE x_role_probe (i int)") for r in SERVICE_ROLES],
    *[(r, "DROP TABLE alerts") for r in SERVICE_ROLES],
    *[(r, "TRUNCATE audit_logs") for r in SERVICE_ROLES],
    *[(r, "ALTER ROLE aegis_backend SUPERUSER") for r in SERVICE_ROLES],
    *[(r, "CREATE ROLE x_role_probe") for r in SERVICE_ROLES],
    *[
        (r, "CREATE TABLE metric_samples_p20991231 PARTITION OF metric_samples FOR VALUES FROM "
            "('2099-12-31 00:00:00+00') TO ('2100-01-01 00:00:00+00')")
        for r in SERVICE_ROLES
    ],  # fmt: skip
    *[(r, "DELETE FROM audit_logs") for r in SERVICE_ROLES],
    # analyzer: no secrets, no users, no actions/commands
    (ANALYZER_ROLE, "SELECT agent_token_hash FROM servers"),
    (ANALYZER_ROLE, "SELECT id FROM users"),
    (ANALYZER_ROLE, "SELECT id FROM user_sessions"),
    (ANALYZER_ROLE, "INSERT INTO commands (server_id, type, params, created_by, expires_at) "
                    "SELECT id, 'service.restart', '{}', 'x', now() FROM servers LIMIT 1"),
    (ANALYZER_ROLE, "UPDATE actions SET status = 'succeeded'"),
    (ANALYZER_ROLE, "UPDATE servers SET is_active = false"),
    (ANALYZER_ROLE, "DELETE FROM metric_samples"),
    # responder: never a password / agent-token hash, never users' rows or the token itself
    (RESPONDER_ROLE, "SELECT password_hash FROM users"),
    (RESPONDER_ROLE, "SELECT agent_token_hash FROM servers"),
    (RESPONDER_ROLE, "UPDATE servers SET agent_token_hash = 'x'"),
    (RESPONDER_ROLE, "UPDATE users SET role = 'admin'"),
    (RESPONDER_ROLE, "INSERT INTO users (username, password_hash, role) "
                     "VALUES ('x', 'x', 'admin')"),
    (RESPONDER_ROLE, "UPDATE alerts SET state = 'resolved'"),
    (RESPONDER_ROLE, "SELECT token_hash FROM user_sessions"),
    # backend: users only via the CLI; no token rotation; metrics are append-only for it
    (BACKEND_ROLE, "INSERT INTO users (username, password_hash, role) VALUES ('x', 'x', 'admin')"),
    (BACKEND_ROLE, "UPDATE users SET role = 'admin'"),
    (BACKEND_ROLE, "UPDATE servers SET agent_token_hash = 'x'"),
    (BACKEND_ROLE, "INSERT INTO servers (hostname, agent_token_hash) VALUES ('x-01', 'x')"),
    (BACKEND_ROLE, "DELETE FROM metric_samples"),
    (BACKEND_ROLE, "UPDATE alerts SET state = 'resolved'"),
    (BACKEND_ROLE, "DELETE FROM detector_state"),
    (BACKEND_ROLE, "UPDATE playbooks SET enabled = false"),
    (BACKEND_ROLE, "SELECT telegram_chat_id FROM users"),
]  # fmt: skip


@pytest.mark.parametrize(("role", "sql"), DENIED)
async def test_forbidden_statement_is_refused(
    engine: AsyncEngine, as_role: Callable[[str], AsyncEngine], role: str, sql: str
) -> None:
    async with engine.begin() as c:
        await make_server(c, "deny-01")
    await expect_denied(as_role(role), sql)


async def test_the_owner_connection_is_not_used_by_set_role_probe(
    as_role: Callable[[str], AsyncEngine],
) -> None:
    """Sanity of the method: under SET ROLE the session really is the role, not a superuser."""
    async with as_role(ANALYZER_ROLE).connect() as c:
        who = (await c.execute(text("SELECT current_user, current_setting('is_superuser')"))).one()
    assert tuple(who) == (ANALYZER_ROLE, "off")


# ------------------------------------------------------------------------------ 3. real paths


async def test_backend_partition_maintenance_through_the_owner_functions(
    as_role: Callable[[str], AsyncEngine],
) -> None:
    be = as_role(BACKEND_ROLE)
    await run_ensure_partitions(be, 3)  # idempotent: today's partitions exist already
    async with be.connect() as c:
        n = await c.scalar(
            text(
                "SELECT count(*) FROM pg_inherits WHERE inhparent = 'metric_samples'::regclass "
                "AND inhrelid = to_regclass(:p)"
            ),
            {"p": f"metric_samples_p{datetime.now(UTC) + timedelta(days=3):%Y%m%d}"},
        )
    assert n == 1
    dropped = await run_prune(be, 30)  # runs as the backend (old test partitions may go)
    assert all(d.startswith("metric_samples_p") for d in dropped)
    with pytest.raises(DBAPIError, match="retention_days"):
        await run_prune(be, 1)  # never below the floor: recent data cannot be dropped
    with pytest.raises(DBAPIError, match="days_ahead"):
        await run_ensure_partitions(be, 400)


async def test_analyzer_cycle_runs_as_its_role(
    engine: AsyncEngine, as_role: Callable[[str], AsyncEngine]
) -> None:
    t0 = datetime.now(UTC).replace(microsecond=0)
    s = Settings(telegram_bot_token=None, telegram_chat_id="123")
    adaptive = load_config(
        REPO / "deploy" / "rules" / "adaptive.yml", frozenset(r.key for r in RULES)
    )
    async with engine.begin() as c:
        sid = await make_server(c, "role-01")
        await add_samples(c, sid, "cpu.percent", [95, 96, 97, 98, 99], end=t0)
        await add_samples(c, sid, "mem.percent", [40.0 + i % 3 for i in range(60)], end=t0)
    an = as_role(ANALYZER_ROLE)
    res = await run_cycle(an, RULES, s, t0, adaptive=adaptive)
    assert (res.fired, res.incidents_opened) == (1, 1)
    async with engine.connect() as c:
        states = await c.scalar(text("SELECT count(*) FROM detector_state WHERE server_id = :s"),
                                {"s": sid})  # fmt: skip
        pending = await c.scalar(
            text("SELECT count(*) FROM notifications WHERE status = 'pending'")
        )
    assert states and states > 0  # the adaptive detectors wrote their state (errors are swallowed)
    assert pending and pending > 0
    async with httpx.AsyncClient() as client:  # Telegram not configured: rows become `disabled`
        await process_outbox(an, s, client, t0)
    async with engine.connect() as c:
        left = await c.scalar(text("SELECT count(*) FROM notifications WHERE status = 'pending'"))
    assert left == 0
    # later cycles (resolve path, incident update) also run as the role
    await run_cycle(an, RULES, s, t0 + timedelta(seconds=15), adaptive=adaptive)


async def test_responder_tick_and_approval_run_as_their_roles(
    engine: AsyncEngine, as_role: Callable[[str], AsyncEngine]
) -> None:
    # L1 restart on service_down + L3 kill_cpu_hog on cpu_high (dry run, approval), one sync
    books = [
        LoadedPlaybook(Playbook.model_validate(playbook_dict(**o)), f"sha-{n}", None)  # type: ignore[arg-type]
        for n, o in enumerate(({}, L3))
    ]
    async with engine.begin() as c:
        await sync_playbooks(c, books)
    async with engine.begin() as c:
        await add_alert(c, await add_server(c), now=utcnow())
        await add_alert(c, await add_server(c, "web-02"), "cpu_high", "", "warning", now=utcnow())
        uid = await c.scalar(
            text(
                "INSERT INTO users (username, password_hash, role) "
                "VALUES ('role_op', 'x', 'operator') RETURNING id"
            )
        )
    s = settings_for()
    rs = as_role(RESPONDER_ROLE)
    assert (await tick(rs, s, utcnow())).created == 2
    l1 = await one_action(engine, risk_level="L1")
    await agent_finishes(engine, l1.id, output={"service": "nginx", "restarted": True})
    l3 = await one_action(engine, risk_level="L3")
    await agent_finishes(engine, l3.id, output=DRY)
    await tick(rs, s, utcnow())
    assert (await one_action(engine, risk_level="L1")).phase == "post_check"
    assert (await one_action(engine, risk_level="L3")).phase == "approval"
    # the web approval runs the same decide() under the backend role
    async with as_role(BACKEND_ROLE).begin() as c:
        out = await decide(
            c, s, utcnow(), l3.id, approve=True, actor_type="user", actor_id="role_op", user_id=uid
        )
    assert out.ok, out
    assert (await one_action(engine, risk_level="L3")).status == "running"


async def test_lockprobe_reads_pg_locks_as_a_service_role(
    as_role: Callable[[str], AsyncEngine],
) -> None:
    from app.lockprobe import held

    assert await held(424242, as_role(ANALYZER_ROLE)) is False


# ------------------------------------------------------------------------------ 4. reviewer (12b)


@pytest.mark.parametrize("pooled", [True, False])
async def test_set_role_survives_a_rollback(pooled: bool) -> None:
    """The asyncpg adapter opens a transaction for the connect hook: an uncommitted SET ROLE is
    undone by the first rollback and the session silently becomes the owner again."""
    eng = role_engine(BACKEND_ROLE, pooled=pooled)
    try:
        async with eng.connect() as c:
            await c.execute(text("SELECT 1"))
            await c.rollback()
            assert await c.scalar(text("SELECT current_user")) == BACKEND_ROLE
        async with eng.connect() as c:
            assert await c.scalar(text("SELECT current_user")) == BACKEND_ROLE
    finally:
        await eng.dispose()


# A harmless stand-in for an attack: it only REPORTS whose rights a shadow type would run with.
SHADOW = (
    "CREATE FUNCTION pg_temp.probe(pg_catalog.date) RETURNS boolean LANGUAGE plpgsql AS "
    "$$BEGIN IF current_user <> 'aegis_backend' THEN "
    "RAISE EXCEPTION 'shadow type ran as %', current_user; END IF; RETURN true; END$$",
    "CREATE DOMAIN pg_temp.date AS pg_catalog.date CHECK (pg_temp.probe(VALUE))",
)


async def test_a_temp_type_cannot_run_code_as_the_owner(engine: AsyncEngine) -> None:
    """SECURITY DEFINER + a search_path without pg_temp = the caller's temp types come first."""
    db = engine.url.database
    async with engine.begin() as c:  # isolate the search_path defence from the TEMPORARY revoke
        await c.execute(text(f'GRANT TEMPORARY ON DATABASE "{db}" TO {BACKEND_ROLE}'))
    be = role_engine(BACKEND_ROLE)
    try:
        async with be.connect() as c:
            for sql in SHADOW:
                await c.execute(text(sql))
            await c.execute(text("SELECT * FROM aegis_ensure_metric_partitions(0, 0)"))
            await c.execute(text("SELECT * FROM aegis_drop_old_metric_partitions(3650)"))
            await c.rollback()
    finally:
        await be.dispose()
        async with engine.begin() as c:
            await c.execute(text(f'REVOKE TEMPORARY ON DATABASE "{db}" FROM {BACKEND_ROLE}'))


@pytest.mark.parametrize("role", [BACKEND_ROLE, ANALYZER_ROLE, RESPONDER_ROLE])
async def test_service_roles_cannot_create_temp_objects(
    as_role: Callable[[str], AsyncEngine], role: str
) -> None:
    await expect_denied(as_role(role), "CREATE TEMPORARY TABLE nope (i int)")


async def test_backend_maintenance_loop_statements(
    engine: AsyncEngine, as_role: Callable[[str], AsyncEngine]
) -> None:
    async with engine.begin() as c:
        await make_server(c, "role-stale-01")
        await c.execute(
            text(
                "UPDATE servers SET status = 'online', last_seen_at = now() - interval '1 hour' "
                "WHERE hostname = 'role-stale-01'"
            )
        )
    be = as_role(BACKEND_ROLE)
    assert await mark_stale_servers_offline(be, 60) == ["role-stale-01"]
    await run_expire_commands(be)
