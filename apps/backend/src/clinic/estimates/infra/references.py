"""Estimate and insurance case numbers, one gap-free series per tenant (data LLD 3.4 tenant_counters, 3.13).

As `shared.db.counters` does for appointments: the counter row stays locked until the caller's transaction
ends, so a rollback returns its number; take it last, just before the insert. Revision 0054 made the rows for
every tenant; a tenant without one is a setup fault, raised as `MissingCounterError`.
"""

from typing import Final, Literal

import structlog
from sqlalchemy import update
from sqlalchemy.ext.asyncio import AsyncSession

from clinic.db.models import TenantCounter
from clinic.shared.db.counters import MissingCounterError, format_reference
from clinic.shared.db.tenant_filter import TENANT_FILTER_KEY
from clinic.shared.errors import MissingTenantContext

log = structlog.get_logger(__name__)

type Counter = Literal["estimate", "insurance_case"]
COUNTERS: Final[tuple[Counter, ...]] = ("estimate", "insurance_case")


async def allocate_reference(session: AsyncSession, counter: Counter) -> str:
    tenant_id = session.info.get(TENANT_FILTER_KEY)
    if tenant_id is None:
        raise MissingTenantContext()
    taken = (
        await session.execute(
            update(TenantCounter)
            .where(TenantCounter.tenant_id == tenant_id, TenantCounter.counter == counter)
            .values(next_value=TenantCounter.next_value + 1)
            .returning(TenantCounter.prefix, TenantCounter.next_value - 1)
            .execution_options(synchronize_session=False)
        )
    ).one_or_none()
    if taken is None:
        log.error("tenant_counter_missing", tenant_id=str(tenant_id), counter=counter)
        raise MissingCounterError(tenant_id, counter)
    prefix, number = taken
    return format_reference(prefix, number)
