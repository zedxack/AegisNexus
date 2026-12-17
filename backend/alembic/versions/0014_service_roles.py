"""Least-privilege login roles per service (Stage 12b, docs/security.md G10)

Until now backend, analyzer and responder connected as the owner `aegis` (a superuser). From this
revision each long-running service has its own role with ONLY the privileges its code uses
(derived statement by statement from the SQL of each process: docs/security.md s.7):

* `aegis_backend`   - FastAPI (dashboard API, agent ingest/commands, maintenance loop, assistant
                      sessions); the agent-token / password / session-hash columns it needs to
                      authenticate. No INSERT on users, no token rotation (those are the CLI's).
* `aegis_analyzer`  - reads metrics, writes alerts / incidents / notifications / detector state.
                      Never sees users, sessions or token hashes.
* `aegis_responder` - playbooks, actions, queues commands, approvals (Telegram), the assistant's
                      Telegram channel. Never sees password or agent-token hashes.

The owner (`aegis`) stays the owner of every object and is used only by one-shot containers
(`migrate`, `cli`) and host tools (tests, experiments, backups). Partition DDL needs ownership of
`metric_samples`, so the backend's maintenance loop calls two SECURITY DEFINER functions with fixed
bounds instead (it cannot create arbitrary tables or drop recent data).

Roles are cluster-wide: created only when missing (NOLOGIN until a password is applied by
`python -m app.db.roles sync`, which the migrate service runs after this); downgrade revokes this
database's grants and keeps the roles. Every later migration that adds a table must grant it here
explicitly (there are no default privileges): tests/test_db_roles.py compares the catalog with
GRANTS below.

Revision ID: 0014
Revises: 0013
Create Date: 2026-12-11
"""

from collections.abc import Sequence

from alembic import op
from app.core.config import get_settings

revision: str = "0014"
down_revision: str | None = "0013"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

ROLES = ("aegis_backend", "aegis_analyzer", "aegis_responder")

_SERVER_NO_SECRET = (
    "id", "hostname", "display_name", "ip_address", "role", "os_info", "agent_version", "status",
    "last_seen_at", "is_active", "created_at", "updated_at", "auto_remediation_paused",
    "auto_remediation_paused_at", "auto_remediation_paused_reason", "auto_remediation_resumed_at",
)  # fmt: skip
_PAUSE = ("auto_remediation_paused", "auto_remediation_paused_at", "auto_remediation_paused_reason")

