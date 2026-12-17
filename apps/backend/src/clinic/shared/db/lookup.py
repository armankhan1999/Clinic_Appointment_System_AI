"""The database read that runs before a tenant is known (backend LLD 6.3).

A request from a browser names only a host, so the tenant has to be looked up first, through a function of the
platform schema that returns ids and status. Nothing else may run without a tenant:
tests/unit/test_tenant_lookup.py lists the callers.
"""

from collections.abc import Sequence
from typing import Any

from sqlalchemy import Row, Select
from sqlalchemy.ext.asyncio import AsyncSession

from clinic.shared.db.router import POOLED_ROUTE, DbRouter
from clinic.shared.db.tenant_context import TENANT_LOOKUP_OPTION
from clinic.shared.db.unit_of_work import SessionSource


async def tenant_lookup(source: SessionSource, query: Select[Any]) -> Sequence[Row[Any]]:
    """The rows of one lookup on the shared cluster, where the platform schema lives (data LLD 2.2).

    The connection guard lets this one statement pass. It does not count as a tenant context, so any other
    statement on the same connection is still reported.
    """
    session = AsyncSession(source.engine_for(POOLED_ROUTE)) if isinstance(source, DbRouter) else source()
    async with session:
        result = await session.execute(query, execution_options={TENANT_LOOKUP_OPTION: True})
        rows: Sequence[Row[Any]] = result.all()
    return rows
