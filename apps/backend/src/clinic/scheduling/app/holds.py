"""Booking holds: a chosen time is kept for its holder while the person confirms (backend LLD 7.3 and 7.4
POST /slot-holds and DELETE /slot-holds/{hold_id}; E03-S07, E06-S03; data LLD 3.6 slot_holds, revision 0040).

A hold is a `slot_holds` row of kind `booking` for HOLD_FOR. While it is active and unexpired, search shows
the slot as taken and the database's slot guard refuses any appointment over it; ex_slot_holds_no_overlap
refuses a second hold. So one person confirms at a time and the others are told at once, with the next free
times. Placing a hold first expires the doctor's lapsed holds and releases the holder's other hold: one
holder keeps one slot at a time, which ux_slot_holds_booking_holder enforces when one holder's requests run
at once (the later one is 409 CONFLICT, reason hold_exists). Booking from the hold converts it in the
booking's own transaction before the appointment is inserted, so the hold never blocks its own booking. Only
the holder's session can use or release a hold; anyone else's id is 404.
"""

import uuid
from dataclasses import dataclass, replace
from datetime import UTC, datetime, timedelta
from typing import Final
from uuid import UUID

from sqlalchemy import func, select, update
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from clinic.identity.app.staff_auth import Client
from clinic.scheduling.app.availability import Availability, SlotOffer, offer, offer_key
from clinic.scheduling.domain.calendar import Window, free_slots
from clinic.scheduling.domain.errors import (
    HisUnavailableError,
    HoldExpired,
    SlotTaken,
    SlotUnavailableError,
)
from clinic.scheduling.infra.availability_repo import Audience, Scope
from clinic.scheduling.infra.models import SlotHold
from clinic.services.booking import constraint_name
from clinic.services.clinic_settings import ClinicSettingsService
from clinic.shared.api.idempotency import claim, complete
from clinic.shared.db import UnitOfWork
from clinic.shared.db.unit_of_work import SessionSource
from clinic.shared.errors import Conflict, NotFound
from clinic.shared.ports import AuditEntry, AuditWriter
from clinic.shared.tenancy import current_tenant

HOLD_FOR: Final = timedelta(minutes=5)  # backend LLD 7.3 POST /slot-holds
KIND: Final = "booking"
ALTERNATIVES: Final = 3
# A concurrent hold or appointment won the slot: the exclusion of 0040 and the guard trigger of 0017.
HOLD_CONSTRAINTS: Final = frozenset({"ex_slot_holds_no_overlap", "slot_holds_guard"})
# The same holder placed another hold at the same moment (revision 0040's unique index).
ONE_PER_HOLDER: Final = "ux_slot_holds_booking_holder"
ALREADY_HOLDING: Final = "You are already keeping another time. Confirm it, or wait a moment and pick again."


@dataclass(frozen=True, slots=True)
class Holder:
    """Who holds: the signed-in account holder in the patient app, or a staff member at the desk."""

    actor_id: UUID
    staff: bool = False

    @property
    def audience(self) -> Audience:
        return "staff" if self.staff else "patient"


@dataclass(frozen=True, slots=True)
class HoldClaim:
    """A booking made from a hold: its id and who must hold it."""

    hold_id: UUID
    holder: Holder


@dataclass(frozen=True, slots=True)
class HoldRequest:
    doctor_id: UUID
    branch_id: UUID
    start: datetime
    holder: Holder
    branch_ids: frozenset[UUID] | None = None  # the caller's reach, never widened by input

    def __post_init__(self) -> None:
        if self.start.utcoffset() is None:
            raise ValueError("start must be an aware instant")


@dataclass(frozen=True, slots=True)
class Held:
    hold_id: UUID
    slot: SlotOffer
    expires_at: datetime
    server_time: datetime  # the countdown runs on the server's clock, never the device's
    replayed: bool = False


