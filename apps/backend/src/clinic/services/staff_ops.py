"""Receptionist operations behind the staff API (E6-S2, E6-S4, E6-S5, E5-S3-AC3, E5-S4-AC2, E4-S4).

All appointment rows for a screen are loaded with a fixed number of queries (no N+1). Every write is
audited with actor_type "staff" and the staff user id (GAP-18).
"""

import uuid
from collections.abc import Callable, Sequence
from dataclasses import dataclass, field
from datetime import date, datetime, time, timedelta
from typing import Any, Literal
from uuid import UUID

from sqlalchemy import ColumnElement, or_, select
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from clinic.channels.app.escalation import cancel_escalation
from clinic.channels.infra.models import Conversation
from clinic.db.models import (
    Appointment,
    Doctor,
    EmergencyAlert,
    HandoffTicket,
    Patient,
    Reminder,
)
from clinic.domain.appointments import AppointmentStatus, can_transition
from clinic.domain.patients import InvalidNameError, InvalidPhoneError, normalise_name, normalise_phone
from clinic.domain.results import ResultCode
from clinic.domain.slots import format_time_12h
from clinic.identity.contracts import Access, Permission, Place, StaffPrincipal, within
from clinic.org.infra.models import Branch
from clinic.patients.app.chain_record import (
    branch_groups,
    group_of_slot,
    reached_groups,
    record_group_for,
    records_shared,
)
from clinic.patients.app.phone_index import PhoneIndex, PhoneNotStored
from clinic.payments.app.ending import end_open_intents
from clinic.services.audit import AuditService, fingerprint
from clinic.services.availability import AvailabilityService, utc_now
from clinic.services.booking import BookingService
from clinic.services.clinic_settings import ClinicSettingsService, ClinicSettingsView
from clinic.services.notifications import queue_notice
from clinic.services.staff_places import appointments_within, doctors_within, rosters_within
from clinic.shared.crypto import TenantKeys
from clinic.shared.db import tenant_session

DEFAULT_PHONE_REGION = "IN"


class OperationRefusedError(Exception):
    """A staff operation was refused; the API maps `code` to an HTTP status and the error envelope.

    `pointers` are the request fields a VALIDATION_ERROR is about, as JSON Pointers; "" is the whole request.
    """

    def __init__(
        self,
        code: ResultCode | str,
        message: str,
        details: dict[str, Any] | None = None,
        *,
        pointers: Sequence[str] = ("",),
    ) -> None:
        super().__init__(message)
        self.code = str(code)
        self.message = message
        self.details = details or {}
        self.pointers = tuple(pointers)


@dataclass(frozen=True)
class PatientRefOut:
    id: UUID
    full_name: str
    phone: str | None
    telegram: bool  # reminders and clinic notices go only to patients linked to Telegram


@dataclass(frozen=True)
class AttentionOut:
    reason: str
    at: datetime


@dataclass(frozen=True)
class AppointmentOut:
    id: UUID
    reference: str
    doctor_id: UUID
    doctor_name: str
    start: datetime
    end: datetime
    date: str
    time_label: str
    status: str
    source: str
    patient: PatientRefOut
    reminders: dict[str, str | None]
    patient_confirmed: bool
    staff_attention: AttentionOut | None
    can_mark_attendance: bool


@dataclass(frozen=True)
class DoctorDayOut:
    doctor_id: UUID
    name: str
    specialty: str
    appointments: list[AppointmentOut] = field(default_factory=list)


@dataclass(frozen=True)
class TicketOut:
    """`branch_id` None is a chat whose branch is not chosen yet (E01-S06-AC2); `patient` None a chat whose
    person is not known yet."""

    id: UUID
    reason: str
    created_at: datetime
    patient: PatientRefOut | None
    branch_id: UUID | None
    branch_name: str | None


@dataclass(frozen=True)
class AlertOut:
    id: UUID
    created_at: datetime
    patient: PatientRefOut | None
    telegram_user_id: int | None
    branch_id: UUID | None
    branch_name: str | None
    escalated_at: datetime | None  # E01-S06-AC3: nobody acknowledged it in time


