"""alerts.first_breach_at, one-open-incident-per-server index, notifications outbox

Revision ID: 0003
Revises: 0002
Create Date: 2026-11-29
"""

from collections.abc import Sequence

from alembic import op

revision: str = "0003"
down_revision: str | None = "0002"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    # ts of the first sample of the continuous breach that fired the alert (MTTD baseline).
    op.execute("ALTER TABLE alerts ADD COLUMN first_breach_at timestamptz")
    # A server has at most one "open" incident; new alerts join it.
    op.execute(
        "CREATE UNIQUE INDEX uq_incidents_one_open_per_server ON incidents (server_id) "
        "WHERE status IN ('open', 'acknowledged', 'mitigating')"
    )
    op.execute(
        """
        CREATE TABLE notifications (
            id uuid PRIMARY KEY DEFAULT uuidv7(),
            channel text NOT NULL,
            recipient text,
            kind text NOT NULL,
            payload jsonb NOT NULL DEFAULT '{}'::jsonb,
            status text NOT NULL DEFAULT 'pending',
            attempts integer NOT NULL DEFAULT 0,
            last_error text,
            next_attempt_at timestamptz NOT NULL DEFAULT now(),
            created_at timestamptz NOT NULL DEFAULT now(),
            sent_at timestamptz,
            CONSTRAINT ck_notifications_status
                CHECK (status IN ('pending', 'sent', 'failed', 'disabled'))
        )
        """
    )
    op.execute(
        "CREATE INDEX ix_notifications_pending ON notifications (next_attempt_at) "
        "WHERE status = 'pending'"
    )


def downgrade() -> None:
    op.execute("DROP TABLE notifications")
    op.execute("DROP INDEX uq_incidents_one_open_per_server")
    op.execute("ALTER TABLE alerts DROP COLUMN first_breach_at")
