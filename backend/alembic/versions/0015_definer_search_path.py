"""Close two doors the 0014 SECURITY DEFINER functions left open (Stage 12b review)

A function that runs with its owner's (superuser) rights resolved type names through a
`search_path` without `pg_temp`, so PostgreSQL searched the CALLER's temporary schema first: a
temporary domain named `date` would have run the caller's code as the owner. `pg_temp` is now
named LAST, and the database no longer lets PUBLIC create temporary objects at all (nothing in the
application uses them; the owner keeps the right).

A database-level privilege is not part of a plain `pg_restore` into a new database: there only the
function setting protects, which is why both are done.

Revision ID: 0015
Revises: 0014
Create Date: 2026-12-17
"""

from collections.abc import Sequence

from alembic import op

revision: str = "0015"
down_revision: str | None = "0014"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

_FUNCTIONS = (
    "aegis_ensure_metric_partitions(integer, integer)",
    "aegis_drop_old_metric_partitions(integer)",
)
_TEMP = """
DO $$ BEGIN
    EXECUTE format('{verb} TEMPORARY ON DATABASE %I {prep} PUBLIC', current_database());
END $$
"""


def upgrade() -> None:
    for f in _FUNCTIONS:
        op.execute(f"ALTER FUNCTION {f} SET search_path = pg_catalog, public, pg_temp")
    op.execute(_TEMP.format(verb="REVOKE", prep="FROM"))


def downgrade() -> None:
    op.execute(_TEMP.format(verb="GRANT", prep="TO"))
    for f in _FUNCTIONS:
        op.execute(f"ALTER FUNCTION {f} SET search_path = pg_catalog, public")