@dataclass(frozen=True)
class BranchChoiceOut:
    id: UUID
    name: str


@dataclass(frozen=True)
class AttentionPanelOut:
    tickets: list[TicketOut]
    alerts: list[AlertOut]
    flagged: list[AppointmentOut]


@dataclass(frozen=True)
class NewPatient:
    full_name: str
    phone: str
    verbal_consent: bool


def _checked_walk_in(new: NewPatient) -> tuple[str, str]:
    """The name and phone to store, or a 422 that names the field; nothing is read or written before it."""
    if not new.verbal_consent:
        raise OperationRefusedError(
            ResultCode.VALIDATION_ERROR,
            "Record the patient's verbal consent first.",
            pointers=["/patient/verbal_consent"],
        )
    try:
        return normalise_name(new.full_name), normalise_phone(new.phone, DEFAULT_PHONE_REGION)
    except (InvalidNameError, InvalidPhoneError) as exc:
        field = "full_name" if isinstance(exc, InvalidNameError) else "phone"
        raise OperationRefusedError(
            ResultCode.VALIDATION_ERROR, str(exc), pointers=[f"/patient/{field}"]
        ) from exc


def _patient_ref(patient: Patient, keys: TenantKeys | None) -> PatientRefOut:
    return PatientRefOut(
        id=patient.id,
        full_name=patient.full_name or "Deleted patient",
        phone=PhoneIndex.shown(keys, patient),
        telegram=patient.telegram_user_id is not None,
    )


def _tickets_for(access: Access) -> ColumnElement[bool]:
    """The chat does not know its branch yet. A message or an emergency that nobody sees is worse than one
    that two branches see, so one without a branch is shown to everybody who may settle it."""
    reach = access.reach(Permission.TICKETS_RESOLVE)
    here = within(reach, branch=HandoffTicket.branch_id, department=None)
    return or_(here, HandoffTicket.branch_id.is_(None)) if reach.grants else here


def _alerts_for(access: Access) -> ColumnElement[bool]:
    reach = access.reach(Permission.ALERTS_ACKNOWLEDGE)
    here = within(reach, branch=EmergencyAlert.branch_id, department=None)
    return or_(here, EmergencyAlert.branch_id.is_(None)) if reach.grants else here


def _chat_reached(
    principal: StaffPrincipal, ticket: HandoffTicket, conversation: Conversation | None
) -> bool:
    """A chat already at another branch than its ticket moves only for staff who may settle tickets there."""
    if conversation is None or conversation.branch_id is None or conversation.branch_id == ticket.branch_id:
        return True
    return principal.access.reaches(Permission.TICKETS_RESOLVE, Place(conversation.branch_id))


async def _ticket_group(
    session: AsyncSession, ticket: HandoffTicket, conversation: Conversation | None
) -> str | None:
    """The record group a ticket must stay in (E01-S07-AC5), or None when it may go to any branch: the
    hospital shares records, or neither the ticket nor its chat has a person or a branch yet (the central
    queue's, E01-S06-AC2). With no person known, the group of the branch the ticket or its chat is at now.
    A group that cannot be read is "", which no branch has."""
    if await records_shared(session):
        return None
    person = ticket.patient_id or (conversation.patient_id if conversation is not None else None)
    source = ticket.branch_id or (conversation.branch_id if conversation is not None else None)
    if person is not None:
        group = await session.scalar(select(Patient.record_group).where(Patient.id == person))
    elif source is not None:
        group = await record_group_for(session, source)
    else:
        return None
    return group or ""


async def _same_record_group(
    session: AsyncSession, ticket: HandoffTicket, conversation: Conversation | None, branch_id: UUID
) -> bool:
    group = await _ticket_group(session, ticket, conversation)
    return group is None or group == await record_group_for(session, branch_id)