class SlotHolds:
    def __init__(
        self,
        router: SessionSource,
        settings: ClinicSettingsService,
        availability: Availability,
        audit: AuditWriter,
    ) -> None:
        self._router = router
        self._settings = settings
        self._availability = availability
        self._audit = audit

    async def hold(self, request: HoldRequest, *, scope: str, key: str, client: Client) -> Held:
        if request.branch_ids is not None and request.branch_id not in request.branch_ids:
            raise SlotUnavailableError("That slot is not at a branch you can book for.")
        view = await self._settings.get()
        window = await self._availability.window(view.booking_window_days + 1)
        actor = str(request.holder.actor_id)
        try:
            async with UnitOfWork(self._router, current_tenant()) as uow:
                session = uow.session
                replay = await claim(session, scope=scope, key=key, actor=actor, body=_fingerprint(request))
                if replay is not None and replay.resource_id is not None:
                    return await self._replayed(uow, replay.resource_id, request.holder)
                held = await self._place(uow, request, window, client)
                await complete(
                    session,
                    scope=scope,
                    key=key,
                    status=201,
                    resource_type="slot_hold",
                    resource_id=held.hold_id,
                )
                return held
        except _SlotBusyError:
            pass
        except IntegrityError as exc:
            name = constraint_name(exc)
            if name == ONE_PER_HOLDER:
                raise Conflict(ALREADY_HOLDING, reason="hold_exists") from None
            if name not in HOLD_CONSTRAINTS:
                raise
        raise SlotTaken("That time was just taken.", alternatives=await self._alternatives(request))

    async def _place(self, uow: UnitOfWork, request: HoldRequest, window: Window, client: Client) -> Held:
        session = uow.session
        now = await _now(session)
        await _sweep(session, request.doctor_id, request.holder, now)
        scope = Scope(
            doctor_ids=(request.doctor_id,), branch_ids=(request.branch_id,), audience=request.holder.audience
        )
        found = await self._availability.open_slots(uow, scope, window)
        slot = next(
            (s for s in found.slots if s.branch_id == request.branch_id and s.start == request.start), None
        )
        if slot is None:
            grid = free_slots(replace(found.loaded.calendar, busy={}), window)
            if any(s.branch_id == request.branch_id and s.start == request.start for s in grid):
                raise _SlotBusyError
            raise SlotUnavailableError("That time is not open for booking.")
        branch = found.loaded.branches[slot.branch_id]
        if slot.unconfirmed or branch.his_mastered:
            raise HisUnavailableError("The hospital system does not answer, so this slot cannot be held now.")
        hold_id = uuid.uuid7()
        session.add(
            SlotHold(
                id=hold_id,
                branch_id=slot.branch_id,
                doctor_id=slot.doctor_id,
                start_time=slot.start,
                end_time=slot.end,
                kind=KIND,
                expires_at=now + HOLD_FOR,
                idempotency_key=f"booking:{hold_id}",
                created_by=request.holder.actor_id,
            )
        )
        await session.flush()  # the exclusion and the slot guard settle a race here
        shown = offer(slot, found.loaded.doctors[slot.doctor_id], branch)
        self._audit.write(session, _entry("slot_hold.created", hold_id, request.holder, client, shown))
        return Held(hold_id, shown, now + HOLD_FOR, now)

    async def _replayed(self, uow: UnitOfWork, hold_id: UUID, holder: Holder) -> Held:
        hold = await uow.session.get(SlotHold, hold_id)
        if hold is None or hold.created_by != holder.actor_id:
            raise NotFound()
        found = await self._availability.open_slots(
            uow,
            Scope(doctor_ids=(hold.doctor_id,), branch_ids=(hold.branch_id,), audience=holder.audience),
            await self._availability.window((await self._settings.get()).booking_window_days + 1),
        )
        branch = found.loaded.branches[hold.branch_id]
        slot = SlotOffer(
            doctor_id=hold.doctor_id,
            doctor_name=found.loaded.doctors[hold.doctor_id].name,
            branch_id=hold.branch_id,
            branch_name=branch.name,
            department_id=None,
            start=hold.start_time.astimezone(UTC),
            end=hold.end_time.astimezone(UTC),
            time_zone=branch.zone.key,
            distance_km=None,
            language_match=False,
            unconfirmed=False,
        )
        return Held(hold.id, slot, hold.expires_at, await _now(uow.session), replayed=True)

    async def release(self, hold_id: UUID, holder: Holder, client: Client) -> None:
        """The holder lets the slot go (Back, or another time chosen); releasing twice is a no-op."""
        async with UnitOfWork(self._router, current_tenant()) as uow:
            hold = await uow.session.scalar(
                select(SlotHold)
                .where(SlotHold.id == hold_id, SlotHold.kind == KIND, SlotHold.created_by == holder.actor_id)
                .with_for_update()
            )
            if hold is None:
                raise NotFound()
            if hold.status != "active":
                return
            _release(hold, holder)
            self._audit.write(uow.session, _entry("slot_hold.released", hold.id, holder, client, None))

    async def convert(
        self,
        uow: UnitOfWork,
        hold_id: UUID,
        holder: Holder,
        *,
        doctor_id: UUID,
        branch_id: UUID,
        start: datetime,
    ) -> SlotHold:
        """Inside the booking's transaction, before its appointment is inserted: the holder's active,
        unexpired hold on exactly this slot becomes `converted`, so it stops blocking the slot. The caller
        sets its `appointment_id` once the appointment exists. Anyone else's hold is 404."""
        session = uow.session
        hold = await session.scalar(
            select(SlotHold)
            .where(SlotHold.id == hold_id, SlotHold.kind == KIND, SlotHold.created_by == holder.actor_id)
            .with_for_update()
        )
        if hold is None or (hold.doctor_id, hold.branch_id) != (doctor_id, branch_id):
            raise NotFound()
        if hold.start_time != start:
            raise NotFound()
        if hold.status != "active" or hold.expires_at <= await _now(session):
            raise HoldExpired(
                "The time you chose was held for 5 minutes and that has run out. Pick a time again."
            )
        hold.status = "converted"
        hold.release_reason = "converted"
        hold.updated_by = holder.actor_id
        await session.flush()
        return hold

    async def _alternatives(self, request: HoldRequest) -> list[dict[str, str]]:
        offers = await self._availability.doctor_slots(
            request.doctor_id,
            days=(await self._settings.get()).booking_window_days + 1,
            branch_ids=request.branch_ids,
            audience=request.holder.audience,
        )
        first = [item for item in sorted(offers, key=offer_key) if item.bookable][:ALTERNATIVES]
        return [
            {
                "doctor_id": str(item.doctor_id),
                "branch_id": str(item.branch_id),
                "start": item.start.isoformat(),
                "end": item.end.isoformat(),
            }
            for item in first
        ]


