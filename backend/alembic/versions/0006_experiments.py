"""experiments: ground-truth tables experiment_runs and fault_injections (ADR 0007)

Revision ID: 0006
Revises: 0005
Create Date: 2026-11-30
"""

from collections.abc import Sequence

from alembic import op

revision: str = "0006"
down_revision: str | None = "0005"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.execute(
        """
        CREATE TABLE experiment_runs (
            id uuid PRIMARY KEY DEFAULT uuidv7(),
            name text NOT NULL,
            mode text NOT NULL,
            plan_sha256 text NOT NULL,
            config jsonb NOT NULL DEFAULT '{}'::jsonb,
            started_at timestamptz NOT NULL DEFAULT now(),
            finished_at timestamptz,
            status text NOT NULL DEFAULT 'running',
            notes text,
            CONSTRAINT ck_experiment_runs_mode CHECK (mode IN ('detection', 'full')),
            CONSTRAINT ck_experiment_runs_status
                CHECK (status IN ('running', 'completed', 'failed', 'interrupted'))
        )
        """
    )
    op.execute(
        """
        CREATE TABLE fault_injections (
            id uuid PRIMARY KEY DEFAULT uuidv7(),
            run_id uuid NOT NULL REFERENCES experiment_runs (id) ON DELETE CASCADE,
            seq integer NOT NULL,
            scenario_key text NOT NULL,
            repetition integer NOT NULL,
            node text NOT NULL,
            kind text NOT NULL,
            params jsonb NOT NULL DEFAULT '{}'::jsonb,
            subtle boolean NOT NULL DEFAULT false,
            duration_seconds integer NOT NULL,
            injected_at timestamptz,
            cleared_at timestamptz,
            expected_rules text[] NOT NULL DEFAULT '{}',
            status text NOT NULL DEFAULT 'pending',
            error text,
            CONSTRAINT ck_fault_injections_status
                CHECK (status IN ('pending', 'running', 'done', 'failed', 'aborted')),
            CONSTRAINT uq_fault_injections_run_seq UNIQUE (run_id, seq)
        )
        """
    )
    op.execute(
        "CREATE INDEX ix_fault_injections_run_id_status ON fault_injections (run_id, status)"
    )


def downgrade() -> None:
    op.execute("DROP TABLE fault_injections")
    op.execute("DROP TABLE experiment_runs")