async def appointment_rows(
    session: AsyncSession,
    appointments: Sequence[Appointment],
    view: ClinicSettingsView,
    now: datetime,
    *,
    keys: TenantKeys | None,
) -> list[AppointmentOut]:
    """Three queries for any number of appointments: patients, doctors and reminders. `keys` opens a number
    kept sealed only (PhoneIndex.shown)."""
    if not appointments:
        return []
    ids = [a.id for a in appointments]
    patients = {
        p.id: p
        for p in (
            await session.scalars(select(Patient).where(Patient.id.in_({a.patient_id for a in appointments})))
        ).all()
    }
    doctors = {
        d.id: d
        for d in (
            await session.scalars(select(Doctor).where(Doctor.id.in_({a.doctor_id for a in appointments})))
        ).all()
    }
    reminders: dict[UUID, dict[str, str | None]] = {i: {"24h": None, "2h": None} for i in ids}
    for reminder in (await session.scalars(select(Reminder).where(Reminder.appointment_id.in_(ids)))).all():
        reminders[reminder.appointment_id][reminder.type] = reminder.status
    rows = []
    for a in appointments:
        local = a.start_time.astimezone(view.tz)
        attention = (
            AttentionOut(a.staff_attention_reason, a.staff_attention_at)
            if a.staff_attention_reason and a.staff_attention_at
            else None
        )
        rows.append(
            AppointmentOut(
                id=a.id,
                reference=a.ref,
                doctor_id=a.doctor_id,
                doctor_name=doctors[a.doctor_id].name,
                start=a.start_time,
                end=a.end_time,
                date=local.date().isoformat(),
                time_label=format_time_12h(local),
                status=a.status,
                source=a.source,
                patient=_patient_ref(patients[a.patient_id], keys),
                reminders=reminders[a.id],
                patient_confirmed=a.patient_confirmed_at is not None,
                staff_attention=attention,
                can_mark_attendance=a.start_time <= now and a.status in {"booked", "completed", "no_show"},
            )
        )
    return rows