class _SlotBusyError(Exception):
    """The slot is on the grid but taken; the unit of work rolls back before alternatives are read."""


async def _now(session: AsyncSession) -> datetime:
    """The database's clock: the guard compares expires_at with now() there."""
    return (await session.execute(select(func.now()))).scalar_one()


async def _sweep(session: AsyncSession, doctor_id: UUID, holder: Holder, now: datetime) -> None:
    """Lapsed holds of the doctor end, and the holder's other hold is let go, before a new one is placed."""
    await session.execute(
        update(SlotHold)
        .where(
            SlotHold.kind == KIND,
            SlotHold.status == "active",
            SlotHold.doctor_id == doctor_id,
            SlotHold.expires_at <= now,
        )
        .values(status="expired", release_reason="expired")
    )
    mine = (
        await session.scalars(
            select(SlotHold)
            .where(SlotHold.kind == KIND, SlotHold.status == "active", SlotHold.created_by == holder.actor_id)
            .with_for_update()
        )
    ).all()
    for hold in mine:
        _release(hold, holder)
    await session.flush()


def _release(hold: SlotHold, holder: Holder) -> None:
    hold.status = "released"
    hold.updated_by = holder.actor_id
    if holder.staff:
        hold.release_reason, hold.released_by = "staff_withdrew", holder.actor_id
    else:
        hold.release_reason = "patient_declined"


def _fingerprint(request: HoldRequest) -> dict[str, object]:
    return {
        "doctor_id": str(request.doctor_id),
        "branch_id": str(request.branch_id),
        "start": request.start.isoformat(),
    }


def _entry(action: str, hold_id: UUID, holder: Holder, client: Client, slot: SlotOffer | None) -> AuditEntry:
    args: dict[str, object] = {"holder": "staff" if holder.staff else "account_holder"}
    if slot is not None:
        args |= {
            "doctor_id": str(slot.doctor_id),
            "branch_id": str(slot.branch_id),
            "start": slot.start.isoformat(),
        }
    return AuditEntry(
        action=action,
        entity_type="slot_hold",
        entity_id=str(hold_id),
        args=args,
        ip=client.ip,
        user_agent=client.user_agent,
    )
