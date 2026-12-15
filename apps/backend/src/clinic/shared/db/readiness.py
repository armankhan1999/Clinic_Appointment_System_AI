"""The tenant-free readiness probe (P1-S03-AC2): `select 1` on a connection, for the processes whose readiness
has no tenant (the gateway, the worker and the scheduler). The api probes through `tenant_session` instead."""

from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncEngine

from clinic.shared.health import Readiness


def database_probe(engine: AsyncEngine) -> Readiness:
    """`select 1` on a connection of `engine`, which must carry no tenant-context guard: the probe reads no
    table, so it sets no tenant, and a guarded engine would report every probe as `tenant_context_missing`."""

    async def probe() -> bool:
        async with engine.connect() as connection:
            await connection.execute(text("select 1"))
        return True

    return probe
