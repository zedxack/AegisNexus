"""Assistant (ADR 0011): read-only `aegis_assistant` role + sessions, messages, proposals,
feedback and incident embeddings

The role is the ONLY identity the assistant's tools use. It gets column-level SELECT on exactly the
columns the tools read: no agent token hash, no IP address, no users / user_sessions, no action
output or approval fields, no audit details / actor / source IP. `default_transaction_read_only`
is on as a second layer (the grants already allow no writes).

Roles are cluster-wide, databases are not: the dev and test databases share one cluster, so the
role is created only when missing and downgrade revokes THIS database's grants but keeps the role.
The password comes from ASSISTANT_DB_PASSWORD (never from the migration file) and only its SCRAM
verifier is written into SQL; a new role without it stays NOLOGIN (`python -m app.cli assistant
db-role` applies a password set later); an existing role is then left unchanged.

Postgres image unchanged, no pgvector: vectors are real[] (brute-force cosine in Python).

Revision ID: 0010
Revises: 0009
Create Date: 2026-12-05
"""

from collections.abc import Sequence

from alembic import op
from app.assistant.dbrole import ROLE_NAME, alter_login_sql
from app.core.config import get_settings

revision: str = "0010"
down_revision: str | None = "0009"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

# table -> columns the tools may read (ADR 0011 s.4). Anything not listed is invisible to the role.
READ_GRANTS: dict[str, tuple[str, ...]] = {
    "servers": ("id", "hostname", "display_name", "role", "status", "last_seen_at", "is_active",
                "auto_remediation_paused"),
    "alerts": ("id", "server_id", "rule_key", "metric", "label", "severity", "detector", "state",
               "message", "observed_value", "threshold_value", "started_at", "resolved_at",
               "incident_id"),
    "incidents": ("id", "server_id", "title", "severity", "status", "detected_at",
                  "acknowledged_at", "resolved_at", "closed_at", "root_cause"),
    "actions": ("id", "incident_id", "playbook_id", "server_id", "alert_id", "status", "phase",
                "risk_level", "requested_at", "started_at", "finished_at", "reason"),
    "audit_logs": ("id", "ts", "actor_type", "action", "entity_type", "entity_id"),
    "metric_samples": ("server_id", "ts", "metric", "label", "value"),
    "playbooks": ("id", "key", "name", "risk_level", "enabled"),
    "incident_embeddings": ("incident_id", "model", "dim", "vec", "text_sha256"),
}  # fmt: skip


TABLES_DDL: tuple[str, ...] = (
    """
    CREATE TABLE assistant_sessions (
        id uuid PRIMARY KEY DEFAULT uuidv7(),
        user_id uuid REFERENCES users(id) ON DELETE CASCADE,
        actor text NOT NULL,
        role text NOT NULL CHECK (role IN ('viewer', 'operator', 'admin')),
        channel text NOT NULL CHECK (channel IN ('api', 'cli')),
        created_at timestamptz NOT NULL DEFAULT now(),
        last_activity_at timestamptz NOT NULL DEFAULT now()
    )
    """,
    """
    CREATE INDEX ix_assistant_sessions_actor ON assistant_sessions (actor, created_at)
    """,
    """
    CREATE TABLE assistant_messages (
        id uuid PRIMARY KEY DEFAULT uuidv7(),
        session_id uuid NOT NULL REFERENCES assistant_sessions(id) ON DELETE CASCADE,
        role text NOT NULL CHECK (role IN ('user', 'assistant')),
        content text NOT NULL,
        status text NOT NULL DEFAULT 'ok'
            CHECK (status IN ('ok', 'refused', 'timeout', 'error')),
        citations jsonb NOT NULL DEFAULT '[]'::jsonb,
        flags jsonb NOT NULL DEFAULT '[]'::jsonb,
        steps jsonb NOT NULL DEFAULT '[]'::jsonb,
        metrics jsonb NOT NULL DEFAULT '{}'::jsonb,
        answer_sha256 text,
        created_at timestamptz NOT NULL DEFAULT now()
    )
    """,
    """
    CREATE INDEX ix_assistant_messages_session ON assistant_messages (session_id, created_at)
    """,
    """
    CREATE TABLE assistant_proposals (
        id uuid PRIMARY KEY DEFAULT uuidv7(),
        session_id uuid NOT NULL REFERENCES assistant_sessions(id) ON DELETE CASCADE,
        message_id uuid REFERENCES assistant_messages(id) ON DELETE SET NULL,
        requested_by text NOT NULL,
        playbook_key text NOT NULL,
        hostname text NOT NULL,
        server_id uuid NOT NULL REFERENCES servers(id) ON DELETE CASCADE,
        alert_id uuid REFERENCES alerts(id) ON DELETE SET NULL,
        reason text NOT NULL,
        citations jsonb NOT NULL DEFAULT '[]'::jsonb,
        status text NOT NULL DEFAULT 'pending'
            CHECK (status IN ('pending', 'accepted', 'rejected', 'expired')),
        outcome text,
        action_id uuid REFERENCES actions(id) ON DELETE SET NULL,
        created_at timestamptz NOT NULL DEFAULT now(),
        expires_at timestamptz NOT NULL,
        decided_by text,
        decided_at timestamptz
    )
    """,
    """
    CREATE INDEX ix_assistant_proposals_status ON assistant_proposals (status, expires_at)
    """,
    """
    CREATE TABLE assistant_feedback (
        id uuid PRIMARY KEY DEFAULT uuidv7(),
        message_id uuid NOT NULL REFERENCES assistant_messages(id) ON DELETE CASCADE,
        actor text NOT NULL,
        rating text NOT NULL CHECK (rating IN ('up', 'down')),
        correction text,
        created_at timestamptz NOT NULL DEFAULT now(),
        UNIQUE (message_id, actor)
    )
    """,
    """
    CREATE TABLE incident_embeddings (
        incident_id uuid NOT NULL REFERENCES incidents(id) ON DELETE CASCADE,
        model text NOT NULL,
        dim integer NOT NULL CHECK (dim > 0),
        vec real[] NOT NULL,
        text_sha256 text NOT NULL,
        created_at timestamptz NOT NULL DEFAULT now(),
        PRIMARY KEY (incident_id, model),
        CONSTRAINT ck_incident_embeddings_dim CHECK (cardinality(vec) = dim)
    )
    """,
)


