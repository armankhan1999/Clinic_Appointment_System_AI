"""The one database read that runs before a tenant is known (backend LLD 6.3; data LLD 4.5).

`tenant_lookup` is for the platform schema's lookup functions. The connection guard lets its statement pass
and still reports every other statement of the same connection.
"""

import re
from pathlib import Path
from typing import Any, cast

import pytest
from sqlalchemy import create_engine, literal, select, text
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from clinic.shared.db import install_context_guard, tenant_lookup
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
        }),
    ],
)  # fmt: skip
def test_only_the_host_lookup_runs_without_a_tenant(name: str, allowed: set[str]) -> None:
    """A new caller is a new way into the database without a tenant: add it here in the same review."""
    users = {
        path.relative_to(SRC).as_posix()
        for path in SRC.rglob("*.py")
        if re.search(rf"\b{name}\b", path.read_text(encoding="utf-8"))
    }
    assert users == allowed
