"""Maps a tenant's database route to an engine (backend LLD 6.4; data LLD 2.7)."""

from __future__ import annotations

from typing import Final

from sqlalchemy.ext.asyncio import AsyncEngine

from clinic.config import DatabaseSettings, DbTarget
from clinic.db.session import make_engine

POOLED_ROUTE: Final = "pooled"


class UnknownDbRouteError(LookupError):
    """A tenant is routed to a database this process has no engine for.

    Never answered with the pooled engine: that would put a dedicated tenant's rows in the shared cluster.
    """


class DbRouter:
    """One engine per database cluster, chosen by `TenantContext.db_route`, so no business code knows which
    database it is on (ADR-205).

    Today only the pooled cluster exists. Dedicated clusters come from the tenant catalog
    (`platform.db_clusters`, data LLD 2.7) and get their own engines here.
    """

    def __init__(self, pooled: AsyncEngine) -> None:
        self._engines: dict[str, AsyncEngine] = {POOLED_ROUTE: pooled}

    @classmethod
    def from_settings(cls, settings: DatabaseSettings, target: DbTarget) -> DbRouter:
        """The pooled engine with Phase 1's bounds and the statement cache from DB_STATEMENT_CACHE_SIZE."""
        return cls(make_engine(target, settings, statement_cache_size=settings.db_statement_cache_size))

    @property
    def routes(self) -> tuple[str, ...]:
        """Every database this process can reach, for work that visits all tenants (the outbox relay)."""
        return tuple(self._engines)

    def engine_for(self, route: str) -> AsyncEngine:
        try:
            return self._engines[route]
        except KeyError:
            raise UnknownDbRouteError(f"no database engine for route {route!r}") from None

    async def dispose(self) -> None:
        for engine in self._engines.values():
            await engine.dispose()
