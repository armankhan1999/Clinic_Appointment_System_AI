"""The fee master: one structured, dated price list for the assistant, profiles, bookings and payments
(E09-S02, E01-S05; backend LLD 6.9 FeeMaster; ADR-215 prices only from SQL).

`fee_for` is the only way any part of the product learns a price. The model never computes or changes one: the
assistant's fee tool and the booking both call it and quote what it returns.
"""

from dataclasses import dataclass
from datetime import date, datetime
from typing import Final, Protocol
from uuid import UUID

from sqlalchemy import select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from clinic.identity.app.access import Place, StaffPrincipal
from clinic.identity.domain.permissions import Permission
from clinic.org.contracts import FeeQuery, FeeQuote, VisitType
from clinic.org.domain.errors import ManagedByHisError
from clinic.org.domain.money import MAX_PAISE, paise_of
from clinic.org.infra import fees_repo
from clinic.org.infra.fees_repo import applicable_fee
from clinic.org.infra.models import FeeSchedule
from clinic.shared.api.idempotency import claim, complete
from clinic.shared.api.pagination import CursorPage, Cursors
from clinic.shared.db.unit_of_work import SessionSource, UnitOfWork
from clinic.shared.errors import Conflict, FieldProblem, NotFound, PreconditionFailed, ValidationProblem
from clinic.shared.ports import AuditEntry, AuditWriter
from clinic.shared.tenancy import current_tenant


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


# --- the price list staff keep (E09-S02-T02, E01-S05-T02; backend LLD 7.3 fee-items) ---------------------

FEE_OVERLAP: Final = "ex_fee_schedules_no_overlap"
CREATE_SCOPE: Final = "POST /fee-items"


@dataclass(frozen=True, slots=True)
class FeeItemView:
    id: UUID
    branch_id: UUID | None
    department_id: UUID | None
    doctor_id: UUID | None
    visit_type: str
    fee_paise: int
    currency: str
    tax_rate_bp: int
    follow_up_window_days: int | None
    effective_from: date
    effective_to: date | None
    source: str
    synced_at: datetime | None
    version: int
    read_only: bool  # from the hospital system: shown as 'From HIS', never changed here


@dataclass(frozen=True, slots=True)
class FeeDraft:
    visit_type: VisitType
    fee_rupees: str
    effective_from: date
    branch_id: UUID | None = None
    department_id: UUID | None = None
    doctor_id: UUID | None = None
    tax_rate_bp: int = 0
    follow_up_window_days: int | None = None
    effective_to: date | None = None


@dataclass(frozen=True, slots=True)
class FeeChange:
    """`effective_from` later than the item's own starts a new version from that day and ends this one; the
    item's own date changes it in place, which a fee already used by a booking refuses."""

    fee_rupees: str | None = None
    tax_rate_bp: int | None = None
    follow_up_window_days: int | None = None
    effective_from: date | None = None
    effective_to: date | None = None

    @property
    def prices(self) -> bool:
        return (self.fee_rupees, self.tax_rate_bp, self.follow_up_window_days) != (None, None, None)


@dataclass(frozen=True, slots=True)
class FeeCreated:
    item: FeeItemView
    replayed: bool


@dataclass(frozen=True, slots=True)
class FeeChanged:
    item: FeeItemView  # the version in force from the change's date
    previous: FeeItemView | None  # the version it ended, when the change started a new one


