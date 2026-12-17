"""The database calls that run before a tenant is known (backend LLD 6.3).

A request from a browser names only a host, a session cookie or an email, so the tenant has to be found first,
through a function of the platform schema. Nothing else may run without a tenant:
tests/unit/test_tenant_lookup.py lists the callers of both functions here.
"""

from collections.abc import Sequence
from typing import Any

from sqlalchemy import Row, Select, TableValuedAlias
from sqlalchemy.ext.asyncio import AsyncSession

from clinic.shared.db.router import POOLED_ROUTE, DbRouter
from clinic.shared.db.tenant_context import TENANT_LOOKUP_OPTION
from clinic.shared.db.unit_of_work import SessionSource


def _shared_cluster(source: SessionSource) -> AsyncSession:
    """A session on the cluster where the platform schema lives (data LLD 2.2)."""
    return AsyncSession(source.engine_for(POOLED_ROUTE)) if isinstance(source, DbRouter) else source()


async def tenant_lookup(source: SessionSource, query: Select[Any]) -> Sequence[Row[Any]]:
    """The rows of one lookup. Nothing is committed.

    The connection guard lets this one statement pass. It does not count as a tenant context, so any other
    statement on the same connection is still reported.
    """
    async with _shared_cluster(source) as session:
        result = await session.execute(query, execution_options={TENANT_LOOKUP_OPTION: True})
        rows: Sequence[Row[Any]] = result.all()
    return rows


async def platform_call(source: SessionSource, query: Select[Any]) -> Sequence[Row[Any]]:
    """The rows of one call of a platform function that also writes, committed (D-77).

    Staff sign-in and the session behind a cookie change rows before the tenant is known. `query` selects from
    functions only, so this can never write or read a table by itself.
    """
    sources = query.get_final_froms()
    if not sources or not all(isinstance(each, TableValuedAlias) for each in sources):
        raise ValueError("platform_call runs functions of the platform schema only")
    async with _shared_cluster(source) as session, session.begin():
        result = await session.execute(query, execution_options={TENANT_LOOKUP_OPTION: True})
        rows: Sequence[Row[Any]] = result.all()
    return rows
