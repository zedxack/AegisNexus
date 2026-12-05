"""Password of the read-only `aegis_assistant` role without the password ever appearing in SQL.

`ALTER ROLE ... PASSWORD '<text>'` cannot use bind parameters, so a plain password would show up
in statement logs (`log_statement=ddl`) and in `alembic --sql` output. Instead the SCRAM-SHA-256
verifier is computed here (RFC 5802 / RFC 7677, PostgreSQL's stored format) and only that goes
into the statement: it cannot be used to log in.
"""

import base64
import hashlib
import hmac
import os
import re

SCRAM_ITERATIONS = 4096  # PostgreSQL's default (scram_iterations)
ROLE_NAME = re.compile(r"^[a-z_][a-z0-9_]{0,62}$")


def _b64(b: bytes) -> str:
    return base64.b64encode(b).decode()


def scram_verifier(password: str, *, salt: bytes | None = None) -> str:
    # SASLprep is the identity for printable ASCII; settings refuse anything else.
    if not password.isascii() or not password.isprintable():
        raise ValueError("assistant role password must be printable ASCII")
    salt = salt if salt is not None else os.urandom(16)
    salted = hashlib.pbkdf2_hmac("sha256", password.encode(), salt, SCRAM_ITERATIONS)
    client_key = hmac.new(salted, b"Client Key", "sha256").digest()
    stored_key = hashlib.sha256(client_key).digest()
    server_key = hmac.new(salted, b"Server Key", "sha256").digest()
    return f"SCRAM-SHA-256${SCRAM_ITERATIONS}:{_b64(salt)}${_b64(stored_key)}:{_b64(server_key)}"


def alter_login_sql(role: str, password: str) -> str:
    if not ROLE_NAME.match(role):
        raise ValueError(f"invalid role name {role!r}")
    return f"ALTER ROLE \"{role}\" LOGIN PASSWORD '{scram_verifier(password)}'"
