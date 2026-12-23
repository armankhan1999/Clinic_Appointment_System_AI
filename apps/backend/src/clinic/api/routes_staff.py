"""Receptionist endpoints (docs/api/staff-api.md: Daily work). Each route names the permission it needs; the
service limits the rows to the branches that permission reaches (P3-S05-T04)."""

import datetime as dt
from dataclasses import dataclass
from typing import Annotated, Any, Literal
from uuid import UUID

from fastapi import APIRouter, Query
from pydantic import Discriminator, Field, Tag
from sqlalchemy import select

from clinic.api.deps import Api
from clinic.api.deps import Staff as SignedIn
from clinic.db.models import Doctor
from clinic.identity.api.deps import requires
from clinic.identity.contracts import Permission, StaffPrincipal
from clinic.services.staff_ops import (
    AppointmentOut,
    AttentionPanelOut,
    DoctorDayOut,
    NewPatient,
    PatientRefOut,
)
from clinic.services.staff_places import doctors_within
from clinic.shared.api.endpoint import endpoint
from clinic.shared.api.routing import Phase1Route
from clinic.shared.api.schemas import Identifier, Instant, IsoDate, PlainText, QueryParams, RequestBody
from clinic.shared.api.validation import union_tag
from clinic.shared.db import tenant_session

router = APIRouter(tags=["daily"], route_class=Phase1Route)

AppointmentReader = Annotated[StaffPrincipal, requires(Permission.APPOINTMENTS_READ)]
PanelReader = Annotated[
    StaffPrincipal,
    requires(Permission.APPOINTMENTS_READ, Permission.TICKETS_RESOLVE, Permission.ALERTS_ACKNOWLEDGE),
]
DoctorReader = Annotated[StaffPrincipal, requires(Permission.DOCTORS_READ)]
Booker = Annotated[StaffPrincipal, requires(Permission.APPOINTMENTS_BOOK)]
PatientFinder = Annotated[StaffPrincipal, requires(Permission.PATIENTS_SEARCH)]
Canceller = Annotated[StaffPrincipal, requires(Permission.APPOINTMENTS_CANCEL)]
AttendanceMarker = Annotated[StaffPrincipal, requires(Permission.APPOINTMENTS_ATTENDANCE)]
AttentionClearer = Annotated[StaffPrincipal, requires(Permission.APPOINTMENTS_ATTENTION_CLEAR)]
TicketResolver = Annotated[StaffPrincipal, requires(Permission.TICKETS_RESOLVE)]
AlertAcknowledger = Annotated[StaffPrincipal, requires(Permission.ALERTS_ACKNOWLEDGE)]


@dataclass(frozen=True)
class ScheduleOut:
    date: dt.date
    doctors: list[DoctorDayOut]


@dataclass(frozen=True)
class DoctorOut:
    id: UUID
    name: str
    specialty: str
    active: bool


@dataclass(frozen=True)
class Items[T]:
    items: list[T]


@dataclass(frozen=True)
class SlotOut:
    start: str
    time_label: str


@dataclass(frozen=True)
class AvailabilityOut:
    date: dt.date
    slots: list[SlotOut]


class PatientById(RequestBody):
    id: Identifier


class PatientNewIn(RequestBody):
    full_name: PlainText = Field(min_length=1, max_length=60)
    phone: PlainText = Field(min_length=3, max_length=30)
    verbal_consent: bool


KNOWN, NEW = union_tag("known"), union_tag("new")


def _patient_kind(value: object) -> str:
    """Only the chosen shape is validated, so the errors are about the fields the client meant to send."""
    known = "id" in value if isinstance(value, dict) else isinstance(value, PatientById)
    return KNOWN if known else NEW


class BookIn(RequestBody):
    doctor_id: Identifier
    start: Instant
    patient: Annotated[
        Annotated[PatientById, Tag(KNOWN)] | Annotated[PatientNewIn, Tag(NEW)], Discriminator(_patient_kind)
    ]


class CancelIn(RequestBody):
    reason: PlainText = Field(min_length=1, max_length=200)


class AttendanceIn(RequestBody):
    status: Literal["completed", "no_show"]


class ScheduleQuery(QueryParams):
    date: IsoDate


class DoctorsQuery(QueryParams):
    active: bool | None = None


class AvailabilityQuery(QueryParams):
    doctor_id: Identifier
    date: IsoDate


@router.get("/schedule")
@endpoint(auth="staff", entitlement=None, idempotency="none", rate_limit="R")
async def schedule(
    principal: AppointmentReader, api: Api, query: Annotated[ScheduleQuery, Query()]
) -> ScheduleOut:
    return ScheduleOut(query.date, await api.ops.schedule(principal, query.date))


@dataclass(frozen=True)
class ClinicTodayOut:
    date: dt.date
    timezone: str


@router.get("/clinic/today")
@endpoint(auth="staff", entitlement=None, idempotency="none", rate_limit="R")
async def clinic_today(principal: SignedIn, api: Api) -> ClinicTodayOut:
    day, timezone = await api.ops.clinic_today()
    return ClinicTodayOut(day, timezone)


