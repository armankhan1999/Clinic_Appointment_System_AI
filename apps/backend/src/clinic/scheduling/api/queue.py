"""The OPD queue for staff (E13-S01, E13-S02, E13-S03; backend LLD 7.3): check a booked patient in, issue a
walk-in token, read a doctor's waiting tokens in call order, the doctor's Call next, Start and status taps, a
break, and the front desk's priority override and transfer. Plan feature F13."""

from dataclasses import dataclass
from datetime import date, datetime
from typing import Annotated, Final, Literal
from uuid import UUID

from fastapi import APIRouter, Query, Request, Response
from pydantic import AfterValidator, Field, StringConstraints

from clinic.identity.api.deps import requires
from clinic.identity.api.patient import client_of
from clinic.identity.app.access import StaffPrincipal
from clinic.identity.domain.permissions import Permission
from clinic.scheduling.api.deps import Scheduling
from clinic.scheduling.app.queue import QueueEntry, TokenView
from clinic.scheduling.app.queue_desk import DeskAction, PauseView
from clinic.scheduling.app.queue_moves import PriorityReason
from clinic.shared.api.endpoint import endpoint
from clinic.shared.api.idempotency import IdempotencyKeyHeader
from clinic.shared.api.routing import StrictRoute
from clinic.shared.api.schemas import Identifier, QueryParams, RequestBody
from clinic.shared.unicode_safety import ignorable

QUEUE_FEATURE: Final = "F13"

router = APIRouter(tags=["queue"], route_class=StrictRoute)

Arriver = Annotated[StaffPrincipal, requires(Permission.APPOINTMENTS_ARRIVE)]
Reader = Annotated[StaffPrincipal, requires(Permission.QUEUE_READ)]
Operator = Annotated[StaffPrincipal, requires(Permission.QUEUE_OPERATE)]
Mover = Annotated[StaffPrincipal, requires(Permission.QUEUE_PRIORITISE)]  # front desk and branch admin


def _visible(text: str) -> str:
    if any(ignorable(character) for character in text):
        raise ValueError("Use letters, numbers, spaces, '-', '/' or '.' only.")
    return text


# A room as the desk names it, for example "14" or "OPD-3"; shown to the patient in the transfer message.
Room = Annotated[
    str,
    StringConstraints(strip_whitespace=True, min_length=1, max_length=40, pattern=r"^\w[\w ./-]*$"),
    AfterValidator(_visible),
]


class ArriveIn(RequestBody):
    # The desk read back the patient's full name and date of birth (two identifiers, E13-S01-AC4).
    identifiers_confirmed: bool


class WalkInIn(RequestBody):
    patient_id: Identifier
    doctor_id: Identifier
    branch_id: Identifier
    identifiers_confirmed: bool


class CallNextIn(RequestBody):
    branch_id: Identifier


class StatusIn(RequestBody):
    action: Literal["skip", "recall", "done", "left"]


class PauseIn(RequestBody):
    branch_id: Identifier
    minutes: int = Field(ge=5, le=480)


class ResumeIn(RequestBody):
    branch_id: Identifier


class PriorityIn(RequestBody):
    reason: PriorityReason


class TransferIn(RequestBody):
    doctor_id: Identifier
    room: Room


@dataclass(frozen=True)
class PauseOut:
    doctor_id: UUID
    branch_id: UUID
    pause_id: UUID | None
    paused_until: datetime | None


def pause_out(view: PauseView) -> PauseOut:
    return PauseOut(view.doctor_id, view.branch_id, view.pause_id, view.paused_until)


class QueueParams(QueryParams):
    branch_id: Identifier
    doctor_id: Identifier


@dataclass(frozen=True)
class TokenOut:
    token_id: UUID
    label: str
    kind: str
    status: str
    doctor_id: UUID | None
    branch_id: UUID
    appointment_id: UUID | None
    service_date: date
    arrived_opd_at: datetime
    version: int
    priority_reason: str | None
    room: str | None


@dataclass(frozen=True)
class QueueEntryOut:
    position: int
    token: TokenOut
    patient_name: str | None
    booked_at: datetime | None


@dataclass(frozen=True)
class QueueOut:
    items: list[QueueEntryOut]
    with_doctor: list[QueueEntryOut]
    recall: list[QueueEntryOut]
    paused_until: datetime | None


def token_out(view: TokenView) -> TokenOut:
    return TokenOut(**{name: getattr(view, name) for name in TokenOut.__dataclass_fields__})


def entry_out(entry: QueueEntry) -> QueueEntryOut:
    return QueueEntryOut(entry.position, token_out(entry.token), entry.patient_name, entry.booked_at)


@router.post("/appointments/{appointment_id}/arrive")
@endpoint(auth="staff", entitlement=QUEUE_FEATURE, idempotency="state", rate_limit="W")
async def arrive(
    appointment_id: UUID,
    body: ArriveIn,
    request: Request,
    response: Response,
    principal: Arriver,
    scheduling: Scheduling,
) -> TokenOut:
    """201 with a new token; 200 with the same token when the visit was already checked in (AC3)."""
    token, new = await scheduling.queue.arrive(
        principal, appointment_id, identifiers_confirmed=body.identifiers_confirmed, client=client_of(request)
    )
    response.status_code = 201 if new else 200
    return token_out(token)


