"""Approved operator knowledge for the assistant (ADR 0011 T5, Stage 11c)

`assistant_knowledge` holds short texts written by operators (or taken from a "wrong" rating's
correction) and approved by an admin. The read-only assistant role gets NO access to the table:
only to the view `assistant_knowledge_approved`, which shows approved rows only, so a draft or
retired text cannot reach the model whatever the prompt says.

Revision ID: 0013
Revises: 0012
Create Date: 2026-12-10
"""

from collections.abc import Sequence

from alembic import op
from app.core.config import get_settings

revision: str = "0013"
down_revision: str | None = "0012"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

DDL: tuple[str, ...] = (
    """
    CREATE TABLE assistant_knowledge (
        id uuid PRIMARY KEY DEFAULT uuidv7(),
        title text NOT NULL CHECK (char_length(title) BETWEEN 1 AND 120),
        body text NOT NULL CHECK (char_length(body) BETWEEN 1 AND 800),
        source text NOT NULL CHECK (source IN ('feedback', 'postmortem', 'manual', 'eval')),
        status text NOT NULL DEFAULT 'draft' CHECK (status IN ('draft', 'approved', 'retired')),
        created_by text NOT NULL,
        created_by_id uuid REFERENCES users(id) ON DELETE SET NULL,
        created_at timestamptz NOT NULL DEFAULT now(),
        approved_by text,
        approved_at timestamptz,
        retired_by text,
        retired_at timestamptz,
        origin_message_id uuid REFERENCES assistant_messages(id) ON DELETE SET NULL,
        text_sha256 text NOT NULL,
        embedding real[],
        embed_model text,
        CHECK (status <> 'approved' OR (approved_by IS NOT NULL AND approved_at IS NOT NULL)),
        CHECK (status <> 'retired' OR (retired_by IS NOT NULL AND retired_at IS NOT NULL))
    )
    """,
    "CREATE INDEX ix_assistant_knowledge_status ON assistant_knowledge (status, created_at)",
    """
    CREATE VIEW assistant_knowledge_approved AS
        SELECT id, title, body, text_sha256, embedding, embed_model
        FROM assistant_knowledge WHERE status = 'approved'
    """,
)


def upgrade() -> None:
    for statement in DDL:  # asyncpg: one statement per execute
        op.execute(statement)
    op.execute(
        f'GRANT SELECT ON assistant_knowledge_approved TO "{get_settings().assistant_db_user}"'
    )


def downgrade() -> None:
    op.execute("DROP VIEW assistant_knowledge_approved")
    op.execute("DROP TABLE assistant_knowledge")
