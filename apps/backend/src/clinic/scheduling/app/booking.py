"""Booking a slot found through `Availability` (backend LLD 6.9; E01-S08-AC4, E01-S04-AC5, E09-S02-AC3).

One transaction: lock the patient, then the doctor (the Phase 1 lock order, services/booking.py), re-read the
doctor's calendar at the slot's branch and check the slot is still free, check the per-person limits, take the
fee version that applies on the visit date, take the reference, insert, and let the database's slot guard
(revisions 0017 and 0018) settle a race with any other booking. The `appointment.booked` outbox row and the
audit row commit with the appointment or not at all. A lost race answers SLOT_TAKEN with the next free slots
of the same search, read after the losing transaction rolled back.

Pay-to-confirm (E19-S02, E19-S10): when the app wires in `payments` and a patient books a department that
takes payment first, the appointment is `pending_payment` with a payment hold and an intent, or
`booked_pay_at_counter` when the gateway cannot take it now; `payments` decides, in this transaction, and
sends the payment link once it has committed. Staff at the desk or the contact centre book as before: the
patient pays at the counter.

Not here yet: the HIS hold-then-confirm flow (E04-S04 books `pending_his`). Until a HIS connector exists a
HIS-mastered branch cannot be booked instantly.
"""

from collections.abc import Sequence
from dataclasses import dataclass, replace
from datetime import UTC, datetime, time, timedelta
from typing import Final, Literal, Protocol
from uuid import UUID
from zoneinfo import ZoneInfo

import structlog
from sqlalchemy import func, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from clinic.db.models import Appointment, Doctor, Patient
from clinic.identity.app.staff_auth import Client
from clinic.org.contracts import FeeQuery, FeeQuote, Fees, VisitType
from clinic.org.infra.models import Branch, DoctorDepartment
from clinic.payments.contracts import HeldPayment, PaymentHolds, held_payment
from clinic.scheduling.app.availability import (
    Availability,
    EarliestQuery,
    SlotOffer,
    offer,
    offer_key,
)
from clinic.scheduling.app.holds import HoldClaim, SlotHolds
from clinic.scheduling.domain.calendar import Window, free_slots
from clinic.scheduling.domain.errors import (
    HisUnavailableError,
    LimitReachedError,
    SlotTaken,
    SlotUnavailableError,
)
from clinic.scheduling.infra.availability_repo import SLOT_HOLDING, Audience, Scope
from clinic.services.booking import DOUBLE_BOOKING_CONSTRAINTS, constraint_name
from clinic.services.clinic_settings import ClinicSettingsService
from clinic.shared.api.idempotency import claim, complete
from clinic.shared.db import UnitOfWork
from clinic.shared.db.counters import allocate_appointment_ref
from clinic.shared.db.unit_of_work import SessionSource
from clinic.shared.errors import NotFound, ProblemError
from clinic.shared.events import APPOINTMENT_BOOKED
from clinic.shared.outbox import DomainEvent
from clinic.shared.ports import AuditEntry, AuditWriter
from clinic.shared.tenancy import current_tenant

type BookingChannel = Literal["desk", "contact_centre", "web", "whatsapp", "telegram", "voice"]

# appointments.source and booking_channel (revision 0017 checks) for each channel.
SOURCE_OF: Final[dict[BookingChannel, str]] = {
    "desk": "staff",
    "contact_centre": "contact_centre",
    "web": "web",
    "whatsapp": "whatsapp",
    "telegram": "bot",
    "voice": "voice",
}
STAFF_CHANNELS: Final = frozenset({"desk", "contact_centre"})
ALTERNATIVES: Final = 3  # E01-S08-AC4; the catalogue allows up to 5

log = structlog.get_logger(__name__)


