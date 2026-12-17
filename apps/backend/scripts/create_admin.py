"""Create a staff admin account from the command line; the password is typed twice and never echoed.

    uv run python scripts/create_admin.py --target dev --username owner --display-name "Clinic Owner"

Bootstraps the first admin (IMP-04). Further accounts are managed in the dashboard.
"""

import argparse
import asyncio
import getpass
import sys
from collections.abc import Callable

from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from clinic.config import DbTarget, get_settings
from clinic.db.session import make_engine, make_session_factory
from clinic.services.admin import USERNAME_TAKEN_CONSTRAINTS
from clinic.services.booking import constraint_name
from clinic.services.staff_auth import InvalidUsernameError, StaffAuthService
from clinic.shared.db import install_context_guard
from clinic.shared.passwords import WeakPasswordError
from clinic.shared.tenancy import Actor, tenant_one_scope

# Revision 0006: a staff user's tenant must have an organisations row.
TENANT_MISSING_CONSTRAINT = "fk_staff_users_tenant_id"


class AdminBootstrapError(Exception):
    """A user-facing reason the account was not created."""


def read_password(prompt: Callable[[str], str] = getpass.getpass) -> str:
    first = prompt("Password (12+ characters, not shown): ")
    if prompt("Type it again: ") != first:
        raise AdminBootstrapError("The two passwords did not match. Nothing was created.")
    return first


async def create_admin(
    session_factory: async_sessionmaker[AsyncSession],
    secret: bytes,
    username: str,
    display_name: str,
    password: str,
) -> None:
    auth = StaffAuthService(session_factory, secret=secret)
    # Release N0 (data LLD 4.5): the first admin belongs to tenant 1 until onboarding creates tenants.
    creator = Actor(kind="system", audit_id="create-admin")
    try:
        with tenant_one_scope("script.create-admin", source="job", actor=creator):
            await auth.create_user(
                username=username, display_name=display_name, role="admin", password=password, actor_id=None
            )
    except (WeakPasswordError, InvalidUsernameError) as exc:
        raise AdminBootstrapError(f"Not created: {exc}.") from exc
    except IntegrityError as exc:
        if constraint_name(exc) == TENANT_MISSING_CONSTRAINT:
            raise AdminBootstrapError(
                "Not created: tenant 1 has no organisations row yet. Run scripts/seed.py first, or migrate a "
                "database that holds the clinic's settings (revision 0004 creates the row from them)."
            ) from exc
        if constraint_name(exc) not in USERNAME_TAKEN_CONSTRAINTS:
            raise
        raise AdminBootstrapError(f"Not created: the username {username!r} already exists.") from exc


async def _main(target_name: str, username: str, display_name: str) -> int:
    settings = get_settings()
    target = DbTarget.app(settings) if target_name == "dev" else DbTarget.test(settings)
    try:
        password = read_password()
    except AdminBootstrapError as exc:
        print(exc, file=sys.stderr)
        return 1
    engine = make_engine(target, settings, null_pool=True)
    install_context_guard(engine)
    try:
        await create_admin(
            make_session_factory(engine),
            settings.auth_secret.get_secret_value().encode(),
            username,
            display_name,
            password,
        )
    except AdminBootstrapError as exc:
        print(exc, file=sys.stderr)
        return 1
    finally:
        await engine.dispose()
    print(f"Admin {username.strip().lower()!r} created in schema '{target.schema}'.")
    return 0


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--target", choices=("dev", "test"), required=True)
    parser.add_argument("--username", required=True)
    parser.add_argument("--display-name", required=True)
    args = parser.parse_args()
    sys.exit(asyncio.run(_main(args.target, args.username, args.display_name)))