class FeeItems:
    def __init__(self, router: SessionSource, audit: AuditWriter, cursors: Cursors) -> None:
        self._router = router
        self._audit = audit
        self._cursors = cursors

    async def list(
        self, where: fees_repo.ItemFilter, cursor: str | None, limit: int
    ) -> CursorPage[FeeItemView]:
        """Every signed-in staff member may read prices: the front desk quotes them (LLD 7.3: Staff)."""
        after = self._cursors.decode(cursor) if cursor else None
        async with UnitOfWork(self._router, current_tenant()) as uow:
            rows = await fees_repo.list_items(uow.session, where, after=after, limit=limit)
            his = await fees_repo.his_branches(uow.session, [r.branch_id for r in rows if r.branch_id])
            return self._cursors.page([_item(r, his) for r in rows], limit, [r.id for r in rows])

    async def create(self, principal: StaffPrincipal, draft: FeeDraft, idempotency_key: str) -> FeeCreated:
        principal.access.authorize(Permission.FEES_MANAGE, Place(draft.branch_id, draft.department_id))
        paise, problems = _draft_problems(draft)
        actor = f"staff:{principal.user_id}"
        scope = fees_repo.Scope(draft.branch_id, draft.department_id, draft.doctor_id, draft.visit_type)
        try:
            async with UnitOfWork(self._router, current_tenant()) as uow:
                session = uow.session
                replay = await claim(
                    session,
                    scope=f"{actor}:{CREATE_SCOPE}",
                    key=idempotency_key,
                    actor=actor,
                    body=_body(draft),
                )
                if replay is not None and replay.resource_id is not None:
                    return FeeCreated(await _read(session, replay.resource_id), replayed=True)
                problems += [
                    FieldProblem(f"/{name}", "not_found", "Not found.")
                    for name in await fees_repo.missing_references(session, scope)
                ]
                if problems:
                    raise ValidationProblem("Some fee details are not valid. Nothing was saved.", problems)
                if draft.branch_id and await fees_repo.price_master(session, draft.branch_id) == "his":
                    raise ManagedByHisError("This branch's prices come from the hospital system.")
                await _refuse_overlap(session, scope, draft.effective_from, draft.effective_to, None)
                row = FeeSchedule(
                    branch_id=draft.branch_id,
                    department_id=draft.department_id,
                    doctor_id=draft.doctor_id,
                    visit_type=draft.visit_type,
                    fee_paise=paise,
                    tax_rate_bp=draft.tax_rate_bp,
                    follow_up_window_days=draft.follow_up_window_days,
                    effective_from=draft.effective_from,
                    effective_to=draft.effective_to,
                    created_by=principal.user_id,
                    updated_by=principal.user_id,
                )
                session.add(row)
                await session.flush()
                self._audit.write(session, _price_changed(row, None))
                await complete(
                    session,
                    scope=f"{actor}:{CREATE_SCOPE}",
                    key=idempotency_key,
                    status=201,
                    resource_type="fee_item",
                    resource_id=row.id,
                )
                return FeeCreated(await _read(session, row.id), replayed=False)
        except IntegrityError as error:
            _raise_if_overlap(error)
            raise

    async def change(
        self, principal: StaffPrincipal, fee_item_id: UUID, expected_version: int, change: FeeChange
    ) -> FeeChanged:
        try:
            async with UnitOfWork(self._router, current_tenant()) as uow:
                return await self._change(uow.session, principal, fee_item_id, expected_version, change)
        except IntegrityError as error:
            _raise_if_overlap(error)
            raise

    async def _change(
        self,
        session: AsyncSession,
        principal: StaffPrincipal,
        fee_item_id: UUID,
        expected_version: int,
        change: FeeChange,
    ) -> FeeChanged:
        row = await session.scalar(select(FeeSchedule).where(FeeSchedule.id == fee_item_id).with_for_update())
        if row is None:
            raise NotFound("Fee item not found.")
        principal.access.authorize(Permission.FEES_MANAGE, Place(row.branch_id, row.department_id))
        if row.version != expected_version:
            raise PreconditionFailed("This price was changed meanwhile. Please reload it and try again.")
        if row.source == "his" or (
            row.branch_id and await fees_repo.price_master(session, row.branch_id) == "his"
        ):
            raise ManagedByHisError("This price comes from the hospital system. Change it there.")
        paise, problems = _change_problems(row, change)
        if problems:
            raise ValidationProblem("Some fee details are not valid. Nothing was saved.", problems)
        scope = fees_repo.Scope(row.branch_id, row.department_id, row.doctor_id, row.visit_type)
        starts = change.effective_from or row.effective_from
        before = _item(row, set())
        if change.prices and starts > row.effective_from:
            new_to = change.effective_to if change.effective_to is not None else row.effective_to
            await _refuse_overlap(session, scope, starts, new_to, row.id)
            row.effective_to = starts
            row.version += 1
            row.updated_by = principal.user_id
            await session.flush()
            successor = FeeSchedule(
                branch_id=row.branch_id,
                department_id=row.department_id,
                doctor_id=row.doctor_id,
                visit_type=row.visit_type,
                fee_paise=row.fee_paise if paise is None else paise,
                currency=row.currency,
                tax_rate_bp=row.tax_rate_bp if change.tax_rate_bp is None else change.tax_rate_bp,
                follow_up_window_days=change.follow_up_window_days or row.follow_up_window_days,
                effective_from=starts,
                effective_to=new_to,
                created_by=principal.user_id,
                updated_by=principal.user_id,
            )
            session.add(successor)
            await session.flush()
            self._audit.write(session, _price_changed(successor, before))
            return FeeChanged(await _read(session, successor.id), await _read(session, row.id))
        if change.prices and await fees_repo.used_by_bookings(session, row.id):
            raise Conflict(
                "Bookings already use this price. Give the change a later effective date.",
                reason="fee_in_use",
            )
        ends = change.effective_to if change.effective_to is not None else row.effective_to
        if (starts, ends) != (row.effective_from, row.effective_to):
            await _refuse_overlap(session, scope, starts, ends, row.id)
        row.effective_from, row.effective_to = starts, ends
        if paise is not None:
            row.fee_paise = paise
        if change.tax_rate_bp is not None:
            row.tax_rate_bp = change.tax_rate_bp
        if change.follow_up_window_days is not None:
            row.follow_up_window_days = change.follow_up_window_days
        row.version += 1
        row.updated_by = principal.user_id
        await session.flush()
        self._audit.write(session, _price_changed(row, before))
        return FeeChanged(await _read(session, row.id), None)


