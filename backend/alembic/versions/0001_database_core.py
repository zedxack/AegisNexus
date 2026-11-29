"""database core: users, servers, metric_samples (partitioned), alerts, incidents,
playbooks, actions, audit_logs

Revision ID: 0001
Revises:
Create Date: 2026-11-29
"""

from collections.abc import Sequence
from datetime import UTC, datetime, timedelta

from alembic import op

revision: str = "0001"
down_revision: str | None = None
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

INITIAL_PARTITION_DAYS_AHEAD = 3


def upgrade() -> None:
    op.execute("""
        CREATE TABLE users (
            id uuid PRIMARY KEY DEFAULT uuidv7(),
            username text NOT NULL UNIQUE,
            password_hash text NOT NULL,
            role text NOT NULL,
            telegram_chat_id bigint UNIQUE,
            is_active boolean NOT NULL DEFAULT true,
            created_at timestamptz NOT NULL DEFAULT now(),
            CONSTRAINT ck_users_role CHECK (role IN ('admin', 'operator', 'viewer'))
        )
    """)

    op.execute("""
        CREATE TABLE servers (
            id uuid PRIMARY KEY DEFAULT uuidv7(),
            hostname text NOT NULL UNIQUE,
            display_name text,
            ip_address inet,
            role text,
            os_info text,
            agent_version text,
            agent_token_hash text NOT NULL,
            status text NOT NULL DEFAULT 'unknown',
            last_seen_at timestamptz,
            is_active boolean NOT NULL DEFAULT true,
            created_at timestamptz NOT NULL DEFAULT now(),
            updated_at timestamptz NOT NULL DEFAULT now(),
            CONSTRAINT ck_servers_status
                CHECK (status IN ('unknown', 'online', 'offline', 'maintenance'))
        )
    """)

    # Narrow time-series table, one native RANGE partition per UTC day (ADR 0002).
    # No DEFAULT partition on purpose: a missing partition must fail loudly.
    op.execute("""
        CREATE TABLE metric_samples (
            server_id uuid NOT NULL REFERENCES servers (id) ON DELETE CASCADE,
            ts timestamptz NOT NULL,
            metric text NOT NULL,
            label text NOT NULL DEFAULT '',
            value double precision NOT NULL,
            CONSTRAINT pk_metric_samples PRIMARY KEY (server_id, metric, label, ts)
        ) PARTITION BY RANGE (ts)
    """)
    op.execute("CREATE INDEX ix_metric_samples_ts ON metric_samples (ts)")
    today = datetime.now(UTC).replace(hour=0, minute=0, second=0, microsecond=0)
    for offset in range(INITIAL_PARTITION_DAYS_AHEAD + 1):
        start = today + timedelta(days=offset)
        end = start + timedelta(days=1)
        op.execute(
            f"CREATE TABLE metric_samples_p{start:%Y%m%d} PARTITION OF metric_samples "
            f"FOR VALUES FROM ('{start:%Y-%m-%d} 00:00:00+00') TO ('{end:%Y-%m-%d} 00:00:00+00')"
        )

    op.execute("""
        CREATE TABLE incidents (
            id uuid PRIMARY KEY DEFAULT uuidv7(),
            server_id uuid NOT NULL REFERENCES servers (id),
            title text NOT NULL,
            severity text NOT NULL,
            status text NOT NULL DEFAULT 'open',
            detected_at timestamptz NOT NULL,
            acknowledged_at timestamptz,
            resolved_at timestamptz,
            closed_at timestamptz,
            root_cause text,
            created_at timestamptz NOT NULL DEFAULT now(),
            updated_at timestamptz NOT NULL DEFAULT now(),
            CONSTRAINT ck_incidents_severity CHECK (severity IN ('info', 'warning', 'critical')),
            CONSTRAINT ck_incidents_status
                CHECK (status IN ('open', 'acknowledged', 'mitigating', 'resolved', 'closed'))
        )
    """)

    op.execute("""
        CREATE TABLE alerts (
            id uuid PRIMARY KEY DEFAULT uuidv7(),
            server_id uuid NOT NULL REFERENCES servers (id),
            rule_key text NOT NULL,
            metric text NOT NULL,
            label text NOT NULL DEFAULT '',
            severity text NOT NULL,
            detector text NOT NULL,
            state text NOT NULL DEFAULT 'firing',
            message text NOT NULL,
            observed_value double precision NOT NULL,
            threshold_value double precision,
            fingerprint text NOT NULL,
            started_at timestamptz NOT NULL DEFAULT now(),
            resolved_at timestamptz,
            incident_id uuid REFERENCES incidents (id) ON DELETE SET NULL,
            CONSTRAINT ck_alerts_severity CHECK (severity IN ('info', 'warning', 'critical')),
            CONSTRAINT ck_alerts_detector
                CHECK (detector IN ('static', 'adaptive', 'ml', 'forecast')),
            CONSTRAINT ck_alerts_state CHECK (state IN ('firing', 'resolved'))
        )
    """)
    # Deduplication: at most one FIRING alert per fingerprint.
    op.execute(
        "CREATE UNIQUE INDEX uq_alerts_fingerprint_firing ON alerts (fingerprint) "
        "WHERE state = 'firing'"
    )
    op.execute("CREATE INDEX ix_alerts_server_id_started_at ON alerts (server_id, started_at)")
    op.execute("CREATE INDEX ix_alerts_incident_id ON alerts (incident_id)")

    op.execute("""
        CREATE TABLE playbooks (
            id uuid PRIMARY KEY DEFAULT uuidv7(),
            key text NOT NULL UNIQUE,
            name text NOT NULL,
            description text,
            risk_level text NOT NULL,
            version integer NOT NULL DEFAULT 1,
            definition jsonb NOT NULL,
            source_sha256 text NOT NULL,
            enabled boolean NOT NULL DEFAULT true,
            created_at timestamptz NOT NULL DEFAULT now(),
            updated_at timestamptz NOT NULL DEFAULT now(),
            CONSTRAINT ck_playbooks_risk_level CHECK (risk_level IN ('L1', 'L2', 'L3'))
        )
    """)

    op.execute("""
        CREATE TABLE actions (
            id uuid PRIMARY KEY DEFAULT uuidv7(),
            incident_id uuid REFERENCES incidents (id),
            playbook_id uuid NOT NULL REFERENCES playbooks (id),
            server_id uuid NOT NULL REFERENCES servers (id),
            status text NOT NULL DEFAULT 'pending_approval',
            dry_run boolean NOT NULL DEFAULT false,
            requested_at timestamptz NOT NULL DEFAULT now(),
            approved_by uuid REFERENCES users (id),
            approved_at timestamptz,
            started_at timestamptz,
            finished_at timestamptz,
            post_check_passed boolean,
            output text,
            error text,
            CONSTRAINT ck_actions_status CHECK (status IN (
                'pending_approval', 'approved', 'rejected', 'running',
                'succeeded', 'failed', 'rolled_back', 'skipped'
            ))
        )
    """)
    op.execute("CREATE INDEX ix_actions_incident_id ON actions (incident_id)")
    op.execute("CREATE INDEX ix_actions_server_id ON actions (server_id)")

    op.execute("""
        CREATE TABLE audit_logs (
            id bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
            ts timestamptz NOT NULL DEFAULT now(),
            actor_type text NOT NULL,
            actor_id text,
            action text NOT NULL,
            entity_type text,
            entity_id text,
            details jsonb NOT NULL DEFAULT '{}'::jsonb,
            source_ip inet,
            CONSTRAINT ck_audit_logs_actor_type
                CHECK (actor_type IN ('system', 'user', 'agent', 'telegram'))
        )
    """)
    op.execute("""
        CREATE FUNCTION audit_logs_reject_modification() RETURNS trigger
        LANGUAGE plpgsql AS $$
        BEGIN
            RAISE EXCEPTION 'audit_logs is append-only: % is not allowed', TG_OP
                USING ERRCODE = 'restrict_violation';
        END;
        $$
    """)
    op.execute("""
        CREATE TRIGGER trg_audit_logs_append_only
            BEFORE UPDATE OR DELETE ON audit_logs
            FOR EACH ROW EXECUTE FUNCTION audit_logs_reject_modification()
    """)
    # Row-level triggers do not fire on TRUNCATE; block it with a statement-level one.
    op.execute("""
        CREATE TRIGGER trg_audit_logs_no_truncate
            BEFORE TRUNCATE ON audit_logs
            FOR EACH STATEMENT EXECUTE FUNCTION audit_logs_reject_modification()
    """)


def downgrade() -> None:
    # Dropping a table is not blocked by the append-only triggers (they guard rows only).
    op.execute("DROP TABLE audit_logs")
    op.execute("DROP FUNCTION audit_logs_reject_modification()")
    op.execute("DROP TABLE actions")
    op.execute("DROP TABLE playbooks")
    op.execute("DROP TABLE alerts")
    op.execute("DROP TABLE incidents")
    op.execute("DROP TABLE metric_samples")  # also drops all daily partitions
    op.execute("DROP TABLE servers")
    op.execute("DROP TABLE users")
