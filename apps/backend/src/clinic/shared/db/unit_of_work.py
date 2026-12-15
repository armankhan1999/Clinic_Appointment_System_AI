"""One transaction bound to one tenant (backend LLD 6.4; data LLD 2.4, 2.6; P2-S02-AC2)."""

from __future__ import annotations

from types import TracebackType
from typing import Self

from sqlalchemy.ext.asyncio import AsyncSession, AsyncSessionTransaction

from clinic.shared.db.router import DbRouter
from clinic.shared.db.tenant_context import SET_CONTEXT, context_parameters
from clinic.shared.tenancy import TenantContext


class UnitOfWork:
    """Opens one transaction whose first statement sets the tenant, actor and request id for that transaction
    only; commits when the block ends normally and rolls back when it raises.

    Leave the block to commit; do not call `session.commit()` inside it. A statement after such a commit runs
    in a new transaction without a tenant, which `clinic.current_tenant_id()` refuses with SQLSTATE 42501.
    """

    def __init__(self, router: DbRouter, ctx: TenantContext) -> None:
        self._router = router
        self._ctx = ctx
        self._session: AsyncSession | None = None
        self._transaction: AsyncSessionTransaction | None = None

    @property
    def context(self) -> TenantContext:
        return self._ctx

    @property
    def session(self) -> AsyncSession:
        if self._session is None:
            raise RuntimeError("the unit of work is not open; use it as 'async with UnitOfWork(...)'")
        return self._session

    async def __aenter__(self) -> Self:
        engine = self._router.engine_for(self._ctx.db_route)
        session = AsyncSession(engine, expire_on_commit=False)
        try:
            transaction = await session.begin()
            await session.execute(SET_CONTEXT, context_parameters(self._ctx))
        except BaseException:
            await session.close()
            raise
        self._session, self._transaction = session, transaction
        return self

    async def __aexit__(
        self, exc_type: type[BaseException] | None, exc: BaseException | None, tb: TracebackType | None
    ) -> None:
        session, transaction = self.session, self._transaction
        if transaction is None:  # set together with the session in __aenter__
            raise RuntimeError("the unit of work has no transaction")
        self._session = self._transaction = None
        try:
            if exc_type is None:
                await transaction.commit()
            else:
                await transaction.rollback()
        finally:
            await session.close()