# role -> table -> privilege -> None (whole table) or the columns. Privileges not listed: none.
Grant = dict[str, tuple[str, ...] | None]
GRANTS: dict[str, dict[str, Grant]] = {
    "aegis_backend": {
        # ingest + agent commands authenticate by agent_token_hash; heartbeat / offline / pause
        "servers": {"SELECT": None,
                    "UPDATE": ("last_seen_at", "updated_at", "agent_version", "status", *_PAUSE)},
        # login (password check + argon2 rehash); users are created by the CLI only
        "users": {"SELECT": ("id", "username", "role", "password_hash", "is_active", "created_at"),
                  "UPDATE": ("password_hash",)},
        "user_sessions": {"SELECT": None, "INSERT": None, "DELETE": None},
        "metric_samples": {"SELECT": None, "INSERT": None},
        "alerts": {"SELECT": None},
        "incidents": {"SELECT": None, "UPDATE": ("watch_until", "updated_at")},
        # approvals (decide) and accepted assistant proposals use the responder's own path
        "actions": {"SELECT": None, "INSERT": None, "UPDATE": None},
        "commands": {"SELECT": None, "INSERT": None, "UPDATE": None},
        "playbooks": {"SELECT": None},
        "notifications": {"INSERT": None},
        "audit_logs": {"SELECT": None, "INSERT": None},
        "runtime_settings": {"SELECT": None, "INSERT": None, "UPDATE": None},
        "detector_state": {"SELECT": None},
        "experiment_runs": {"SELECT": None},
        "assistant_sessions": {"SELECT": None, "INSERT": None, "UPDATE": None, "DELETE": None},
        "assistant_messages": {"SELECT": None, "INSERT": None},
        "assistant_proposals": {"SELECT": None, "INSERT": None, "UPDATE": None},
        "assistant_feedback": {"SELECT": None, "INSERT": None, "UPDATE": None},
        "assistant_knowledge": {"SELECT": None, "INSERT": None, "UPDATE": None, "DELETE": None},
        "telegram_links": {"SELECT": None, "DELETE": None},
        "telegram_link_codes": {"SELECT": None, "INSERT": None, "UPDATE": None, "DELETE": None},
    },
    "aegis_analyzer": {
        "servers": {"SELECT": _SERVER_NO_SECRET},
        "metric_samples": {"SELECT": None},
        "alerts": {"SELECT": None, "INSERT": None, "UPDATE": None},
        "incidents": {"SELECT": None, "INSERT": None, "UPDATE": None},
        "notifications": {"SELECT": None, "INSERT": None, "UPDATE": None},
        "audit_logs": {"SELECT": None, "INSERT": None},
        "detector_state": {"SELECT": None, "INSERT": None, "UPDATE": None, "DELETE": None},
    },
    "aegis_responder": {
        "servers": {"SELECT": _SERVER_NO_SECRET, "UPDATE": _PAUSE},
        # approvals over Telegram: the linked chat id and role; never the password hash
        "users": {"SELECT": ("id", "username", "role", "telegram_chat_id", "is_active")},
        "metric_samples": {"SELECT": None},
        "alerts": {"SELECT": None},
        "incidents": {"SELECT": None},
        "actions": {"SELECT": None, "INSERT": None, "UPDATE": None},
        "commands": {"SELECT": None, "INSERT": None},
        "playbooks": {"SELECT": None, "INSERT": None, "UPDATE": None},
        "notifications": {"INSERT": None},
        "audit_logs": {"SELECT": None, "INSERT": None},
        "runtime_settings": {"SELECT": None, "INSERT": None, "UPDATE": None},
        "experiment_runs": {"SELECT": None},
        "assistant_sessions": {"SELECT": None, "INSERT": None, "UPDATE": None},
        "assistant_messages": {"SELECT": None, "INSERT": None},
        "assistant_proposals": {"SELECT": None, "INSERT": None, "UPDATE": None},
        "assistant_feedback": {"SELECT": None, "INSERT": None, "UPDATE": None},
        "telegram_links": {"SELECT": None, "INSERT": None, "DELETE": None},
        "telegram_link_codes": {"SELECT": None, "DELETE": None},
    },
}  # fmt: skip