class FamilyGate(Protocol):
    """Whether an account holder may book for a person (`FamilyLinks.bookable`): read and share-locked in the
    booking's own transaction, so a removal of the person cannot commit between the check and the insert."""

    async def bookable(
        self, session: AsyncSession, holder_id: UUID, person_id: UUID, client: Client
    ) -> object: ...


@dataclass(frozen=True, slots=True)
class BookingRequest:
    """A slot chosen from a search. `branch_ids` is the caller's reach, never widened by the caller's input;
    `search` is the search the slot came from, so SLOT_TAKEN can offer the next slots of the same search."""

    patient_id: UUID
    doctor_id: UUID
    branch_id: UUID
    start: datetime
    channel: BookingChannel
    visit_type: VisitType = "new"
    booked_by_account_holder_id: UUID | None = None
    staff_user_id: UUID | None = None
    branch_ids: frozenset[UUID] | None = None
    search: EarliestQuery | None = None
    hold: HoldClaim | None = None  # the booking hold this booking converts (POST /slot-holds)
    family: FamilyGate | None = (
        None  # with booked_by_account_holder_id: the link, checked in this transaction
    )
    ip: str | None = None
    user_agent: str | None = None

    def __post_init__(self) -> None:
        if self.start.utcoffset() is None:
            raise ValueError("start must be an aware instant")
        if (self.booked_by_account_holder_id is None) != (self.family is None):
            raise ValueError("a holder's booking checks the family link, and only a holder's does")

    @property
    def audience(self) -> Audience:
        return "staff" if self.channel in STAFF_CHANNELS else "patient"


@dataclass(frozen=True, slots=True)
class Booked:
    appointment_id: UUID
    reference: str
    status: str
    slot: SlotOffer
    fee_schedule_id: UUID | None
    fee_paise: int | None
    currency: str | None
    replayed: bool = False  # a retry with the same Idempotency-Key: the booking the first request made
    payment: HeldPayment | None = None  # pay-to-confirm: the intent the patient pays before the hold ends


@dataclass(frozen=True, slots=True)
class OnceOnly:
    """An Idempotency-Key claimed in the booking's own transaction, so a refused booking frees the key."""

    scope: str
    key: str
    actor: str


@dataclass(frozen=True, slots=True)
class StagedOutcome:
    """One visit of a multi-person booking: booked, or refused with the problem the patient is shown (for
    SLOT_TAKEN its `alternatives` are the fresh slots to offer)."""

    request: BookingRequest
    booked: Booked | None = None
    refusal: ProblemError | None = None


# A family is at most six persons on one number (E06-S10), so one Confirm books at most six visits.
MAX_STAGED: Final = 6


