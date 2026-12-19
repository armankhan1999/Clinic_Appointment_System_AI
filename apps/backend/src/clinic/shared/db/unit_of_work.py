"""One transaction bound to one tenant (backend LLD 6.4; data LLD 2.4, 2.6; P2-S02-AC2)."""

from __future__ import annotations

from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from types import TracebackType
from typing import Self

from sqlalchemy.ext.asyncio import AsyncSession, AsyncSessionTransaction, async_sessionmaker

from clinic.shared.db.router import POOLED_ROUTE, DbRouter, UnknownDbRouteError
from clinic.shared.db.tenant_context import SET_CONTEXT, context_parameters
from clinic.shared.db.tenant_filter import TENANT_FILTER_KEY
from clinic.shared.outbox import OutboxWriter
from clinic.shared.tenancy import TenantContext, current_tenant

# Phase 1 services hold a session factory rather than a router until they move to repositories (release N0,
# data LLD 4.5). A factory is bound to the pooled database, so it serves the pooled route only.
type SessionSource = DbRouter | async_sessionmaker[AsyncSession]


class UnitOfWork:
    """Opens one transaction whose first statement sets the tenant, actor and request id for that transaction
    only; commits when the block ends normally and rolls back when it raises.

    Leave the block to commit; do not call `session.commit()` inside it. A statement after such a commit runs
    in a new transaction without a tenant, which `clinic.current_tenant_id()` refuses with SQLSTATE 42501.
    Every ORM query in the block also carries `WHERE tenant_id = :tenant` (tenant_filter.py). Domain events
    go through `outbox`, whose rows commit or roll back with the block (backend LLD 6.6).
    """

    def __init__(self, router: SessionSource, ctx: TenantContext) -> None:
        self._router = router
        self._ctx = ctx
        self._session: AsyncSession | None = None
        self._transaction: AsyncSessionTransaction | None = None
        self._outbox: OutboxWriter | None = None

    @property
    def context(self) -> TenantContext:
        return self._ctx

    @property
    def session(self) -> AsyncSession:
        if self._session is None:
            raise RuntimeError("the unit of work is not open; use it as 'async with UnitOfWork(...)'")
        return self._session

    @property
    def outbox(self) -> OutboxWriter:
        if self._outbox is None:
            raise RuntimeError("the unit of work is not open; use it as 'async with UnitOfWork(...)'")
        return self._outbox

    def separate(self) -> UnitOfWork:
        """Another transaction for the same tenant and role, for what must stay when this one rolls back."""
        return UnitOfWork(self._router, self._ctx)

    def _new_session(self) -> AsyncSession:
        if isinstance(self._router, DbRouter):
            return AsyncSession(self._router.engine_for(self._ctx.db_route), expire_on_commit=False)
        if self._ctx.db_route != POOLED_ROUTE:
            raise UnknownDbRouteError(f"no database engine for route {self._ctx.db_route!r}")
        return self._router()

    async def __aenter__(self) -> Self:
        session = self._new_session()
        session.info[TENANT_FILTER_KEY] = self._ctx.tenant_id
        try:
            transaction = await session.begin()
            await session.execute(SET_CONTEXT, context_parameters(self._ctx))
        except BaseException:
            await session.close()
            raise
        self._session, self._transaction = session, transaction
        self._outbox = OutboxWriter(session, self._ctx)
        return self

    async def __aexit__(
        self, exc_type: type[BaseException] | None, exc: BaseException | None, tb: TracebackType | None
    ) -> None:
        session, transaction = self.session, self._transaction
        if transaction is None:  # set together with the session in __aenter__
            raise RuntimeError("the unit of work has no transaction")
        self._session = self._transaction = None
        self._outbox = None
        try:
            if exc_type is None:
                await transaction.commit()
            else:
                await transaction.rollback()
        finally:
            await session.close()


@asynccontextmanager
async def tenant_session(sessions: async_sessionmaker[AsyncSession]) -> AsyncIterator[AsyncSession]:
    """A unit of work for the current tenant over a Phase 1 session factory; commits when the block ends.

    Raises `MissingTenantContext` before connecting when no edge entered a tenant scope (P2-S02-AC3).
    """
    async with UnitOfWork(sessions, current_tenant()) as uow:
        yield uow.session
