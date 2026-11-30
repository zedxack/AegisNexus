"""detector_state: persisted adaptive-detector baselines (ADR 0008)

Revision ID: 0007
Revises: 0006
Create Date: 2026-11-30
"""

from collections.abc import Sequence

from alembic import op

revision: str = "0007"
down_revision: str | None = "0006"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    # bucket = -1: the series' main row (global baseline, CUSUM, run tracker, flapping);
    # bucket >= 0: one seasonal bucket's baseline. Rows are small and updated in place.
    op.execute(
        """
        CREATE TABLE detector_state (
            server_id uuid NOT NULL REFERENCES servers (id) ON DELETE CASCADE,
            metric text NOT NULL,
            label text NOT NULL DEFAULT '',
            detector text NOT NULL,
            bucket integer NOT NULL DEFAULT -1,
            state jsonb NOT NULL,
            n integer NOT NULL DEFAULT 0,
            updated_at timestamptz NOT NULL DEFAULT now(),
            PRIMARY KEY (server_id, metric, label, detector, bucket),
            CONSTRAINT ck_detector_state_bucket CHECK (bucket >= -1)
        )
        """
    )
    op.execute("CREATE INDEX ix_detector_state_detector ON detector_state (detector)")


def downgrade() -> None:
    op.execute("DROP TABLE detector_state")