@router.get("/attention")
@endpoint(auth="staff", entitlement=None, idempotency="none", rate_limit="R")
async def attention(principal: PanelReader, api: Api) -> AttentionPanelOut:
    return await api.ops.attention(principal)


@router.get("/doctors")
@endpoint(auth="staff", entitlement=None, idempotency="none", rate_limit="R")
async def doctors(
    principal: DoctorReader, api: Api, query: Annotated[DoctorsQuery, Query()]
) -> Items[DoctorOut]:
    reach = principal.access.authorize(Permission.DOCTORS_READ)
    async with tenant_session(api.session_factory) as session:
        statement = select(Doctor).where(doctors_within(reach)).order_by(Doctor.name)
        if query.active is not None:
            statement = statement.where(Doctor.active.is_(query.active))
        rows = (await session.scalars(statement)).all()
    return Items([DoctorOut(d.id, d.name, d.specialty, d.active) for d in rows])


@router.get("/availability")
@endpoint(auth="staff", entitlement=None, idempotency="none", rate_limit="R")
async def availability(
    principal: Booker, api: Api, query: Annotated[AvailabilityQuery, Query()]
) -> AvailabilityOut:
    slots = await api.ops.free_slots(principal, query.doctor_id, query.date)
    return AvailabilityOut(query.date, [SlotOut(s["start"], s["time_label"]) for s in slots])


class PhoneLookupIn(RequestBody):
    phone: PlainText = Field(min_length=3, max_length=30)


@router.post("/patients/lookup")
@endpoint(auth="staff", entitlement=None, idempotency="none", rate_limit="R")
async def patients(body: PhoneLookupIn, principal: PatientFinder, api: Api) -> Items[PatientRefOut]:
    """Exact match on the normalised phone. A POST body keeps the number out of URLs and their logs (L1)."""
    return Items(await api.ops.find_patients(principal, body.phone))


@router.post("/appointments", status_code=201)
@endpoint(auth="staff", entitlement=None, idempotency="key", rate_limit="M")
async def book(body: BookIn, principal: Booker, api: Api) -> AppointmentOut:
    if isinstance(body.patient, PatientById):
        return await api.ops.book(
            principal,
            doctor_id=body.doctor_id,
            start=body.start,
            patient_id=body.patient.id,
            new_patient=None,
        )
    new = NewPatient(body.patient.full_name, body.patient.phone, body.patient.verbal_consent)
    return await api.ops.book(
        principal, doctor_id=body.doctor_id, start=body.start, patient_id=None, new_patient=new
    )


@router.post("/appointments/{appointment_id}/cancel")
@endpoint(auth="staff", entitlement=None, idempotency="state", rate_limit="M")
async def cancel(appointment_id: UUID, body: CancelIn, principal: Canceller, api: Api) -> AppointmentOut:
    return await api.ops.cancel(principal, appointment_id, body.reason)


@router.post("/appointments/{appointment_id}/attendance")
@endpoint(auth="staff", entitlement=None, idempotency="state", rate_limit="W")
async def attendance(
    appointment_id: UUID, body: AttendanceIn, principal: AttendanceMarker, api: Api
) -> AppointmentOut:
    return await api.ops.mark_attendance(principal, appointment_id, body.status)


@router.post("/appointments/{appointment_id}/clear-attention")
@endpoint(auth="staff", entitlement=None, idempotency="state", rate_limit="W")
async def clear_attention(appointment_id: UUID, principal: AttentionClearer, api: Api) -> AppointmentOut:
    return await api.ops.clear_attention(principal, appointment_id)


@router.post("/tickets/{ticket_id}/resolve")
@endpoint(auth="staff", entitlement=None, idempotency="state", rate_limit="W")
async def resolve_ticket(ticket_id: UUID, principal: TicketResolver, api: Api) -> dict[str, Any]:
    return await api.ops.resolve_ticket(principal, ticket_id)


class MoveTicketIn(RequestBody):
    branch_id: Identifier
    reason: PlainText = Field(min_length=3, max_length=500)


@router.post("/tickets/{ticket_id}/move")
@endpoint(auth="staff", entitlement=None, idempotency="state", rate_limit="W")
async def move_ticket(
    ticket_id: UUID, body: MoveTicketIn, principal: TicketResolver, api: Api
) -> dict[str, Any]:
    """E01-S06-AC4: to another branch's queue, with a reason."""
    return await api.ops.move_ticket(principal, ticket_id, body.branch_id, body.reason)


@router.post("/alerts/{alert_id}/acknowledge")
@endpoint(auth="staff", entitlement=None, idempotency="state", rate_limit="W")
async def acknowledge_alert(alert_id: UUID, principal: AlertAcknowledger, api: Api) -> dict[str, Any]:
    return await api.ops.acknowledge_alert(principal, alert_id)
