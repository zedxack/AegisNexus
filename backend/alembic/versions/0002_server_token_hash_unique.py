"""unique index on servers.agent_token_hash (ingestion looks servers up by token hash)

Revision ID: 0002
Revises: 0001
Create Date: 2026-11-29
"""

from collections.abc import Sequence

from alembic import op

revision: str = "0002"
down_revision: str | None = "0001"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.execute("CREATE UNIQUE INDEX uq_servers_agent_token_hash ON servers (agent_token_hash)")


def downgrade() -> None:
    op.execute("DROP INDEX uq_servers_agent_token_hash")