class Booking:
    def __init__(
        self,
        router: SessionSource,
        settings: ClinicSettingsService,
        availability: Availability,
        fees: Fees,
        audit: AuditWriter,
        payments: PaymentHolds | None = None,
        *,
        holds: SlotHolds | None = None,
    ) -> None:
        self._router = router
        self._settings = settings
        self._availability = availability
        self._fees = fees
        self._audit = audit
        self._payments = payments
        self._holds = holds

    async def book(self, request: BookingRequest, once: OnceOnly | None = None) -> Booked:
        if request.branch_ids is not None and request.branch_id not in request.branch_ids:
            raise SlotUnavailableError("That slot is not at a branch you can book for.")
        view = await self._settings.get()
        window = await self._availability.window(view.booking_window_days + 1)
        ctx = current_tenant()
        try:
            async with UnitOfWork(self._router, ctx) as uow:
                if once is not None:
                    replay = await claim(
                        uow.session,
                        scope=once.scope,
                        key=once.key,
                        actor=once.actor,
                        body=_fingerprint(request),
                    )
                    if replay is not None and replay.resource_id is not None:
                        return await _replayed(uow.session, replay.resource_id, view.tz.key)
                booked = await self._book(uow, request, window)
                if once is not None:
                    await complete(
                        uow.session,
                        scope=once.scope,
                        key=once.key,
                        status=201,
                        resource_type="appointment",
                        resource_id=booked.appointment_id,
                    )
        except _SlotBusyError:
            pass  # another booking committed before this one read the calendar
        except IntegrityError as exc:  # another booking committed while this one was inserting
            if constraint_name(exc) not in DOUBLE_BOOKING_CONSTRAINTS:
                raise
        else:
            payments, payment = self._payments, booked.payment
            if payments is not None and payment is not None and not await payments.send_link(ctx, payment):
                return replace(booked, status="hold_expired", payment=None)  # told to try again
            return booked
        raise SlotTaken("That time was just booked.", alternatives=await self._alternatives(request))

    async def book_staged(
        self, requests: Sequence[BookingRequest], once: Sequence[OnceOnly] | None = None
    ) -> list[StagedOutcome]:
        """The visits of one Confirm (E06-S04-AC1 to AC3), each in its own transaction and in the order
        staged, so a slot taken before the tap refuses that visit alone and the others are still booked.
        Limits count per person: a person's second visit sees their first. Every visit gets an outcome, so
        none is dropped silently. `once` gives each visit its own key (the pending token and its index)."""
        if not 1 <= len(requests) <= MAX_STAGED:
            raise ValueError(f"one Confirm books 1 to {MAX_STAGED} visits")
        if once is not None and len(once) != len(requests):
            raise ValueError("one key per staged visit")
        outcomes: list[StagedOutcome] = []
        for index, request in enumerate(requests):
            try:
                booked = await self.book(request, None if once is None else once[index])
            except ProblemError as refusal:  # expected refusals only: slot taken, limit, reach, family link
                log.info("staged_visit_refused", code=refusal.code, index=index)
                outcomes.append(StagedOutcome(request, refusal=refusal))
            else:
                outcomes.append(StagedOutcome(request, booked=booked))
        return outcomes

    async def _book(self, uow: UnitOfWork, request: BookingRequest, window: Window) -> Booked:
        session = uow.session
        patient = await session.scalar(
            select(Patient.id)
            .where(Patient.id == request.patient_id, Patient.deleted_at.is_(None))
            .with_for_update(key_share=True)  # serialises one person's parallel bookings for the limits
        )
        doctor = await session.scalar(
            select(Doctor.id).where(Doctor.id == request.doctor_id).with_for_update(read=True, key_share=True)
        )
        if patient is None or doctor is None:
            raise NotFound()
        if request.family is not None and request.booked_by_account_holder_id is not None:
            # E06-S08 security review: a 404 here if the link ended after the picker's check; the share lock
            # makes a removal wait until this booking commits, and then see the visit ahead.
            await request.family.bookable(
                session,
                request.booked_by_account_holder_id,
                request.patient_id,
                Client(request.ip, request.user_agent),
            )
        held = None
        if request.hold is not None:
            if self._holds is None:
                raise RuntimeError("this app books without slot holds")
            # Converted first, so the holder's own hold does not take the slot from this booking.
            held = await self._holds.convert(
                uow,
                request.hold.hold_id,
                request.hold.holder,
                doctor_id=request.doctor_id,
                branch_id=request.branch_id,
                start=request.start,
            )
        scope = Scope(
            doctor_ids=(request.doctor_id,), branch_ids=(request.branch_id,), audience=request.audience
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
            raise HisUnavailableError(
                "The hospital system does not answer, so this slot cannot be booked now."
            )
        await self._check_limits(session, request, branch.zone)
        department_id = slot.department_id or await _primary_department(session, request.doctor_id)
        fee = await self._fees.fee_for(
            session,
            FeeQuery(
                doctor_id=request.doctor_id,
                branch_id=slot.branch_id,
                department_id=department_id,
                visit_type=request.visit_type,
                visit_at=slot.start,
                zone=branch.zone,
                person_id=request.patient_id,
            ),
        )
        decision = None
        if self._payments is not None and request.channel not in STAFF_CHANNELS:
            decision = await self._payments.decide(
                uow,
                branch_id=slot.branch_id,
                department_id=department_id,
                fee_paise=fee.fee_paise if fee else None,
            )
        appointment = Appointment(
            ref=await allocate_appointment_ref(session),
            patient_id=request.patient_id,
            doctor_id=request.doctor_id,
            branch_id=slot.branch_id,
            department_id=department_id,
            start_time=slot.start.astimezone(UTC),
            end_time=slot.end.astimezone(UTC),
            status=PaymentHolds.status_for(decision),
            hold_expires_at=(
                self._payments.hold_until(decision, self._availability.now())
                if self._payments is not None and decision is not None
                else None
            ),
            source=SOURCE_OF[request.channel],
            booking_channel=request.channel,
            visit_type=request.visit_type,
            booked_by_account_holder_id=request.booked_by_account_holder_id,
            created_by_staff_id=request.staff_user_id,
            fee_schedule_id=fee.fee_schedule_id if fee else None,
            fee_paise=fee.fee_paise if fee else None,
        )
        session.add(appointment)
        await session.flush()  # the slot guard fires here
        if held is not None:
            held.appointment_id = appointment.id
        payment = None
        if self._payments is not None and decision is not None:
            payment = await self._payments.hold(uow, appointment, decision)
        uow.outbox.add(_booked_event(appointment))
        self._audit.write(session, _audit_entry(appointment, request, fee))
        shown = offer(slot, found.loaded.doctors[slot.doctor_id], branch)
        return Booked(
            appointment_id=appointment.id,
            reference=appointment.ref,
            status=appointment.status,
            slot=replace(shown, department_id=department_id),
            fee_schedule_id=appointment.fee_schedule_id,
            fee_paise=appointment.fee_paise,
            currency=fee.currency if fee else None,
            payment=payment,
        )

    async def _check_limits(self, session: AsyncSession, request: BookingRequest, zone: ZoneInfo) -> None:
        """Phase 1's two limits (E7-S4), over every status that holds a slot."""
        view = await self._settings.get()
        day_start = datetime.combine(request.start.astimezone(zone).date(), time.min, tzinfo=zone)
        mine = (Appointment.patient_id == request.patient_id, Appointment.status.in_(SLOT_HOLDING))
        upcoming, same_day = (
            await session.execute(
                select(
                    func.count().filter(Appointment.start_time > self._availability.now()),
                    func.count().filter(
                        Appointment.doctor_id == request.doctor_id,
                        Appointment.start_time >= day_start,
                        Appointment.start_time < day_start + timedelta(days=1),
                    ),
                ).where(*mine)
            )
        ).one()
        if upcoming >= view.max_upcoming_per_patient:
            raise LimitReachedError(
                "This person already has the most upcoming bookings allowed.", reason="max_upcoming"
            )
        if same_day >= view.max_per_doctor_per_day:
            raise LimitReachedError(
                "This person already has a booking with this doctor that day.", reason="same_doctor_same_day"
            )

    async def _alternatives(self, request: BookingRequest) -> list[dict[str, str]]:
        """The next free slots of the search the slot came from, or else of the same doctor at any branch in
        the caller's reach, read in a new transaction after the race was lost."""
        if request.search is not None:
            result = await self._availability.earliest(request.search)
            return _shown(_first_bookable(result.slots, ALTERNATIVES))
        offers = await self._availability.doctor_slots(
            request.doctor_id,
            days=(await self._settings.get()).booking_window_days + 1,
            branch_ids=request.branch_ids,
            audience=request.audience,
        )
        return _shown(_first_bookable(offers, ALTERNATIVES))


class _SlotBusyError(Exception):
    """The slot is on the grid but taken; the unit of work rolls back before alternatives are read."""


def _first_bookable(offers: Sequence[SlotOffer], count: int) -> list[SlotOffer]:
    return [item for item in sorted(offers, key=offer_key) if item.bookable][:count]


def _shown(offers: Sequence[SlotOffer]) -> list[dict[str, str]]:
    """Alternatives on the wire: ids and instants only (catalogue row slot_taken)."""
    return [
        {
            "doctor_id": str(item.doctor_id),
            "branch_id": str(item.branch_id),
            "start": item.start.isoformat().replace("+00:00", "Z"),
            "end": item.end.isoformat().replace("+00:00", "Z"),
        }
        for item in offers
    ]


def _fingerprint(request: BookingRequest) -> dict[str, object]:
    return {
        "patient_id": request.patient_id,
        "doctor_id": request.doctor_id,
        "branch_id": request.branch_id,
        "start": request.start.astimezone(UTC).isoformat(),
        "visit_type": request.visit_type,
    }


async def _replayed(session: AsyncSession, appointment_id: UUID, default_zone: str) -> Booked:
    """The booking an earlier request with the same key made, as that request answered it."""
    row = (
        await session.execute(
            select(Appointment, Doctor.name, Branch.name, Branch.timezone)
            .join(Doctor, Doctor.id == Appointment.doctor_id)
            .join(Branch, Branch.id == Appointment.branch_id)
            .where(Appointment.id == appointment_id)
        )
    ).one()
    appointment, doctor_name, branch_name, zone = row
    slot = SlotOffer(
        doctor_id=appointment.doctor_id,
        doctor_name=doctor_name,
        branch_id=appointment.branch_id,
        branch_name=branch_name,
        department_id=appointment.department_id,
        start=appointment.start_time.astimezone(UTC),
        end=appointment.end_time.astimezone(UTC),
        time_zone=zone or default_zone,
        distance_km=None,
        language_match=False,
        unconfirmed=False,
    )
    return Booked(
        appointment_id=appointment.id,
        reference=appointment.ref,
        status=appointment.status,
        slot=slot,
        fee_schedule_id=appointment.fee_schedule_id,
        fee_paise=appointment.fee_paise,
        currency=None,
        replayed=True,
        payment=await held_payment(session, appointment.id),
    )


async def _primary_department(session: AsyncSession, doctor_id: UUID) -> UUID | None:
    return await session.scalar(
        select(DoctorDepartment.department_id)
        .where(DoctorDepartment.doctor_id == doctor_id)
        .order_by(DoctorDepartment.is_primary.desc(), DoctorDepartment.department_id)
        .limit(1)
    )


def _booked_event(appointment: Appointment) -> DomainEvent:
    return DomainEvent.of(
        APPOINTMENT_BOOKED,
        appointment.id,
        {
            "appointment_id": appointment.id,
            "patient_id": appointment.patient_id,
            "doctor_id": appointment.doctor_id,
            "start": appointment.start_time,
            "source": appointment.source,
        },
    )


def _audit_entry(appointment: Appointment, request: BookingRequest, fee: FeeQuote | None) -> AuditEntry:
    state: dict[str, object] = {
        "doctor_id": str(appointment.doctor_id),
        "branch_id": str(appointment.branch_id),
        "start": appointment.start_time.isoformat(),
        "status": appointment.status,
        "fee_schedule_id": str(fee.fee_schedule_id) if fee else None,
        "fee_paise": fee.fee_paise if fee else None,
    }
    return AuditEntry(
        action="appointment.book",
        entity_type="appointment",
        entity_id=str(appointment.id),
        patient_id=appointment.patient_id,
        branch_id=appointment.branch_id,
        after=state,
        args={
            "doctor_id": str(appointment.doctor_id),
            "slot_start": appointment.start_time.isoformat(),
            "channel": request.channel,
            "visit_type": request.visit_type,
            "fee_schedule_id": state["fee_schedule_id"],
            "fee_paise": state["fee_paise"],
        },
        ip=request.ip,
        user_agent=request.user_agent,
    )
