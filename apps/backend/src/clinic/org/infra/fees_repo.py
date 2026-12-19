"""The fee row that applies to one visit (E01-S05-T01, E09-S02-T02; data LLD 3.4).

A row matches when each of its doctor, department and branch is either NULL (every one) or the visit's, its
visit type is the visit's, and its dates contain the visit's calendar date on the branch's clock
(`effective_to` is the first day it no longer holds). Of the rows that match, the most specific wins: a
doctor's row over a department's, a department's over a hospital-wide one, and a branch override over the
central row of the same scope. The exclusion constraint keeps one row per scope and date, so the order below
has no ties. `ix_fee_schedules_lookup` (tenant_id, visit_type, branch_id, doctor_id, department_id,
effective_from DESC) serves the query.
"""

from dataclasses import dataclass
from datetime import date
from uuid import UUID

from sqlalchemy import or_, select
from sqlalchemy.ext.asyncio import AsyncSession

from clinic.org.infra.models import FeeSchedule


@dataclass(frozen=True, slots=True)
class FeeRow:
    id: UUID
    fee_paise: int
    currency: str
    tax_rate_bp: int
    follow_up_window_days: int | None
    effective_from: date
    effective_to: date | None
    source: str


async def applicable_fee(
    session: AsyncSession,
    *,
    doctor_id: UUID,
    branch_id: UUID,
    department_id: UUID | None,
    visit_type: str,
    visit_on: date,
) -> FeeRow | None:
    department = (
        FeeSchedule.department_id.is_(None)
        if department_id is None
        else or_(FeeSchedule.department_id.is_(None), FeeSchedule.department_id == department_id)
    )
    row = (
        await session.execute(
            select(
                FeeSchedule.id,
                FeeSchedule.fee_paise,
                FeeSchedule.currency,
                FeeSchedule.tax_rate_bp,
                FeeSchedule.follow_up_window_days,
                FeeSchedule.effective_from,
                FeeSchedule.effective_to,
                FeeSchedule.source,
            )
            .where(
                FeeSchedule.visit_type == visit_type,
                or_(FeeSchedule.branch_id.is_(None), FeeSchedule.branch_id == branch_id),
                or_(FeeSchedule.doctor_id.is_(None), FeeSchedule.doctor_id == doctor_id),
                department,
                FeeSchedule.effective_from <= visit_on,
                or_(FeeSchedule.effective_to.is_(None), FeeSchedule.effective_to > visit_on),
            )
            .order_by(
                FeeSchedule.doctor_id.is_(None),  # False sorts first: the specific row
                FeeSchedule.department_id.is_(None),
                FeeSchedule.branch_id.is_(None),
            )
            .limit(1)
        )
    ).one_or_none()
    return None if row is None else FeeRow(*row)
