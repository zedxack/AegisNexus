"""Pure unit tests: no database. Overrides the session-wide autouse `migrated_database` fixture
of tests/conftest.py (which creates/migrates the test DB) with a no-op, so these files run with
`pytest tests/adaptive` on a machine without Postgres."""

import pytest


@pytest.fixture(scope="session", autouse=True)
def migrated_database() -> None:
    return None
