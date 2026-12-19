"""The fee master: one structured, dated price list for the assistant, profiles, bookings and payments
(E09-S02, E01-S05; backend LLD 6.9 FeeMaster; ADR-215 prices only from SQL).

`fee_for` is the only way any part of the product learns a price. The model never computes or changes one: the
assistant's fee tool and the booking both call it and quote what it returns.
"""

from datetime import datetime
from typing import Protocol
from uuid import UUID

from sqlalchemy.ext.asyncio import AsyncSession

from clinic.org.contracts import FeeQuery, FeeQuote
from clinic.org.infra.fees_repo import applicable_fee


class LastVisit(Protocol):
    """The start of the person's last completed visit with the doctor before `before`. Scheduling serves it
    (`clinic.scheduling.contracts.last_completed_visit`) and the app wires it in, so org never imports
    scheduling's services."""

    async def __call__(
        self, session: AsyncSession, *, person_id: UUID, doctor_id: UUID, before: datetime
    ) -> datetime | None: ...


class FeeMaster:
    def __init__(self, *, last_visit: LastVisit) -> None:
        self._last_visit = last_visit

    async def fee_for(self, session: AsyncSession, query: FeeQuery) -> FeeQuote | None:
        visit_on = query.visit_at.astimezone(query.zone).date()
        row = await applicable_fee(
            session,
            doctor_id=query.doctor_id,
            branch_id=query.branch_id,
            department_id=query.department_id,
            visit_type=query.visit_type,
            visit_on=visit_on,
        )
        if row is None:
            return None
        free = await self._free_follow_up(session, query, row.follow_up_window_days)
        return FeeQuote(
            fee_schedule_id=row.id,
            fee_paise=0 if free else row.fee_paise,
            listed_paise=row.fee_paise,
            currency=row.currency,
            tax_rate_bp=row.tax_rate_bp,
            effective_from=row.effective_from,
            follow_up_free=free,
            source=row.source,
        )

    async def _free_follow_up(self, session: AsyncSession, query: FeeQuery, window_days: int | None) -> bool:
        """A follow-up is free when the last completed visit with the doctor was `window_days` calendar days
        ago or less on the branch's clock: day 7 of a 7-day window is free, day 8 is charged (E09-S02-AC4)."""
        if query.visit_type != "follow_up" or window_days is None or query.person_id is None:
            return False
        last = await self._last_visit(
            session, person_id=query.person_id, doctor_id=query.doctor_id, before=query.visit_at
        )
        if last is None:
            return False
        days = (query.visit_at.astimezone(query.zone).date() - last.astimezone(query.zone).date()).days
        return days <= window_days
