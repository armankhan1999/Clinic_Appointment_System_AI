"""Which tenants have work due: the one question that is asked across tenants, so before there is a tenant
context (revision 0005; backend LLD 8.3). The definer function answers with ids only; the work itself is then
done per tenant in a unit of work."""

from collections.abc import Sequence
from datetime import timedelta
from uuid import UUID

from sqlalchemy import Uuid, func, select
from sqlalchemy.ext.asyncio import AsyncEngine


def schema_of(engine: AsyncEngine) -> str:
    """The schema that the engine puts before every mapped table; a function needs it spelled out."""
    return str(engine.get_execution_options()["schema_translate_map"][None])


async def outbox_due_tenants(engine: AsyncEngine, *, behind: timedelta, limit: int) -> Sequence[UUID]:
    """Tenants with an unpublished event that has been due for longer than `behind`, the oldest due first.

    As in `database_probe`, `engine` must carry no tenant-context guard.
    """
    lookup = getattr(func, schema_of(engine)).outbox_due_tenants(func.now() - behind, limit, type_=Uuid())
    async with engine.connect() as connection:
        return (await connection.scalars(select(lookup.column_valued("tenant_id")))).all()


async def inbox_due_tenants(engine: AsyncEngine, *, behind: timedelta, limit: int) -> Sequence[UUID]:
    """Tenants with webhook events still to announce that arrived at least `behind` ago, the oldest first
    (revision 0029). Suspended and offboarding tenants are included."""
    lookup = getattr(func, schema_of(engine)).inbox_due_tenants(func.now() - behind, limit, type_=Uuid())
    async with engine.connect() as connection:
        return (await connection.scalars(select(lookup.column_valued("tenant_id")))).all()


async def inbox_purge_tenants(
    engine: AsyncEngine, *, clear_after: timedelta, delete_after: timedelta, limit: int
) -> Sequence[UUID]:
    """Tenants with an ended webhook event whose payload is `clear_after` past its `purge_after`, or that
    arrived more than `delete_after` ago (revision 0029, RC-INT)."""
    lookup = getattr(func, schema_of(engine)).inbox_purge_tenants(
        func.now() - clear_after, func.now() - delete_after, limit, type_=Uuid()
    )
    async with engine.connect() as connection:
        return (await connection.scalars(select(lookup.column_valued("tenant_id")))).all()
