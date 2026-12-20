"""Holidays: days a branch, or every branch, is closed or keeps shorter hours (E01-S01; data LLD holidays).

Availability already leaves them out (`scheduling.infra.availability_repo`, uq_holidays_day). A branch's
holiday needs `branches.manage` at that branch; a holiday of every branch belongs to the hospital and needs
`organisation.manage`. Reading needs `organisation.read`: every holiday of every branch the caller reaches,
and the hospital's. Another branch's holiday is not found. Each change is audited with ids, the date and the
kind; the name is the hospital's own text, not personal data, and is left out of the audit all the same.
"""

from dataclasses import dataclass
from datetime import date, time, timedelta
from typing import Final, Literal
from uuid import UUID

from sqlalchemy import or_, select
from sqlalchemy.exc import IntegrityError

from clinic.identity.app.access import HOSPITAL, Place, StaffPrincipal
from clinic.identity.domain.permissions import Permission
from clinic.org.domain.errors import HolidayExistsError
from clinic.org.infra.models import Branch, Holiday
from clinic.shared.db.unit_of_work import SessionSource, UnitOfWork
from clinic.shared.errors import FieldProblem, NotFound, ValidationProblem
from clinic.shared.ports import AuditEntry, AuditWriter
from clinic.shared.tenancy import current_tenant

MAX_SPAN: Final = timedelta(days=400)  # a list covers about a year; the screen asks per year
UNIQUE_DAY: Final = "uq_holidays_day"

type Kind = Literal["closed", "reduced_hours"]


@dataclass(frozen=True)
class HolidayDraft:
    branch_id: UUID | None  # None: every branch
    day: date
    name: str
    kind: Kind
    open_from: time | None = None
    open_to: time | None = None


@dataclass(frozen=True)
class HolidayView:
    id: UUID
    branch_id: UUID | None
    day: date
    name: str
    kind: str
    open_from: time | None
    open_to: time | None


def _view(row: Holiday) -> HolidayView:
    return HolidayView(
        row.id, row.branch_id, row.holiday_date, row.name, row.kind, row.open_from, row.open_to
    )


def _manager(branch_id: UUID | None) -> tuple[Permission, Place]:
    if branch_id is None:
        return Permission.ORGANISATION_MANAGE, HOSPITAL
    return Permission.BRANCHES_MANAGE, Place(branch_id)


def _problems(draft: HolidayDraft) -> list[FieldProblem]:
    problems = []
    if not 1 <= len(draft.name) <= 120:
        problems.append(FieldProblem("/name", "length", "Give the holiday a name of up to 120 characters."))
    if draft.kind == "reduced_hours":
        if draft.open_from is None or draft.open_to is None or draft.open_to <= draft.open_from:
            problems.append(
                FieldProblem("/open_to", "hours", "Give the opening and closing time, closing after opening.")
            )
    elif draft.open_from is not None or draft.open_to is not None:
        problems.append(
            FieldProblem("/open_from", "hours_on_closed_day", "A closed day has no opening hours.")
        )
    return problems


class Holidays:
    def __init__(self, router: SessionSource, audit: AuditWriter) -> None:
        self._router = router
        self._audit = audit

    async def list(
        self, principal: StaffPrincipal, start: date, end: date, branch_id: UUID | None = None
    ) -> list[HolidayView]:
        """The hospital's holidays and those of the branches the caller reaches, between two dates."""
        if end < start or end - start > MAX_SPAN:
            raise ValidationProblem(
                "Choose a date range of up to about a year.",
                [FieldProblem("/to", "range", "End on or after the start, within about a year.")],
            )
        place = Place(branch_id) if branch_id else None
        reach = principal.access.authorize(Permission.ORGANISATION_READ, place)
        query = select(Holiday).where(Holiday.holiday_date.between(start, end))
        if branch_id is not None:
            query = query.where(or_(Holiday.branch_id.is_(None), Holiday.branch_id == branch_id))
        async with UnitOfWork(self._router, current_tenant()) as uow:
            rows = (await uow.session.scalars(query.order_by(Holiday.holiday_date, Holiday.branch_id))).all()
        return [
            _view(row)
            for row in rows
            if row.branch_id is None or any(grant.covers(Place(row.branch_id)) for grant in reach.grants)
        ]

    async def create(self, principal: StaffPrincipal, draft: HolidayDraft) -> HolidayView:
        permission, place = _manager(draft.branch_id)
        principal.access.authorize(permission, place)
        problems = _problems(draft)
        if problems:
            raise ValidationProblem("Some holiday details are not valid. Nothing was saved.", problems)
        try:
            async with UnitOfWork(self._router, current_tenant()) as uow:
                if draft.branch_id is not None and await uow.session.get(Branch, draft.branch_id) is None:
                    raise NotFound("Branch not found.")
                row = Holiday(
                    branch_id=draft.branch_id,
                    holiday_date=draft.day,
                    name=draft.name,
                    kind=draft.kind,
                    open_from=draft.open_from,
                    open_to=draft.open_to,
                    created_by=principal.user_id,
                    updated_by=principal.user_id,
                )
                uow.session.add(row)
                await uow.session.flush()
                self._audit.write(uow.session, _entry("holiday.created", row))
                return _view(row)
        except IntegrityError as error:
            if UNIQUE_DAY not in str(error.orig):
                raise
            raise HolidayExistsError(
                "That day already has a holiday here. Change or remove it instead."
            ) from None

    async def delete(self, principal: StaffPrincipal, holiday_id: UUID) -> None:
        async with UnitOfWork(self._router, current_tenant()) as uow:
            row = await uow.session.get(Holiday, holiday_id)
            if row is None:
                raise NotFound("Holiday not found.")
            permission, place = _manager(row.branch_id)
            readable = row.branch_id is None or principal.access.reaches(Permission.ORGANISATION_READ, place)
            if not readable:  # another branch's holiday is not this caller's to see
                raise NotFound("Holiday not found.")
            principal.access.authorize(permission, place)
            await uow.session.delete(row)
            self._audit.write(uow.session, _entry("holiday.deleted", row))


def _entry(action: str, row: Holiday) -> AuditEntry:
    return AuditEntry(
        action=action,
        entity_type="holiday",
        entity_id=str(row.id),
        branch_id=row.branch_id,
        args={
            "holiday_id": str(row.id),
            "branch_id": None if row.branch_id is None else str(row.branch_id),
            "date": row.holiday_date.isoformat(),
            "kind": row.kind,
        },
    )
