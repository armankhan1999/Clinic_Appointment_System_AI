"""The database calls that run before a tenant is known (backend LLD 6.3; data LLD 4.5).

`tenant_lookup` reads through the platform schema's functions and `platform_call` also commits what they
write. The connection guard lets their one statement pass and still reports every other statement of the same
connection.
"""

import re
from pathlib import Path
from typing import Any, cast

import pytest
from sqlalchemy import column, create_engine, func, literal, select, table, text
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from clinic.shared.db import install_context_guard, platform_call, tenant_lookup
from clinic.shared.db.tenant_context import TENANT_LOOKUP_OPTION

SRC = Path(__file__).resolve().parents[2] / "src" / "clinic"


class SyncSession:
    """Runs on an in-memory SQLite connection what an AsyncSession would run."""

    def __init__(self, conn: Any) -> None:
        self.conn = conn

    async def __aenter__(self) -> SyncSession:
        return self

    async def __aexit__(self, *_: object) -> None: ...

    async def execute(self, statement: Any, *, execution_options: dict[str, Any]) -> Any:
        return self.conn.execute(statement, execution_options=execution_options)


async def test_a_lookup_passes_the_guard_and_does_not_count_as_a_tenant_context() -> None:
    engine = create_engine("sqlite://")

    misses: list[str] = []
    install_context_guard(engine, on_miss=misses.append)
    with engine.connect() as conn:
        sessions = cast(async_sessionmaker[AsyncSession], lambda: SyncSession(conn))
        assert [tuple(row) for row in await tenant_lookup(sessions, select(literal(1)))] == [(1,)]
        assert misses == []
        conn.execute(text("select 2"))  # the same transaction, still without a tenant
    assert misses == ["unknown"]
    engine.dispose()


@pytest.mark.parametrize(
    "query",
    [
        select(literal(1)),
        select(table("staff_sessions", column("id"), schema="platform")),
        select(func.unnest([1]).table_valued("n"), table("staff_sessions", column("id"))),
    ],
)
async def test_a_committed_call_runs_functions_only(query: Any) -> None:
    """Nothing may write or read a table without a tenant, so the query is refused before a connection."""

    def sessions() -> None:
        raise AssertionError("a connection was asked for")

    with pytest.raises(ValueError, match="functions of the platform schema only"):
        await platform_call(cast(async_sessionmaker[AsyncSession], sessions), query)


@pytest.mark.parametrize(
    ("name", "allowed"),
    [
        (
            TENANT_LOOKUP_OPTION,
            {"shared/db/tenant_context.py"},
        ),
        ("TENANT_LOOKUP_OPTION", {
            "shared/db/tenant_context.py", "shared/db/context_guard.py", "shared/db/lookup.py",
        }),
        ("tenant_lookup", {
            "shared/db/__init__.py", "shared/db/lookup.py", "platform/infra/patient_site.py",
            "identity/infra/staff_sessions.py",  # the hospitals of a person who just proved who they are
            "scheduling/infra/display_lookup.py",  # the screen behind a TV's id or device token (0057)
        }),
        ("platform_call", {
            "shared/db/__init__.py", "shared/db/lookup.py",
            "identity/infra/staff_sessions.py",  # the session behind a cookie: also its idle end and activity
            "identity/infra/local_identity.py",  # a sign-in before its session: tries, locks, codes
        }),
    ],
)  # fmt: skip
def test_only_listed_callers_run_without_a_tenant(name: str, allowed: set[str]) -> None:
    """A new caller is a new way into the database without a tenant: add it here in the same review."""
    users = {
        path.relative_to(SRC).as_posix()
        for path in SRC.rglob("*.py")
        if re.search(rf"\b{name}\b", path.read_text(encoding="utf-8"))
    }
    assert users == allowed
