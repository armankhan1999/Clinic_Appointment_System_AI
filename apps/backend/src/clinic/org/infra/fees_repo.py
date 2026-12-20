"""The fee row that applies to one visit (E01-S05-T01, E09-S02-T02; data LLD 3.4).

A row matches when each of its doctor, department and branch is either NULL (every one) or the visit's, its
visit type is the visit's, and its dates contain the visit's calendar date on the branch's clock
(`effective_to` is the first day it no longer holds). Of the rows that match, the most specific wins: a
doctor's row over a department's, a department's over a hospital-wide one, and a branch override over the
central row of the same scope. The exclusion constraint keeps one row per scope and date, so the order below
has no ties. `ix_fee_schedules_lookup` (tenant_id, visit_type, branch_id, doctor_id, department_id,
effective_from DESC) serves the query.
"""

from collections.abc import Sequence
from dataclasses import dataclass
from datetime import date
from uuid import UUID

from sqlalchemy import ColumnElement, SQLColumnExpression, and_, exists, or_, select, true
from sqlalchemy.ext.asyncio import AsyncSession

from clinic.db.models import Appointment, Doctor
from clinic.org.infra.models import Branch, Department, FeeSchedule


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


@dataclass(frozen=True, slots=True)
class ItemFilter:
    branch_id: UUID | None = None
    central: bool = False  # only the rows that hold at every branch
    department_id: UUID | None = None
    doctor_id: UUID | None = None
    visit_type: str | None = None
    on: date | None = None  # only the rows whose dates contain this day


def _same(column: SQLColumnExpression[UUID | None], value: UUID | None) -> ColumnElement[bool]:
    """NULL-safe equality, as the exclusion constraint's coalesce compares a scope."""
    return column.is_(None) if value is None else column == value


@dataclass(frozen=True, slots=True)
class Scope:
    branch_id: UUID | None
    department_id: UUID | None
    doctor_id: UUID | None
    visit_type: str


async def overlapping(
    session: AsyncSession, scope: Scope, start: date, end: date | None, *, besides: UUID | None = None
) -> FeeSchedule | None:
    """A row of the same scope whose dates meet [start, end); the exclusion constraint has the last word."""
    query = select(FeeSchedule).where(
        _same(FeeSchedule.branch_id, scope.branch_id),
        _same(FeeSchedule.department_id, scope.department_id),
        _same(FeeSchedule.doctor_id, scope.doctor_id),
        FeeSchedule.visit_type == scope.visit_type,
        or_(FeeSchedule.effective_to.is_(None), FeeSchedule.effective_to > start),
        FeeSchedule.effective_from < end if end is not None else true(),
        FeeSchedule.id != besides if besides is not None else true(),
    )
    return await session.scalar(query.order_by(FeeSchedule.effective_from).limit(1))


async def price_master(session: AsyncSession, branch_id: UUID) -> str | None:
    """'slotsense' or 'his'; None when the branch is not the tenant's."""
    return await session.scalar(select(Branch.price_master).where(Branch.id == branch_id))


async def his_branches(session: AsyncSession, branch_ids: Sequence[UUID]) -> set[UUID]:
    if not branch_ids:
        return set()
    rows = await session.scalars(
        select(Branch.id).where(Branch.id.in_(branch_ids), Branch.price_master == "his")
    )
    return set(rows)


async def missing_references(session: AsyncSession, scope: Scope) -> list[str]:
    """The names of the scope's ids that are not the tenant's: branch_id, department_id, doctor_id."""
    checks: list[tuple[str, ColumnElement[bool]]] = []
    if scope.branch_id is not None:
        checks.append(("branch_id", exists().where(Branch.id == scope.branch_id)))
    if scope.department_id is not None:
        checks.append(("department_id", exists().where(Department.id == scope.department_id)))
    if scope.doctor_id is not None:
        checks.append(("doctor_id", exists().where(Doctor.id == scope.doctor_id)))
    if not checks:
        return []
    found = (await session.execute(select(*(check for _, check in checks)))).one()
    return [name for (name, _), present in zip(checks, found, strict=True) if not present]


async def used_by_bookings(session: AsyncSession, fee_id: UUID) -> bool:
    return bool(await session.scalar(select(exists().where(Appointment.fee_schedule_id == fee_id))))


async def list_items(
    session: AsyncSession, where: ItemFilter, *, after: UUID | None, limit: int
) -> Sequence[FeeSchedule]:
    """Rows in id order (uuid7, so oldest first), `limit + 1` of them so the caller knows of a next page."""
    conditions: list[ColumnElement[bool]] = []
    if where.central:
        conditions.append(FeeSchedule.branch_id.is_(None))
    elif where.branch_id is not None:
        conditions.append(FeeSchedule.branch_id == where.branch_id)
    if where.department_id is not None:
        conditions.append(FeeSchedule.department_id == where.department_id)
    if where.doctor_id is not None:
        conditions.append(FeeSchedule.doctor_id == where.doctor_id)
    if where.visit_type is not None:
        conditions.append(FeeSchedule.visit_type == where.visit_type)
    if where.on is not None:
        conditions.append(
            and_(
                FeeSchedule.effective_from <= where.on,
                or_(FeeSchedule.effective_to.is_(None), FeeSchedule.effective_to > where.on),
            )
        )
    if after is not None:
        conditions.append(FeeSchedule.id > after)
    query = select(FeeSchedule).where(*conditions).order_by(FeeSchedule.id).limit(limit + 1)
    return (await session.scalars(query)).all()
