"""updated_at on alerts/actions + a trigger that keeps it honest on incidents/alerts/actions

The dashboard's SSE stream detects changes through `updated_at` (ADR 0010 s.8). The analyzer and
responder write with raw SQL, and several of their UPDATEs (an action moving from dry_run to
approval, steps to post_check, plan/steps/output writes) touch neither status nor a timestamp, so
a trigger is the only complete guarantee: whoever writes, the row's updated_at moves.

Revision ID: 0009
Revises: 0008
Create Date: 2026-12-04
"""

from collections.abc import Sequence

from alembic import op

revision: str = "0009"
down_revision: str | None = "0008"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

TABLES = ("incidents", "alerts", "actions")


def upgrade() -> None:
    op.execute(
        """
        CREATE FUNCTION touch_updated_at() RETURNS trigger LANGUAGE plpgsql AS $$
        BEGIN
            -- A writer that sets updated_at itself (the analyzer passes its cycle time) wins;
            -- one that does not gets the wall clock.
            IF NEW.updated_at IS NOT DISTINCT FROM OLD.updated_at THEN
                NEW.updated_at := clock_timestamp();
            END IF;
            RETURN NEW;
        END
        $$
        """
    )
    # Backfill from the row's own history so old rows do not all look "changed just now".
    op.execute("ALTER TABLE alerts ADD COLUMN updated_at timestamptz")
    op.execute("UPDATE alerts SET updated_at = GREATEST(started_at, resolved_at)")
    op.execute("ALTER TABLE alerts ALTER COLUMN updated_at SET NOT NULL")
    op.execute("ALTER TABLE alerts ALTER COLUMN updated_at SET DEFAULT now()")
    op.execute("ALTER TABLE actions ADD COLUMN updated_at timestamptz")
    op.execute(
        "UPDATE actions SET updated_at = "
        "GREATEST(requested_at, approved_at, started_at, finished_at)"
    )
    op.execute("ALTER TABLE actions ALTER COLUMN updated_at SET NOT NULL")
    op.execute("ALTER TABLE actions ALTER COLUMN updated_at SET DEFAULT now()")
    for t in TABLES:
        op.execute(
            f"CREATE TRIGGER trg_{t}_touch_updated_at BEFORE UPDATE ON {t} "
            "FOR EACH ROW EXECUTE FUNCTION touch_updated_at()"
        )
        op.execute(f"CREATE INDEX ix_{t}_updated_at ON {t} (updated_at)")


def downgrade() -> None:
    for t in TABLES:
        op.execute(f"DROP INDEX ix_{t}_updated_at")
        op.execute(f"DROP TRIGGER trg_{t}_touch_updated_at ON {t}")
    op.execute("ALTER TABLE actions DROP COLUMN updated_at")
    op.execute("ALTER TABLE alerts DROP COLUMN updated_at")
    op.execute("DROP FUNCTION touch_updated_at()")
