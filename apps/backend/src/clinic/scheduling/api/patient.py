"""Booking in the patient app (E06-S03-T04; backend LLD 7.4): a published doctor's free times without sign-in,
and the booking itself for a person of the signed-in holder's family. Rate class P."""

from dataclasses import dataclass
from datetime import date, datetime
from typing import Annotated
from uuid import UUID

from fastapi import APIRouter, Depends, Query, Request, Response
from pydantic import Field

from clinic.identity.api.patient import PatientSession, client_of, rate_class
from clinic.platform.api.patient import Tenant
from clinic.scheduling.app.availability import SlotOffer
from clinic.scheduling.app.patient_booking import PatientBooking
from clinic.shared.api.endpoint import endpoint
from clinic.shared.api.idempotency import REPLAYED_HEADER, IdempotencyKeyHeader
from clinic.shared.api.routing import StrictRoute
from clinic.shared.api.schemas import Identifier, Instant, QueryParams, RequestBody

router = APIRouter(route_class=StrictRoute, tags=["booking"])

SLUG = Field(min_length=3, max_length=80, pattern=r"^[a-z0-9-]{3,80}$")


class TimesParams(QueryParams):
    doctor: str = SLUG


@dataclass(frozen=True)
class TimeOut:
    branch_id: UUID
    branch_name: str
    start: datetime
    end: datetime
    time_zone: str


@dataclass(frozen=True)
class TimesOut:
    doctor_name: str
    slots: list[TimeOut]


class BookingBody(RequestBody):
    person_id: Identifier  # the picker's choice; bound to the session's holder, never trusted alone
    doctor: str = SLUG
    branch_id: Identifier
    start: Instant


@dataclass(frozen=True)
class BookedOut:
    appointment_id: UUID
    reference: str
    status: str
    person_name: str
    relationship: str
    date_of_birth: date | None
    doctor_name: str
    slot: TimeOut
    fee_paise: int | None


def booking(request: Request) -> PatientBooking:
    found: PatientBooking = request.app.state.booking
    return found


BookingDep = Annotated[PatientBooking, Depends(booking)]


def _time(item: SlotOffer) -> TimeOut:
    return TimeOut(
        branch_id=item.branch_id,
        branch_name=item.branch_name,
        start=item.start,
        end=item.end,
        time_zone=item.time_zone,
    )


@router.get("/availability", openapi_extra=rate_class("P"))
@endpoint(auth="public", entitlement=None, idempotency="none", rate_limit="P")
async def doctor_times(
    query: Annotated[TimesParams, Query()], tenant: Tenant, service: BookingDep
) -> TimesOut:
    times = await service.times(query.doctor)
    return TimesOut(doctor_name=times.doctor_name, slots=[_time(item) for item in times.slots])


@router.post("/appointments", status_code=201, openapi_extra=rate_class("P"))
@endpoint(auth="patient", entitlement=None, idempotency="key", rate_limit="P")
async def book(
    body: BookingBody,
    key: IdempotencyKeyHeader,
    request: Request,
    response: Response,
    principal: PatientSession,
    service: BookingDep,
) -> BookedOut:
    done = await service.book(
        holder_id=principal.account_holder_id,
        person_id=body.person_id,
        slug=body.doctor,
        branch_id=body.branch_id,
        start=body.start,
        client=client_of(request),
        idempotency_key=key,
    )
    if done.booked.replayed:
        response.headers[REPLAYED_HEADER] = "true"
    booked, person = done.booked, done.person
    return BookedOut(
        appointment_id=booked.appointment_id,
        reference=booked.reference,
        status=booked.status,
        person_name=person.full_name,
        relationship=person.relationship,
        date_of_birth=person.date_of_birth,
        doctor_name=booked.slot.doctor_name,
        slot=_time(booked.slot),
        fee_paise=booked.fee_paise,
    )