class StaffOpsService:
    def __init__(
        self,
        session_factory: async_sessionmaker[AsyncSession],
        settings: ClinicSettingsService,
        booking: BookingService,
        availability: AvailabilityService,
        *,
        clock: Callable[[], datetime] = utc_now,
        phones: PhoneIndex | None = None,
    ) -> None:
        self._session_factory = session_factory
        self._settings = settings
        self._booking = booking
        self._availability = availability
        self._clock = clock
        self._phones = phones or PhoneIndex(None)

    # ---- reads -----------------------------------------------------------------------------------

    async def schedule(self, principal: StaffPrincipal, day: date) -> list[DoctorDayOut]:
        """E6-S2-AC1: every active doctor's appointments for one clinic day, all statuses, by start time; of
        the caller's branches only (P3-S05-AC2)."""
        reach = principal.access.authorize(Permission.APPOINTMENTS_READ)
        view = await self._settings.get()
        start = datetime.combine(day, time.min, tzinfo=view.tz)
        keys = await self._phones.keys()
        async with tenant_session(self._session_factory) as session:
            doctors = (
                await session.scalars(
                    select(Doctor).where(Doctor.active.is_(True), doctors_within(reach)).order_by(Doctor.name)
                )
            ).all()
            appointments = (
                await session.scalars(
                    select(Appointment)
                    .where(
                        Appointment.start_time >= start,
                        Appointment.start_time < start + timedelta(days=1),
                        appointments_within(reach),
                    )
                    .order_by(Appointment.start_time)
                )
            ).all()
            rows = await appointment_rows(session, appointments, view, self._clock(), keys=keys)
        return [
            DoctorDayOut(d.id, d.name, d.specialty, [r for r in rows if r.doctor_id == d.id]) for d in doctors
        ]

    async def clinic_today(self) -> tuple[date, str]:
        """Today in the clinic's time zone, so the dashboard never relies on the PC's clock or zone."""
        view = await self._settings.get()
        return self._clock().astimezone(view.tz).date(), view.tz.key

    async def attention(self, principal: StaffPrincipal) -> AttentionPanelOut:
        """E6-S2-AC3: open tickets, unacknowledged emergency alerts and flagged booked appointments: those the
        caller may settle, of their branches."""
        access = principal.access
        view = await self._settings.get()
        keys = await self._phones.keys()
        async with tenant_session(self._session_factory) as session:
            tickets = (
                await session.execute(
                    select(HandoffTicket, Patient, Branch.name)
                    .outerjoin(Patient, Patient.id == HandoffTicket.patient_id)
                    .outerjoin(Branch, Branch.id == HandoffTicket.branch_id)
                    .where(HandoffTicket.status == "open", _tickets_for(access))
                    .order_by(HandoffTicket.created_at)
                )
            ).all()
            alerts = (
                await session.execute(
                    select(EmergencyAlert, Patient, Branch.name)
                    .outerjoin(Patient, Patient.id == EmergencyAlert.patient_id)
                    .outerjoin(Branch, Branch.id == EmergencyAlert.branch_id)
                    .where(EmergencyAlert.acknowledged_at.is_(None), _alerts_for(access))
                    .order_by(EmergencyAlert.created_at)
                )
            ).all()
            flagged = (
                await session.scalars(
                    select(Appointment)
                    .where(
                        Appointment.staff_attention_reason.is_not(None),
                        appointments_within(access.reach(Permission.APPOINTMENTS_READ)),
                    )
                    .order_by(Appointment.start_time)
                )
            ).all()
            flagged_rows = await appointment_rows(session, flagged, view, self._clock(), keys=keys)
        return AttentionPanelOut(
            tickets=[
                TicketOut(
                    t.id, t.reason, t.created_at, _patient_ref(p, keys) if p else None, t.branch_id, name
                )
                for t, p, name in tickets
            ],
            alerts=[
                AlertOut(
                    a.id,
                    a.created_at,
                    _patient_ref(p, keys) if p else None,
                    None if p else a.telegram_user_id,
                    a.branch_id,
                    name,
                    a.escalated_at,
                )
                for a, p, name in alerts
            ],
            flagged=flagged_rows,
        )

    async def attention_signature(self, principal: StaffPrincipal) -> str:
        """Changes whenever a ticket or alert the caller may settle appears, moves, escalates or is settled;
        the attention stream sends an event when it does (E01-S06-T03). One read each, no personal data."""
        access = principal.access
        async with tenant_session(self._session_factory) as session:
            tickets = (
                await session.execute(
                    select(HandoffTicket.id, HandoffTicket.branch_id)
                    .where(HandoffTicket.status == "open", _tickets_for(access))
                    .order_by(HandoffTicket.id)
                )
            ).all()
            alerts = (
                await session.execute(
                    select(EmergencyAlert.id, EmergencyAlert.escalated_at)
                    .where(EmergencyAlert.acknowledged_at.is_(None), _alerts_for(access))
                    .order_by(EmergencyAlert.id)
                )
            ).all()
        return fingerprint(
            {
                "tickets": [f"{row.id}:{row.branch_id}" for row in tickets],
                "alerts": [f"{row.id}:{row.escalated_at is not None}" for row in alerts],
            }
        )

    async def find_patients(self, principal: StaffPrincipal, phone: str) -> list[PatientRefOut]:
        """E6-S4-AC1: exact lookup on the normalised phone only, never a listing. A patient belongs to the
        hospital and not to a branch, so any branch that may search finds the same person."""
        reach = principal.access.authorize(Permission.PATIENTS_SEARCH)
        try:
            normalised = normalise_phone(phone, DEFAULT_PHONE_REGION)
        except InvalidPhoneError as exc:
            raise OperationRefusedError(
                ResultCode.VALIDATION_ERROR, "That is not a valid phone number.", pointers=["/phone"]
            ) from exc
        keys = await self._phones.keys()
        async with tenant_session(self._session_factory) as session:
            # Only the record groups the caller's branches belong to (E01-S07-AC5).
            groups = await reached_groups(session, reach)
            patients = (
                await session.scalars(
                    select(Patient).where(
                        PhoneIndex.matches(keys, normalised, groups), Patient.deleted_at.is_(None)
                    )
                )
            ).all()
        return [_patient_ref(p, keys) for p in patients]

    async def _appointment(self, appointment_id: UUID) -> AppointmentOut:
        """The row a write of this service just changed; the write checked the caller."""
        view = await self._settings.get()
        keys = await self._phones.keys()
        async with tenant_session(self._session_factory) as session:
            row = await session.get(Appointment, appointment_id)
            if row is None:
                raise OperationRefusedError(ResultCode.NOT_FOUND, "Appointment not found.")
            [out] = await appointment_rows(session, [row], view, self._clock(), keys=keys)
        return out

    # ---- writes -----------------------------------------------------------------------------------

    async def book(
        self,
        principal: StaffPrincipal,
        *,
        doctor_id: UUID,
        start: datetime,
        patient_id: UUID | None,
        new_patient: NewPatient | None,
    ) -> AppointmentOut:
        """E6-S4-AC1/AC2: walk-in or phone booking through the same booking rules as the bot."""
        reach = principal.access.authorize(Permission.APPOINTMENTS_BOOK)
        walk_in: tuple[str, str] | None = None
        if new_patient is not None:
            principal.access.authorize(Permission.PATIENTS_WRITE)
            walk_in = _checked_walk_in(new_patient)
        if not await self._doctor_exists(doctor_id, doctors_within(reach)):  # before a walk-in is registered
            raise OperationRefusedError(ResultCode.NOT_FOUND, "Doctor or patient not found.")
        rosters = rosters_within(reach)
        if walk_in is not None:
            name, phone = walk_in

            async def register(session: AsyncSession) -> UUID:
                return await self._create_walk_in(
                    session, principal, name, phone, doctor_id=doctor_id, start=start, rosters=rosters
                )

            outcome = await self._booking.book_new_patient(
                register=register,
                doctor_id=doctor_id,
                slot_start=start,
                source="staff",
                actor_type="staff",
                staff_user_id=principal.user_id,
                rosters=rosters,
            )
        elif patient_id is not None:
            outcome = await self._booking.book(
                patient_id=patient_id,
                doctor_id=doctor_id,
                slot_start=start,
                source="staff",
                actor_type="staff",
                staff_user_id=principal.user_id,
                rosters=rosters,
            )
        else:
            raise OperationRefusedError(ResultCode.VALIDATION_ERROR, "Choose a patient or enter a new one.")
        if outcome.code is not ResultCode.OK or outcome.appointment_id is None:
            messages = {
                ResultCode.SLOT_TAKEN: "That slot was just taken. Please pick another time.",
                ResultCode.SLOT_UNAVAILABLE: "That time is not a free slot for this doctor.",
                ResultCode.LIMIT_REACHED: "The patient has reached the booking limit.",
                ResultCode.NOT_FOUND: "Doctor or patient not found.",
            }
            details: dict[str, Any] = {}
            if outcome.alternatives:
                details["alternatives"] = [s.start.isoformat() for s in outcome.alternatives]
            if outcome.reason is not None:  # staff need to know which rule refused the booking
                details["reason"] = outcome.reason
            raise OperationRefusedError(
                outcome.code, messages.get(outcome.code, "The booking was refused."), details
            )
        return await self._appointment(outcome.appointment_id)

    async def _create_walk_in(
        self,
        session: AsyncSession,
        principal: StaffPrincipal,
        full_name: str,
        phone: str,
        *,
        doctor_id: UUID,
        start: datetime,
        rosters: ColumnElement[bool],
    ) -> UUID:
        """In the booking's transaction, so a refused booking keeps no patient (E01-S07 security review)."""
        try:  # the record group of the reached branch the slot is at (E01-S07-AC1)
            group = await group_of_slot(session, doctor_id, start, rosters)
        except LookupError:
            raise OperationRefusedError(
                ResultCode.SLOT_UNAVAILABLE, "That time is not a free slot for this doctor."
            ) from None
        keys = await self._phones.keys()
        try:  # before any record is read, so the answer is the same whoever holds the number
            await PhoneIndex.refuse_unsealed(session, keys)
        except PhoneNotStored as refused:
            raise OperationRefusedError(ResultCode.ERROR, str(refused)) from None
        # Only this record group's records count (E01-S07-AC5): another legal entity's patient with the
        # number is neither found nor revealed by a refusal.
        if await session.scalar(select(Patient.id).where(PhoneIndex.matches(keys, phone, (group,)))):
            raise OperationRefusedError(
                "CONFLICT", "A patient with this phone already exists. Look them up by phone instead."
            )
        # The plaintext column is unique across the tenant until the contract revision: when another
        # group's record holds the number, this one keeps the sealed copy only.
        free = await PhoneIndex.plaintext_free(session, phone)
        patient = Patient(
            id=uuid.uuid7(),
            phone=phone if free else None,
            full_name=full_name,
            consent_at=self._clock(),
            consent_source="staff_verbal",
            registered_via="staff",
            record_group=group,
        )
        try:  # dual write (data LLD 4.4): found by the desk's family search
            PhoneIndex.kept(keys, patient, phone)
        except PhoneNotStored as refused:
            raise OperationRefusedError(ResultCode.ERROR, str(refused)) from None
        session.add(patient)
        await session.flush()
        self._audit(session, principal, "patient.create", {"source": "walk_in"}, "OK", patient.id)
        return patient.id

    async def cancel(self, principal: StaffPrincipal, appointment_id: UUID, reason: str) -> AppointmentOut:
        """E6-S4-AC3: staff are not bound by the bot cut-off (GAP-21); linked patients get notices."""
        now = self._clock()
        async with tenant_session(self._session_factory) as session:
            appointment = await self._locked(
                session, principal, Permission.APPOINTMENTS_CANCEL, appointment_id
            )
            if appointment.status == "cancelled":
                raise OperationRefusedError(
                    ResultCode.ALREADY_CANCELLED, "This appointment is already cancelled."
                )
            if not can_transition(
                AppointmentStatus(appointment.status), AppointmentStatus.CANCELLED, actor="staff"
            ):
                raise OperationRefusedError("CONFLICT", "Only booked appointments can be cancelled.")
            appointment.status = "cancelled"
            appointment.cancelled_at = now
            appointment.cancelled_by_kind = "staff"
            appointment.cancel_reason = reason
            await end_open_intents(session, appointment.id, actor="staff")  # E19: no payment for it
            patient = await session.get_one(Patient, appointment.patient_id)
            if patient.telegram_user_id is not None and patient.deleted_at is None:
                queue_notice(
                    session,
                    appointment_id=appointment.id,
                    patient_id=patient.id,
                    kind="clinic_cancelled",
                    reason=reason,
                    now=now,
                )
            self._audit(
                session,
                principal,
                "appointment.staff_cancel",
                {"appointment_id": str(appointment.id)},
                "OK",
                patient.id,
            )
        return await self._appointment(appointment_id)

    async def mark_attendance(
        self, principal: StaffPrincipal, appointment_id: UUID, status: Literal["completed", "no_show"]
    ) -> AppointmentOut:
        """E6-S5: only after the start; switching completed and no_show takes a permission of its own
        (GAP-22)."""
        now = self._clock()
        async with tenant_session(self._session_factory) as session:
            appointment = await self._locked(
                session, principal, Permission.APPOINTMENTS_ATTENDANCE, appointment_id
            )
            if appointment.start_time > now:
                raise OperationRefusedError("CONFLICT", "Attendance can be marked only after the start time.")
            may_correct = principal.access.reaches(
                Permission.APPOINTMENTS_ATTENDANCE_CORRECT, Place(appointment.branch_id)
            )
            actor: Literal["staff", "admin"] = "admin" if may_correct else "staff"
            if not can_transition(
                AppointmentStatus(appointment.status), AppointmentStatus(status), actor=actor
            ):
                if appointment.status in {"completed", "no_show"}:
                    raise OperationRefusedError(
                        ResultCode.FORBIDDEN, "Only an admin can change an attendance mark."
                    )
                raise OperationRefusedError("CONFLICT", "This appointment cannot be marked.")
            appointment.status = status
            appointment.attendance_marked_by = principal.user_id
            appointment.attendance_marked_at = now
            args = {"appointment_id": str(appointment.id), "status": status}
            self._audit(session, principal, "appointment.attendance", args, "OK", appointment.patient_id)
        return await self._appointment(appointment_id)

    async def clear_attention(self, principal: StaffPrincipal, appointment_id: UUID) -> AppointmentOut:
        async with tenant_session(self._session_factory) as session:
            appointment = await self._locked(
                session, principal, Permission.APPOINTMENTS_ATTENTION_CLEAR, appointment_id
            )
            appointment.staff_attention_reason = None
            appointment.staff_attention_at = None
            self._audit(
                session,
                principal,
                "appointment.clear_attention",
                {"appointment_id": str(appointment.id)},
                "OK",
                appointment.patient_id,
            )
        return await self._appointment(appointment_id)

    async def resolve_ticket(self, principal: StaffPrincipal, ticket_id: UUID) -> dict[str, Any]:
        """E5-S4-AC2: status, resolver and time are saved."""
        principal.access.authorize(Permission.TICKETS_RESOLVE)
        now = self._clock()
        async with tenant_session(self._session_factory) as session:
            ticket = await session.scalar(
                select(HandoffTicket)
                .where(HandoffTicket.id == ticket_id, _tickets_for(principal.access))
                .with_for_update()
            )
            if ticket is None:
                raise OperationRefusedError(ResultCode.NOT_FOUND, "Ticket not found.")
            if ticket.status == "open":
                ticket.status, ticket.resolved_by, ticket.resolved_at = "resolved", principal.user_id, now
                self._audit(
                    session,
                    principal,
                    "ticket.resolve",
                    {"ticket_id": str(ticket.id)},
                    "OK",
                    ticket.patient_id,
                )
            return {
                "id": ticket.id,
                "status": ticket.status,
                "resolved_by": ticket.resolved_by,
                "resolved_at": ticket.resolved_at,
            }

    async def move_ticket(
        self, principal: StaffPrincipal, ticket_id: UUID, branch_id: UUID, reason: str
    ) -> dict[str, Any]:
        """E01-S06-AC4: an open ticket goes to another branch's queue with a reason, and its chat with it. The
        reason is free text, so the audit row keeps its hash only."""
        principal.access.authorize(Permission.TICKETS_RESOLVE)
        reached = (HandoffTicket.id == ticket_id, _tickets_for(principal.access))
        async with tenant_session(self._session_factory) as session:
            found = (await session.execute(select(HandoffTicket.conversation_id).where(*reached))).first()
            if found is None:
                raise OperationRefusedError(ResultCode.NOT_FOUND, "Ticket not found.")
            conversation = None
            if found.conversation_id is not None:  # the inbox's claim locks the chat, then its tickets
                conversation = await session.scalar(
                    select(Conversation).where(Conversation.id == found.conversation_id).with_for_update()
                )
            ticket = await session.scalar(select(HandoffTicket).where(*reached).with_for_update())
            if ticket is None or not _chat_reached(principal, ticket, conversation):
                raise OperationRefusedError(ResultCode.NOT_FOUND, "Ticket not found.")
            target = await session.scalar(
                select(Branch.id).where(Branch.id == branch_id, Branch.status == "active")
            )
            if target is None or not await _same_record_group(session, ticket, conversation, branch_id):
                raise OperationRefusedError(ResultCode.NOT_FOUND, "Branch not found.")
            if ticket.status != "open":
                raise OperationRefusedError("CONFLICT", "Only an open ticket can be moved.")
            if ticket.branch_id != branch_id:
                before = ticket.branch_id
                ticket.branch_id, ticket.work_queue_id = branch_id, None
                if conversation is not None:  # a branch's queue does not follow the chat to another branch
                    conversation.branch_id, conversation.work_queue_id = branch_id, None
                self._audit(
                    session,
                    principal,
                    "handoff.moved",
                    {
                        "ticket_id": str(ticket.id),
                        "from_branch_id": str(before) if before else "not_chosen",
                        "to_branch_id": str(branch_id),
                        "reason_sha256": fingerprint({"reason": reason}),
                    },
                    "OK",
                    ticket.patient_id,
                )
            return {"id": ticket.id, "status": ticket.status, "branch_id": ticket.branch_id}

    async def move_targets(self, principal: StaffPrincipal, ticket_id: UUID) -> list[BranchChoiceOut]:
        """The active branches an open ticket may move to: its record group's, other than where it is now. The
        desk's branch list shows only its own branches, so the move dialog asks here (E01-S06-T04)."""
        principal.access.authorize(Permission.TICKETS_RESOLVE)
        async with tenant_session(self._session_factory) as session:
            ticket = await session.scalar(
                select(HandoffTicket).where(
                    HandoffTicket.id == ticket_id,
                    HandoffTicket.status == "open",
                    _tickets_for(principal.access),
                )
            )
            if ticket is None:
                raise OperationRefusedError(ResultCode.NOT_FOUND, "Ticket not found.")
            conversation = (
                await session.get(Conversation, ticket.conversation_id) if ticket.conversation_id else None
            )
            if not _chat_reached(principal, ticket, conversation):
                raise OperationRefusedError(ResultCode.NOT_FOUND, "Ticket not found.")
            group = await _ticket_group(session, ticket, conversation)
            rows = (
                await session.execute(
                    select(Branch.id, Branch.name)
                    .where(Branch.status == "active", Branch.id.is_distinct_from(ticket.branch_id))
                    .order_by(Branch.name, Branch.id)
                )
            ).all()
            groups = await branch_groups(session) if group is not None else {}
        return [
            BranchChoiceOut(row.id, row.name) for row in rows if group is None or groups.get(row.id) == group
        ]

    async def acknowledge_alert(self, principal: StaffPrincipal, alert_id: UUID) -> dict[str, Any]:
        principal.access.authorize(Permission.ALERTS_ACKNOWLEDGE)
        now = self._clock()
        async with tenant_session(self._session_factory) as session:
            alert = await session.scalar(
                select(EmergencyAlert)
                .where(EmergencyAlert.id == alert_id, _alerts_for(principal.access))
                .with_for_update()
            )
            if alert is None:
                raise OperationRefusedError(ResultCode.NOT_FOUND, "Alert not found.")
            if alert.acknowledged_at is None:
                alert.acknowledged_by, alert.acknowledged_at = principal.user_id, now
                await cancel_escalation(session, alert.id)  # E01-S06-AC3
                self._audit(
                    session,
                    principal,
                    "alert.acknowledge",
                    {"alert_id": str(alert.id)},
                    "OK",
                    alert.patient_id,
                )
            return {
                "id": alert.id,
                "acknowledged_by": alert.acknowledged_by,
                "acknowledged_at": alert.acknowledged_at,
            }

    async def free_slots(self, principal: StaffPrincipal, doctor_id: UUID, day: date) -> list[dict[str, str]]:
        reach = principal.access.authorize(Permission.APPOINTMENTS_BOOK)
        view = await self._settings.get()
        found = await self._doctor_exists(doctor_id, doctors_within(reach))
        result = await self._availability.day(doctor_id, day, rosters=rosters_within(reach))
        if not found or result.code is ResultCode.NOT_FOUND:
            raise OperationRefusedError(ResultCode.NOT_FOUND, "Doctor not found.")
        return [
            {"start": slot.start.isoformat(), "time_label": format_time_12h(slot.start.astimezone(view.tz))}
            for slot in result.slots
        ]

    async def _doctor_exists(self, doctor_id: UUID, reached: ColumnElement[bool]) -> bool:
        async with tenant_session(self._session_factory) as session:
            return await session.scalar(select(Doctor.id).where(Doctor.id == doctor_id, reached)) is not None

    @staticmethod
    async def _locked(
        session: AsyncSession, principal: StaffPrincipal, permission: Permission, appointment_id: UUID
    ) -> Appointment:
        """The appointment, locked, when the permission reaches its branch; another branch's is not found."""
        reach = principal.access.authorize(permission)
        appointment = await session.scalar(
            select(Appointment)
            .where(Appointment.id == appointment_id, appointments_within(reach))
            .with_for_update()
        )
        if appointment is None:
            raise OperationRefusedError(ResultCode.NOT_FOUND, "Appointment not found.")
        return appointment

    @staticmethod
    def _audit(
        session: AsyncSession,
        principal: StaffPrincipal,
        action: str,
        args: dict[str, str],
        result: str,
        patient_id: UUID | None,
    ) -> None:
        AuditService.record(
            session,
            actor_type="staff",
            actor_id=str(principal.user_id),
            action=action,
            args=args,
            result=result,
            patient_id=patient_id,
            latency_ms=None,
        )
