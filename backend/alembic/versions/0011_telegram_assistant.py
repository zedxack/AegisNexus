"""Assistant over Telegram (ADR 0011 T4): account links, one-time link codes, session channel

The link is its OWN table, deliberately not `users.telegram_chat_id`: that column grants L3
approval rights (ADR 0006) and linking an account for questions must never do that.
The read-only assistant role gets no grant on these tables.

Revision ID: 0011
Revises: 0010
Create Date: 2026-12-08
"""

from collections.abc import Sequence

from alembic import op

revision: str = "0011"
down_revision: str | None = "0010"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

UPGRADE: tuple[str, ...] = (
    """
    CREATE TABLE telegram_links (
        user_id uuid PRIMARY KEY REFERENCES users(id) ON DELETE CASCADE,
        telegram_user_id bigint NOT NULL UNIQUE,
        telegram_username text,
        linked_at timestamptz NOT NULL DEFAULT now()
    )
    """,
    """
    CREATE TABLE telegram_link_codes (
        user_id uuid PRIMARY KEY REFERENCES users(id) ON DELETE CASCADE,
        code_hash text NOT NULL UNIQUE,
        expires_at timestamptz NOT NULL,
        created_at timestamptz NOT NULL DEFAULT now()
    )
    """,
    "ALTER TABLE assistant_sessions DROP CONSTRAINT assistant_sessions_channel_check",
    "ALTER TABLE assistant_sessions ADD CONSTRAINT assistant_sessions_channel_check "
    "CHECK (channel IN ('api', 'cli', 'telegram'))",
)


def upgrade() -> None:
    for statement in UPGRADE:  # asyncpg: one statement per execute
        op.execute(statement)


def downgrade() -> None:
    op.execute("DELETE FROM assistant_sessions WHERE channel = 'telegram'")
    op.execute("ALTER TABLE assistant_sessions DROP CONSTRAINT assistant_sessions_channel_check")
    op.execute(
        "ALTER TABLE assistant_sessions ADD CONSTRAINT assistant_sessions_channel_check "
        "CHECK (channel IN ('api', 'cli'))"
    )
    op.execute("DROP TABLE telegram_link_codes, telegram_links")
