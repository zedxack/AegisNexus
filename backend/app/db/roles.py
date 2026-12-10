"""Per-service PostgreSQL login roles (Stage 12b, G10; grants in migration 0014).

`python -m app.db.roles sync` (run by the one-shot `migrate` service after `alembic upgrade head`,
with the owner's credentials) applies each role's password from the environment. Only a SCRAM
verifier reaches SQL (app/assistant/dbrole.py), never the password. A role whose variable is empty
is left as it is (roles are cluster-wide: the test database shares them).
"""

import asyncio
import sys

from pydantic import SecretStr
from sqlalchemy import text

from app.assistant.dbrole import alter_login_sql
from app.core.config import Settings, get_settings

BACKEND_ROLE = "aegis_backend"
ANALYZER_ROLE = "aegis_analyzer"
RESPONDER_ROLE = "aegis_responder"
SERVICE_ROLES = (BACKEND_ROLE, ANALYZER_ROLE, RESPONDER_ROLE)


def role_passwords(s: Settings) -> dict[str, SecretStr | None]:
    """Role -> password from the environment (None = not configured)."""
    return {
        BACKEND_ROLE: s.backend_db_password,
        ANALYZER_ROLE: s.analyzer_db_password,
        RESPONDER_ROLE: s.responder_db_password,
        s.assistant_db_user: s.assistant_db_password,
    }


async def sync() -> int:
    from app.db.session import dispose_engine, get_engine

    s = get_settings()
    applied, skipped = [], []
    try:
        async with get_engine().begin() as conn:
            for role, pw in role_passwords(s).items():
                if pw is None:
                    skipped.append(role)
                    continue
                exists = await conn.scalar(
                    text("SELECT 1 FROM pg_roles WHERE rolname = :r"), {"r": role}
                )
                if exists is None:
                    print(f"role {role} does not exist (run the migrations first)", file=sys.stderr)
                    return 1
                await conn.exec_driver_sql(alter_login_sql(role, pw.get_secret_value()))
                applied.append(role)
    finally:
        await dispose_engine()
    done, left = ", ".join(applied) or "-", ", ".join(skipped) or "-"
    print(f"roles: password applied {done}; left as is {left}")
    return 0


def main(argv: list[str]) -> int:
    if argv != ["sync"]:
        print("usage: python -m app.db.roles sync", file=sys.stderr)
        return 2
    return asyncio.run(sync())


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