# Partition maintenance for the backend (owner's rights, fixed bounds, UTC "today" from the server
# clock: the caller cannot choose the day). Drop: at least MIN_RETENTION_DAYS of data always stay.
MIN_RETENTION_DAYS = 7
FUNCTIONS = (
    """
    CREATE FUNCTION aegis_ensure_metric_partitions(days_ahead integer, days_back integer)
    RETURNS SETOF text LANGUAGE plpgsql SECURITY DEFINER SET search_path = pg_catalog, public
    AS $fn$
    DECLARE
        first_day date;
        d date;
        part text;
    BEGIN
        IF days_ahead IS NULL OR days_back IS NULL OR days_ahead NOT BETWEEN 0 AND 14
           OR days_back NOT BETWEEN 0 AND 2 THEN
            RAISE EXCEPTION 'days_ahead must be 0..14 and days_back 0..2';
        END IF;
        first_day := (now() AT TIME ZONE 'UTC')::date - days_back;
        FOR i IN 0 .. days_back + days_ahead LOOP
            d := first_day + i;
            part := 'metric_samples_p' || to_char(d, 'YYYYMMDD');
            IF to_regclass('public.' || part) IS NULL THEN
                EXECUTE format(
                    'CREATE TABLE public.%I PARTITION OF public.metric_samples '
                    'FOR VALUES FROM (%L) TO (%L)',
                    part, d::text || ' 00:00:00+00', (d + 1)::text || ' 00:00:00+00');
                RETURN NEXT part;
            END IF;
        END LOOP;
    END
    $fn$
    """,
    f"""
    CREATE FUNCTION aegis_drop_old_metric_partitions(retention_days integer)
    RETURNS SETOF text LANGUAGE plpgsql SECURITY DEFINER SET search_path = pg_catalog, public
    AS $fn$
    DECLARE
        r record;
        upper_bound timestamptz;
        cutoff timestamptz;
    BEGIN
        IF retention_days IS NULL OR retention_days < {MIN_RETENTION_DAYS} THEN
            RAISE EXCEPTION 'retention_days must be >= {MIN_RETENTION_DAYS}';
        END IF;
        cutoff := (date_trunc('day', now() AT TIME ZONE 'UTC') AT TIME ZONE 'UTC')
                  - make_interval(days => retention_days);
        FOR r IN
            SELECT c.relname, pg_get_expr(c.relpartbound, c.oid) AS bound
              FROM pg_inherits i JOIN pg_class c ON c.oid = i.inhrelid
             WHERE i.inhparent = 'public.metric_samples'::regclass
             ORDER BY c.relname
        LOOP
            CONTINUE WHEN r.bound !~ 'TO \\(''[^'']+''\\)';
            upper_bound := (regexp_match(r.bound, 'TO \\(''([^'']+)''\\)'))[1]::timestamptz;
            IF upper_bound <= cutoff THEN
                EXECUTE format('DROP TABLE public.%I', r.relname);
                RETURN NEXT r.relname;
            END IF;
        END LOOP;
    END
    $fn$
    """,
)
FUNCTION_SIGNATURES = (
    "aegis_ensure_metric_partitions(integer, integer)",
    "aegis_drop_old_metric_partitions(integer)",
)


def _grant_sql(role: str, table: str, priv: str, cols: tuple[str, ...] | None) -> str:
    on = f"{priv} ({', '.join(cols)})" if cols else priv
    return f'GRANT {on} ON {table} TO "{role}"'


def upgrade() -> None:
    db = get_settings().postgres_db
    for role in ROLES:
        op.execute(
            f"""
            DO $$ BEGIN
                IF NOT EXISTS (SELECT 1 FROM pg_roles WHERE rolname = '{role}') THEN
                    CREATE ROLE "{role}" NOLOGIN NOSUPERUSER NOCREATEDB NOCREATEROLE NOINHERIT
                        NOREPLICATION NOBYPASSRLS;
                END IF;
            END $$
            """
        )
        op.execute(f'GRANT CONNECT ON DATABASE "{db}" TO "{role}"')
        op.execute(f'GRANT USAGE ON SCHEMA public TO "{role}"')
        for table, privs in GRANTS[role].items():
            for priv, cols in privs.items():
                op.execute(_grant_sql(role, table, priv, cols))
    for fn in FUNCTIONS:
        op.execute(fn)
    for sig in FUNCTION_SIGNATURES:
        op.execute(f"REVOKE ALL ON FUNCTION {sig} FROM PUBLIC")
        op.execute(f'GRANT EXECUTE ON FUNCTION {sig} TO "aegis_backend"')


def downgrade() -> None:
    db = get_settings().postgres_db
    for sig in FUNCTION_SIGNATURES:
        op.execute(f"DROP FUNCTION {sig}")
    for role in ROLES:
        for table in GRANTS[role]:
            op.execute(f'REVOKE ALL ON {table} FROM "{role}"')
        op.execute(f'REVOKE USAGE ON SCHEMA public FROM "{role}"')
        op.execute(f'REVOKE CONNECT ON DATABASE "{db}" FROM "{role}"')
    # The roles stay: they are shared by every database of the cluster (dev + test).
