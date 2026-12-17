"""Human-readable appointment references, one series per tenant (data LLD 1.2, 3.4, 4.3; P2-S04-T10).

Tenant 1 keeps drawing from Phase 1's sequence: until contract revision 0029 the previous release numbers its
inserts from that sequence through the column default, so the two releases never issue the same number. Every
other tenant takes the next value of its own `tenant_counters` row. That row stays locked until the caller's
transaction ends, so a booking that rolls back returns its number and the series has no gap; the price is that
one tenant's bookings queue for it, so take it last, just before the insert.

`ux_appointments_tenant_ref` (revision 0005) is the backstop.
"""

from typing import Final
from uuid import UUID

import structlog
from sqlalchemy import Sequence, select, update
from sqlalchemy.ext.asyncio import AsyncSession

from clinic.db.models import TenantCounter
from clinic.shared.db.tenant_filter import TENANT_FILTER_KEY
from clinic.shared.errors import MissingTenantContext
from clinic.shared.tenancy import TENANT_1_ID

log = structlog.get_logger(__name__)

APPOINTMENT_COUNTER: Final = "appointment"
PHASE1_PREFIX: Final = "APT"
PHASE1_SEQUENCE: Final = Sequence("appointment_ref_seq")


class MissingCounterError(RuntimeError):
    """The tenant has no row for this counter. Onboarding creates it (E05-S01-T02); allocation never does."""

    def __init__(self, tenant_id: UUID, counter: str) -> None:
        super().__init__(f"tenant {tenant_id} has no {counter!r} counter")


def format_reference(prefix: str, number: int) -> str:
    """As Phase 1's `format_appointment_ref`: at least six digits, and it keeps growing past 999999."""
    return f"{prefix}-{number:06d}"


async def allocate_appointment_ref(session: AsyncSession) -> str:
    """The next reference of the tenant whose unit of work `session` belongs to.

    Raises `MissingTenantContext` outside a unit of work and `MissingCounterError` without a counter row.
    """
    tenant_id: UUID | None = session.info.get(TENANT_FILTER_KEY)
    if tenant_id is None:
        raise MissingTenantContext()
    if tenant_id == TENANT_1_ID:
        number = (await session.execute(select(PHASE1_SEQUENCE.next_value()))).scalar_one()
        return format_reference(PHASE1_PREFIX, number)
    taken = (
        await session.execute(
            update(TenantCounter)
            .where(TenantCounter.tenant_id == tenant_id, TenantCounter.counter == APPOINTMENT_COUNTER)
            .values(next_value=TenantCounter.next_value + 1)
            .returning(TenantCounter.prefix, TenantCounter.next_value - 1)
            .execution_options(synchronize_session=False)
        )
    ).one_or_none()
    if taken is None:
        log.error("tenant_counter_missing", tenant_id=str(tenant_id), counter=APPOINTMENT_COUNTER)
        raise MissingCounterError(tenant_id, APPOINTMENT_COUNTER)
    prefix, number = taken
    return format_reference(prefix, number)
