"""Create an operator of the operations console; the password is typed twice and never echoed.

    uv run python scripts/create_operator.py --target dev --email asha@slotsense.ai \\
        --display-name "Asha Rao" --role support

The owner creates operators (P3-S08-T03): no runtime role may insert one, so no operator can create a second
operator to approve their own requests. The row is written as the table owner, and the audit trigger of
platform revision p015 records it without the hash. The operator signs in with the password and a code
mailed to the email.
"""

import argparse
import asyncio
import getpass
import sys
import uuid
from collections.abc import Callable

from sqlalchemy import text
from sqlalchemy.exc import IntegrityError

from clinic.config import DbTarget, get_settings
from clinic.db.session import make_engine
from clinic.identity.domain.sign_in import normalise_email
from clinic.services.booking import constraint_name
from clinic.shared.passwords import MAX_PASSWORD_LENGTH, WeakPasswordError, hash_password

ROLES = ("support", "engineer", "billing", "compliance", "admin")  # ck_operators_role, platform revision p002
EMAIL_TAKEN = "ux_operators_email"
INSERT = text(
    "insert into operators (id, email, display_name, role, password_hash) "
    "values (:id, :email, :display_name, :role, :password_hash)"
)


class OperatorBootstrapError(Exception):
    """A reason, fit to print, why no operator was created."""


def read_password(prompt: Callable[[str], str] = getpass.getpass) -> str:
    first = prompt("Password (12+ characters, not shown): ")
    if prompt("Type it again: ") != first:
        raise OperatorBootstrapError("The two passwords did not match. Nothing was created.")
    if len(first) > MAX_PASSWORD_LENGTH:
        raise OperatorBootstrapError(f"Not created: passwords have at most {MAX_PASSWORD_LENGTH} characters.")
    return first


async def _main(target_name: str, address: str, display_name: str, role: str) -> int:
    settings = get_settings()
    schema = settings.db_platform_schema if target_name == "dev" else settings.db_test_platform_schema
    email, name = normalise_email(address), display_name.strip()
    if email is None or not 1 <= len(name) <= 120:
        print("Not created: check the email and the name (1 to 120 characters).", file=sys.stderr)
        return 1
    try:
        password_hash = await hash_password(read_password())
    except WeakPasswordError as exc:
        print(f"Not created: {exc}.", file=sys.stderr)
        return 1
    except OperatorBootstrapError as exc:
        print(exc, file=sys.stderr)
        return 1
    engine = make_engine(DbTarget.migrator(settings, schema), settings, null_pool=True)
    operator_id = uuid.uuid7()
    try:
        async with engine.begin() as conn:
            await conn.execute(text("select set_config('search_path', :schema, true)"), {"schema": schema})
            await conn.execute(
                INSERT,
                {
                    "id": operator_id,
                    "email": email,
                    "display_name": name,
                    "role": role,
                    "password_hash": password_hash,
                },
            )
    except IntegrityError as exc:
        if constraint_name(exc) != EMAIL_TAKEN:
            raise
        print("Not created: an operator with this email already exists.", file=sys.stderr)
        return 1
    finally:
        await engine.dispose()
    print(f"Operator {operator_id} ({role}) created in schema '{schema}'.")
    return 0


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=(__doc__ or "").splitlines()[0])
    parser.add_argument("--target", choices=("dev", "test"), required=True)
    parser.add_argument("--email", required=True)
    parser.add_argument("--display-name", required=True)
    parser.add_argument("--role", choices=ROLES, required=True)
    args = parser.parse_args()
    sys.exit(asyncio.run(_main(args.target, args.email, args.display_name, args.role)))