def _item(row: FeeSchedule, his_branches: set[UUID]) -> FeeItemView:
    return FeeItemView(
        id=row.id,
        branch_id=row.branch_id,
        department_id=row.department_id,
        doctor_id=row.doctor_id,
        visit_type=row.visit_type,
        fee_paise=row.fee_paise,
        currency=row.currency,
        tax_rate_bp=row.tax_rate_bp,
        follow_up_window_days=row.follow_up_window_days,
        effective_from=row.effective_from,
        effective_to=row.effective_to,
        source=row.source,
        synced_at=row.synced_at,
        version=row.version,
        read_only=row.source == "his" or row.branch_id in his_branches,
    )


async def _read(session: AsyncSession, fee_item_id: UUID) -> FeeItemView:
    row = await session.get(FeeSchedule, fee_item_id, populate_existing=True)
    if row is None:
        raise NotFound("Fee item not found.")
    his = await fees_repo.his_branches(session, [row.branch_id] if row.branch_id else [])
    return _item(row, his)


def _amount(rupees: str, pointer: str) -> tuple[int | None, list[FieldProblem]]:
    paise = paise_of(rupees)
    if paise is None or paise > MAX_PAISE:
        message = "Type the amount in rupees, for example 800 or 800.50."
        return None, [FieldProblem(pointer, "invalid_amount", message)]
    return paise, []


def _draft_problems(draft: FeeDraft) -> tuple[int, list[FieldProblem]]:
    paise, problems = _amount(draft.fee_rupees, "/fee")
    if draft.follow_up_window_days is not None and draft.visit_type != "follow_up":
        problems.append(
            FieldProblem(
                "/follow_up_window_days", "only_for_follow_up", "Only a follow-up has a free window."
            )
        )
    if draft.effective_to is not None and draft.effective_to <= draft.effective_from:
        problems.append(FieldProblem("/effective_to", "before_effective_from", "End after the first day."))
    return paise or 0, problems


def _change_problems(row: FeeSchedule, change: FeeChange) -> tuple[int | None, list[FieldProblem]]:
    paise, problems = (None, []) if change.fee_rupees is None else _amount(change.fee_rupees, "/fee")
    if change.follow_up_window_days is not None and row.visit_type != "follow_up":
        problems.append(
            FieldProblem(
                "/follow_up_window_days", "only_for_follow_up", "Only a follow-up has a free window."
            )
        )
    starts = change.effective_from or row.effective_from
    if starts < row.effective_from or (row.effective_to is not None and starts >= row.effective_to):
        problems.append(
            FieldProblem("/effective_from", "outside_item_period", "Pick a day within this price's dates.")
        )
    if change.effective_from is not None and not change.prices and starts != row.effective_from:
        problems.append(
            FieldProblem("/effective_from", "nothing_to_change", "Give the new fee for that date.")
        )
    ends = change.effective_to if change.effective_to is not None else row.effective_to
    if ends is not None and ends <= starts:
        problems.append(FieldProblem("/effective_to", "before_effective_from", "End after the first day."))
    return paise, problems


async def _refuse_overlap(
    session: AsyncSession, scope: fees_repo.Scope, start: date, end: date | None, besides: UUID | None
) -> None:
    found = await fees_repo.overlapping(session, scope, start, end, besides=besides)
    if found is not None:
        raise Conflict(
            "Another price for the same doctor, branch and visit type covers some of these dates.",
            reason="fee_period_overlap",
            period={
                "fee_item_id": str(found.id),
                "effective_from": found.effective_from.isoformat(),
                "effective_to": found.effective_to.isoformat() if found.effective_to else None,
            },
        )


def _raise_if_overlap(error: IntegrityError) -> None:
    """A race the pre-check could not see: the exclusion constraint refused the second writer."""
    if FEE_OVERLAP in str(error.orig):
        raise Conflict(
            "Another price for the same doctor, branch and visit type was saved meanwhile for these dates.",
            reason="fee_period_overlap",
        ) from error


def _body(draft: FeeDraft) -> dict[str, object]:
    return {name: getattr(draft, name) for name in draft.__dataclass_fields__}


def _price_changed(row: FeeSchedule, before: FeeItemView | None) -> AuditEntry:
    """`fees.price_changed` (E09-S02-AC6): ids, dates and paise only."""
    after = {
        "fee_paise": row.fee_paise,
        "tax_rate_bp": row.tax_rate_bp,
        "follow_up_window_days": row.follow_up_window_days,
        "effective_from": row.effective_from.isoformat(),
        "effective_to": row.effective_to.isoformat() if row.effective_to else None,
    }
    return AuditEntry(
        action="fees.price_changed",
        entity_type="fee_item",
        entity_id=str(row.id),
        branch_id=row.branch_id,
        before=None
        if before is None
        else {
            "fee_paise": before.fee_paise,
            "tax_rate_bp": before.tax_rate_bp,
            "follow_up_window_days": before.follow_up_window_days,
            "effective_from": before.effective_from.isoformat(),
            "effective_to": before.effective_to.isoformat() if before.effective_to else None,
        },
        after=after,
        args={
            "fee_item_id": str(row.id),
            "visit_type": row.visit_type,
            "old_paise": None if before is None else before.fee_paise,
            "new_paise": row.fee_paise,
            "effective_from": after["effective_from"],
        },
    )
