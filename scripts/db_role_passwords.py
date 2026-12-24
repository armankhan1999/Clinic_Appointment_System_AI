"""Print ALTER ROLE statements that set each project role's password as a SCRAM-SHA-256 verifier.

The plaintext passwords stay in .env. Postgres stores a verifier that is already in SCRAM format
as-is, so only the salted verifier ever travels to the database (RFC 5802 / RFC 7677, Postgres
verifier format "SCRAM-SHA-256$<iterations>:<salt>$<StoredKey>:<ServerKey>").

A role of infrastructure/db/bootstrap_phase2.sql whose variable is not set is named on stderr and left alone:
it cannot log in until it has a password, which is right until a process needs it.

    python scripts/db_role_passwords.py   (run from the repository root)
"""
from __future__ import annotations

import base64
import hashlib
import hmac
import os
import re
import sys
from pathlib import Path

ENV_PATH = Path(__file__).resolve().parent.parent / ".env"
REQUIRED_ROLES = {"clinic_migrator": "DB_MIGRATOR_PASSWORD", "clinic_app": "DB_APP_PASSWORD", "clinic_test_app": "DB_TEST_APP_PASSWORD"}
ROLES = {
    **REQUIRED_ROLES,
    "clinic_gateway": "DB_GATEWAY_PASSWORD",
    "clinic_agent_state": "DB_AGENT_STATE_PASSWORD",
    "clinic_analytics_ro": "DB_ANALYTICS_RO_PASSWORD",
    "clinic_platform_ops": "DB_PLATFORM_OPS_PASSWORD",
    "clinic_ops_signin": "DB_OPS_SIGNIN_PASSWORD",
    "clinic_maintenance": "DB_MAINTENANCE_PASSWORD",
    "clinic_test_gateway": "DB_TEST_GATEWAY_PASSWORD",
    "clinic_test_agent_state": "DB_TEST_AGENT_STATE_PASSWORD",
    "clinic_test_analytics_ro": "DB_TEST_ANALYTICS_RO_PASSWORD",
    "clinic_test_platform_ops": "DB_TEST_PLATFORM_OPS_PASSWORD",
    "clinic_test_ops_signin": "DB_TEST_OPS_SIGNIN_PASSWORD",
    "clinic_test_maintenance": "DB_TEST_MAINTENANCE_PASSWORD",
}
ITERATIONS = 4096
# Generated passwords are URL-safe ASCII, for which SASLprep is the identity function.
SAFE_PASSWORD = re.compile(r"^[A-Za-z0-9_-]{32,}$")


def scram_verifier(password: str, salt: bytes | None = None, iterations: int = ITERATIONS) -> str:
    salt = salt or os.urandom(16)
    salted = hashlib.pbkdf2_hmac("sha256", password.encode("utf-8"), salt, iterations)
    client_key = hmac.new(salted, b"Client Key", hashlib.sha256).digest()
    stored_key = hashlib.sha256(client_key).digest()
    server_key = hmac.new(salted, b"Server Key", hashlib.sha256).digest()
    b64 = lambda raw: base64.b64encode(raw).decode("ascii")  # noqa: E731
    return f"SCRAM-SHA-256${iterations}:{b64(salt)}${b64(stored_key)}:{b64(server_key)}"


def main(env_path: Path = ENV_PATH) -> int:
    env = dict(line.split("=", 1) for line in env_path.read_text(encoding="utf-8").splitlines()
               if line.strip() and not line.startswith("#") and "=" in line)
    owner_of: dict[str, str] = {}  # password -> its variable: one leaked password must open one role only
    statements: list[str] = []
    for role, key in ROLES.items():
        password = env.get(key, "").strip()
        if not password and role not in REQUIRED_ROLES:
            print(f"-- {key} is not set; {role} gets no password", file=sys.stderr)
            continue
        if not SAFE_PASSWORD.match(password):
            print(f"-- {key} is missing or not a generated URL-safe password; refusing", file=sys.stderr)
            return 1
        if password in owner_of:
            print(f"-- {key} and {owner_of[password]} hold the same password; refusing", file=sys.stderr)
            return 1
        owner_of[password] = key
        statements.append(f"alter role {role} with password '{scram_verifier(password)}';")
    print("\n".join(statements))
    return 0


if __name__ == "__main__":
    sys.exit(main())
