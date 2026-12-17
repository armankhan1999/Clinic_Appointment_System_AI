"""Asks the database, as a runtime role, whether a table keeps two tenants apart (data LLD 2.5)."""

import uuid
from collections.abc import Iterable
from typing import Any

from sqlalchemy import text
from sqlalchemy.exc import DBAPIError
from sqlalchemy.ext.asyncio import AsyncConnection, AsyncEngine

from .test_tenant_foundation import schema_tx

# What every isolated table answers: own rows only, no write to or into the other tenant, nothing without one.
ISOLATED = {
    "sees other tenant": 0,
    "changes other tenant": "refused 42501",
    "deletes from other tenant": 0,
    "without a tenant": "refused 42501",
}


async def _refused(conn: AsyncConnection, statement: str, parameters: dict[str, Any] | None = None) -> str:
    try:
        async with conn.begin_nested():
            await conn.execute(text(statement), parameters or {})
    except DBAPIError as exc:
        return f"refused {getattr(exc.orig, 'sqlstate', None)}"
    return "allowed"


async def isolation_of(
    engine: AsyncEngine, schema: str, tables: Iterable[str], *, me: uuid.UUID, other: uuid.UUID
) -> dict[str, dict[str, Any]]:
    """Both tenants must hold rows of every table. An append-only table refuses the DELETE as well: pass it
    to the caller's own test."""
    report: dict[str, dict[str, Any]] = {}
    names = list(tables)
    async with schema_tx(engine, schema, me) as conn:
        for table in names:
            own, others = (
                await conn.execute(
                    text(
                        "select count(*) filter (where tenant_id = :me), "  # noqa: S608  # fixed table names
                        f"count(*) filter (where tenant_id <> :me) from {table}"
                    ),
                    {"me": me},
                )
            ).one()
            assert own > 0, f"{table}: the test wrote no row for this tenant"
            changed = await _refused(conn, f"update {table} set tenant_id = :other", {"other": other})  # noqa: S608  # fixed table names
            deleted = await conn.execute(
                text(f"delete from {table} where tenant_id = :other"),  # noqa: S608  # fixed table names
                {"other": other},
            )
            report[table] = {
                "sees other tenant": others,
                "changes other tenant": changed,
                "deletes from other tenant": deleted.rowcount,
            }
    async with schema_tx(engine, schema) as conn:
        for table in names:
            report[table]["without a tenant"] = await _refused(conn, f"select 1 from {table}")  # noqa: S608  # fixed table names
    return report
