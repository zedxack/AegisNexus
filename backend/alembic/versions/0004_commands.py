"""commands: agent command channel (at-most-once lease queue)

Revision ID: 0004
Revises: 0003
Create Date: 2026-11-29
"""

from collections.abc import Sequence

from alembic import op

revision: str = "0004"
down_revision: str | None = "0003"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.execute(
        """
        CREATE TABLE commands (
            id uuid PRIMARY KEY DEFAULT uuidv7(),
            server_id uuid NOT NULL REFERENCES servers(id),
            action_id uuid REFERENCES actions(id),
            type text NOT NULL,
            params jsonb NOT NULL DEFAULT '{}'::jsonb,
            dry_run boolean NOT NULL DEFAULT false,
            timeout_seconds integer NOT NULL,
            status text NOT NULL DEFAULT 'queued',
            created_by text NOT NULL,
            created_at timestamptz NOT NULL DEFAULT now(),
            expires_at timestamptz NOT NULL DEFAULT now() + interval '5 minutes',
            dispatched_at timestamptz,
            lease_until timestamptz,
            started_at timestamptz,
            finished_at timestamptz,
            exit_code integer,
            output text,
            error text,
            result_received_at timestamptz,
            late_result boolean NOT NULL DEFAULT false,
            CONSTRAINT ck_commands_status CHECK (status IN (
                'queued', 'dispatched', 'succeeded', 'failed', 'timed_out',
                'rejected_by_agent', 'expired')),
            CONSTRAINT ck_commands_timeout CHECK (timeout_seconds BETWEEN 1 AND 3600),
            CONSTRAINT ck_commands_output_size CHECK (octet_length(output) <= 8192),
            CONSTRAINT ck_commands_lease CHECK (status <> 'dispatched' OR lease_until IS NOT NULL)
        )
        """
    )
    op.execute("CREATE INDEX ix_commands_server_created ON commands (server_id, created_at DESC)")
    op.execute(
        "CREATE INDEX ix_commands_queued ON commands (server_id, id) WHERE status = 'queued'"
    )
    # DB-level guarantee behind "one command at a time per server".
    op.execute(
        "CREATE UNIQUE INDEX uq_commands_one_dispatched_per_server ON commands (server_id) "
        "WHERE status = 'dispatched'"
    )


def downgrade() -> None:
    op.execute("DROP TABLE commands")
