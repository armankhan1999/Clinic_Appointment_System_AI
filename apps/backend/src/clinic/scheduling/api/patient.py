"""Booking in the patient app (E06-S03-T04, E03-S07-T01; backend LLD 7.4): a published doctor's free times
without sign-in, a hold on the chosen time while the person confirms, and the booking itself from that hold
for a person of the signed-in holder's family. Rate class P."""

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


class HoldBody(RequestBody):
    doctor: str = SLUG
    branch_id: Identifier
    start: Instant


@dataclass(frozen=True)
class HoldOut:
    hold_id: UUID
    doctor_name: str
    slot: TimeOut
    expires_at: datetime
    server_time: datetime  # the countdown is expires_at minus this, never the device's clock


class BookingBody(RequestBody):
    person_id: Identifier  # the picker's choice; bound to the session's holder, never trusted alone
    doctor: str = SLUG
    branch_id: Identifier
    start: Instant
    hold_id: Identifier  # the holder's hold on this slot (POST /slot-holds)


@dataclass(frozen=True)
class PaymentDueOut:
    """Pay-to-confirm (E19-S02): what the patient pays before the hold ends; the link goes by message."""

    intent_id: UUID
    amount_paise: int
    expires_at: datetime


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
    payment: PaymentDueOut | None = None  # set while the status is pending_payment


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


@router.post("/slot-holds", status_code=201, openapi_extra=rate_class("P"))
@endpoint(auth="patient", entitlement=None, idempotency="key", rate_limit="P")
async def hold_slot(
    body: HoldBody,
    key: IdempotencyKeyHeader,
    request: Request,
    response: Response,
    principal: PatientSession,
    service: BookingDep,
) -> HoldOut:
    held = await service.hold(
        holder_id=principal.account_holder_id,
        slug=body.doctor,
        branch_id=body.branch_id,
        start=body.start,
        client=client_of(request),
        idempotency_key=key,
    )
    if held.replayed:
        response.headers[REPLAYED_HEADER] = "true"
    return HoldOut(
        hold_id=held.hold_id,
        doctor_name=held.slot.doctor_name,
        slot=_time(held.slot),
        expires_at=held.expires_at,
        server_time=held.server_time,
    )


@router.delete("/slot-holds/{hold_id}", status_code=204, openapi_extra=rate_class("P"))
@endpoint(auth="patient", entitlement=None, idempotency="natural", rate_limit="P")
async def release_slot(
    hold_id: UUID, request: Request, principal: PatientSession, service: BookingDep
) -> Response:
    await service.release(holder_id=principal.account_holder_id, hold_id=hold_id, client=client_of(request))
    return Response(status_code=204)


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
        hold_id=body.hold_id,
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
        payment=None
        if booked.payment is None
        else PaymentDueOut(booked.payment.intent_id, booked.payment.amount_paise, booked.payment.expires_at),
    )