@router.post("/queue/tokens")
@endpoint(auth="staff", entitlement=QUEUE_FEATURE, idempotency="key", rate_limit="W")
async def issue_walk_in(
    body: WalkInIn, request: Request, response: Response, principal: Arriver, scheduling: Scheduling
) -> TokenOut:
    token, new = await scheduling.queue.walk_in(
        principal,
        patient_id=body.patient_id,
        doctor_id=body.doctor_id,
        branch_id=body.branch_id,
        identifiers_confirmed=body.identifiers_confirmed,
        client=client_of(request),
    )
    response.status_code = 201 if new else 200
    return token_out(token)


@router.get("/queue")
@endpoint(auth="staff", entitlement=QUEUE_FEATURE, idempotency="none", rate_limit="R")
async def read_queue(
    query: Annotated[QueueParams, Query()], principal: Reader, scheduling: Scheduling
) -> QueueOut:
    """`items`: waiting, in call order; `with_doctor`: called or in consultation; `recall`: skipped once;
    `paused_until`: the end of the doctor's break, or null when the queue runs."""
    board = await scheduling.queue.board(principal, query.branch_id, query.doctor_id)
    return QueueOut(
        [entry_out(each) for each in board.waiting],
        [entry_out(each) for each in board.with_doctor],
        [entry_out(each) for each in board.recall],
        board.paused_until,
    )


@router.post("/queue/doctors/{doctor_id}/call-next")
@endpoint(auth="staff", entitlement=QUEUE_FEATURE, idempotency="key", rate_limit="W")
async def call_next(
    doctor_id: UUID,
    body: CallNextIn,
    key: IdempotencyKeyHeader,
    request: Request,
    principal: Operator,
    scheduling: Scheduling,
) -> TokenOut:
    """The next token by the branch's call order, now Called; 409 QUEUE_PAUSED during a break. A retry with
    the same Idempotency-Key answers the token the first request called."""
    token = await scheduling.desk.call_next(principal, doctor_id, body.branch_id, client_of(request), key=key)
    return token_out(token)


@router.post("/queue/tokens/{token_id}/start")
@endpoint(auth="staff", entitlement=QUEUE_FEATURE, idempotency="state", rate_limit="W")
async def start(token_id: UUID, request: Request, principal: Operator, scheduling: Scheduling) -> TokenOut:
    return token_out(await scheduling.desk.start(principal, token_id, client_of(request)))


@router.post("/queue/tokens/{token_id}/status")
@endpoint(auth="staff", entitlement=QUEUE_FEATURE, idempotency="state", rate_limit="W")
async def set_status(
    token_id: UUID, body: StatusIn, request: Request, principal: Operator, scheduling: Scheduling
) -> TokenOut:
    action: DeskAction = body.action
    return token_out(await scheduling.desk.set_status(principal, token_id, action, client_of(request)))


@router.post("/queue/doctors/{doctor_id}/pause")
@endpoint(auth="staff", entitlement=QUEUE_FEATURE, idempotency="key", rate_limit="W")
async def pause(
    doctor_id: UUID,
    body: PauseIn,
    key: IdempotencyKeyHeader,
    request: Request,
    principal: Operator,
    scheduling: Scheduling,
) -> PauseOut:
    """A break of 5 to 480 minutes: Call next is 409 QUEUE_PAUSED until it ends or is resumed (AC3)."""
    client = client_of(request)
    view = await scheduling.desk.pause(principal, doctor_id, body.branch_id, body.minutes, client, key=key)
    return pause_out(view)


@router.post("/queue/doctors/{doctor_id}/resume")
@endpoint(auth="staff", entitlement=QUEUE_FEATURE, idempotency="state", rate_limit="W")
async def resume(
    doctor_id: UUID, body: ResumeIn, request: Request, principal: Operator, scheduling: Scheduling
) -> PauseOut:
    return pause_out(await scheduling.desk.resume(principal, doctor_id, body.branch_id, client_of(request)))


@router.post("/queue/tokens/{token_id}/priority")
@endpoint(auth="staff", entitlement=QUEUE_FEATURE, idempotency="state", rate_limit="W")
async def prioritise(
    token_id: UUID, body: PriorityIn, request: Request, principal: Mover, scheduling: Scheduling
) -> TokenOut:
    """A waiting token moves up for a listed reason and is called next (AC1); the same reason again changes
    nothing. 403 without the front-desk or branch-admin role, 404 outside the caller's branches."""
    reason: PriorityReason = body.reason
    return token_out(await scheduling.moves.prioritise(principal, token_id, reason, client_of(request)))


@router.post("/queue/tokens/{token_id}/transfer")
@endpoint(auth="staff", entitlement=QUEUE_FEATURE, idempotency="key", rate_limit="W")
async def transfer(
    token_id: UUID,
    body: TransferIn,
    key: IdempotencyKeyHeader,
    request: Request,
    principal: Mover,
    scheduling: Scheduling,
) -> TokenOut:
    """A waiting token joins another doctor's queue at the branch, in the named room, keeping its label and
    arrival (AC2); the patient gets one message. 409 for a token not waiting, the same doctor, or a doctor
    with no session here today. A retry with the same Idempotency-Key answers the first transfer."""
    client = client_of(request)
    view = await scheduling.moves.transfer(principal, token_id, body.doctor_id, body.room, client, key=key)
    return token_out(view)
