"""auth + dashboard: user_sessions, runtime_settings, incidents.watch_until (ADR 0010)

Revision ID: 0008
Revises: 0007
Create Date: 2026-12-04
"""

from collections.abc import Sequence

from alembic import op

revision: str = "0008"
down_revision: str | None = "0007"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    # Only the SHA-256 of the cookie token is stored (like agent tokens).
    op.execute(
        """
        CREATE TABLE user_sessions (
            id uuid PRIMARY KEY DEFAULT gen_random_uuid(),
            user_id uuid NOT NULL REFERENCES users (id) ON DELETE CASCADE,
            token_hash text NOT NULL UNIQUE,
            csrf_token text NOT NULL,
            created_at timestamptz NOT NULL DEFAULT now(),
            expires_at timestamptz NOT NULL,
            source_ip inet
        )
        """
    )
    op.execute("CREATE INDEX ix_user_sessions_user_id ON user_sessions (user_id)")
    # Runtime switches written by the API and read by the responder (kill switch).
    op.execute(
        """
        CREATE TABLE runtime_settings (
            key text PRIMARY KEY,
            value jsonb NOT NULL,
            updated_at timestamptz NOT NULL DEFAULT now(),
            updated_by text
        )
        """
    )
    # "Watch only": the responder creates no new action for this incident's server until then.
    op.execute("ALTER TABLE incidents ADD COLUMN watch_until timestamptz")
    # Login rate limit counts failures in audit_logs.
    op.execute("CREATE INDEX ix_audit_logs_action_ts ON audit_logs (action, ts)")


def downgrade() -> None:
    op.execute("DROP INDEX ix_audit_logs_action_ts")
    op.execute("ALTER TABLE incidents DROP COLUMN watch_until")
    op.execute("DROP TABLE runtime_settings")
    op.execute("DROP TABLE user_sessions")