def _quote_literal(value: str) -> str:
    return "'" + value.replace("'", "''") + "'"


def upgrade() -> None:
    s = get_settings()
    role = s.assistant_db_user
    for statement in TABLES_DDL:  # asyncpg: one statement per execute
        op.execute(statement)
    if not ROLE_NAME.match(role):
        raise ValueError(f"invalid ASSISTANT_DB_USER {role!r}")
    # CREATE ROLE has no IF NOT EXISTS; the DO block keeps the migration idempotent per cluster.
    # A new role starts NOLOGIN; it can log in once a password is applied.
    op.execute(
        f"""
        DO $$ BEGIN
            IF NOT EXISTS (SELECT 1 FROM pg_roles WHERE rolname = {_quote_literal(role)}) THEN
                CREATE ROLE "{role}" NOLOGIN NOSUPERUSER NOCREATEDB NOCREATEROLE NOINHERIT;
            END IF;
        END $$
        """
    )
    # Only a SCRAM verifier reaches SQL (never the password). No password configured: the role
    # is left as it is (it is cluster-wide: one run without the variable must not lock out
    # another database's assistant).
    if s.assistant_db_password is not None:
        # driver SQL: the verifier contains ':' which text() would parse as a bind parameter
        op.get_bind().exec_driver_sql(
            alter_login_sql(role, s.assistant_db_password.get_secret_value())
        )
    op.execute(f'ALTER ROLE "{role}" SET default_transaction_read_only = on')
    op.execute(f"ALTER ROLE \"{role}\" SET statement_timeout = '10s'")
    op.execute(f'GRANT CONNECT ON DATABASE "{s.postgres_db}" TO "{role}"')
    op.execute(f'GRANT USAGE ON SCHEMA public TO "{role}"')
    for table, columns in READ_GRANTS.items():
        op.execute(f'GRANT SELECT ({", ".join(columns)}) ON {table} TO "{role}"')


def downgrade() -> None:
    s = get_settings()
    role = s.assistant_db_user
    for table in READ_GRANTS:
        if table != "incident_embeddings":
            op.execute(f'REVOKE ALL ON {table} FROM "{role}"')
    op.execute(f'REVOKE USAGE ON SCHEMA public FROM "{role}"')
    op.execute(f'REVOKE CONNECT ON DATABASE "{s.postgres_db}" FROM "{role}"')
    op.execute(
        "DROP TABLE incident_embeddings, assistant_feedback, assistant_proposals, "
        "assistant_messages, assistant_sessions"
    )
    # The role itself stays: it is shared by every database of the cluster (dev + test).
