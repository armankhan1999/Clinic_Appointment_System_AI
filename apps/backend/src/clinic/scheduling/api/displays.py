"""Waiting-hall screens for branch admins (E13-S04-AC1, AC4; backend LLD 7.3): create a screen for a branch
and its rooms, list the screens, pair one with the code its TV shows, and revoke one. Plan feature F13."""

from dataclasses import dataclass
from datetime import datetime
from typing import Annotated
from uuid import UUID

from fastapi import APIRouter, Query, Request
from pydantic import Field, StringConstraints

from clinic.identity.api.deps import requires
from clinic.identity.api.patient import client_of
from clinic.identity.app.access import StaffPrincipal
from clinic.identity.domain.permissions import Permission
from clinic.scheduling.api.deps import Scheduling
from clinic.scheduling.api.queue import QUEUE_FEATURE
from clinic.scheduling.app.displays import DisplayView
from clinic.shared.api.endpoint import endpoint
from clinic.shared.api.idempotency import IdempotencyKeyHeader
from clinic.shared.api.routing import StrictRoute
from clinic.shared.api.schemas import Identifier, PlainText, QueryParams, RequestBody, Room

router = APIRouter(tags=["queue"], route_class=StrictRoute)

Manager = Annotated[StaffPrincipal, requires(Permission.QUEUE_DISPLAYS_MANAGE)]  # branch admin

PairingCode = Annotated[str, StringConstraints(min_length=6, max_length=6, pattern=r"^[0-9]{6}$")]


class DisplayIn(RequestBody):
    branch_id: Identifier
    name: PlainText = Field(min_length=1, max_length=120)
    rooms: list[Room] = Field(default_factory=list, max_length=100)  # none: the whole branch


class DisplayParams(QueryParams):
    branch_id: Identifier | None = None


class PairIn(RequestBody):
    code: PairingCode


@dataclass(frozen=True)
class DisplayOut:
    id: UUID
    branch_id: UUID
    name: str
    rooms: list[str]
    status: str
    paired_at: datetime | None
    last_seen_at: datetime | None
    display_path: str
    version: int


@dataclass(frozen=True)
class DisplayList:
    items: list[DisplayOut]


def display_out(view: DisplayView) -> DisplayOut:
    return DisplayOut(
        view.device_id,
        view.branch_id,
        view.name,
        list(view.rooms),
        view.status,
        view.paired_at,
        view.last_seen_at,
        view.display_path,
        view.version,
    )


@router.post("/display-devices", status_code=201)
@endpoint(auth="staff", entitlement=QUEUE_FEATURE, idempotency="key", rate_limit="W")
async def create_display(
    body: DisplayIn, key: IdempotencyKeyHeader, request: Request, principal: Manager, scheduling: Scheduling
) -> DisplayOut:
    """A screen waiting to be paired; open `display_path` on the TV to show its code. A branch outside the
    caller's reach is 404. A retry with the same Idempotency-Key answers the first screen."""
    view = await scheduling.displays.create(
        principal, body.branch_id, body.name, body.rooms, client_of(request), key=key
    )
    return display_out(view)


@router.get("/display-devices")
@endpoint(auth="staff", entitlement=QUEUE_FEATURE, idempotency="none", rate_limit="R")
async def list_displays(
    query: Annotated[DisplayParams, Query()], principal: Manager, scheduling: Scheduling
) -> DisplayList:
    """The screens of the caller's branches (at most 200), revoked ones last."""
    views = await scheduling.displays.list(principal, query.branch_id)
    return DisplayList([display_out(each) for each in views])


@router.post("/display-devices/{device_id}/pair")
@endpoint(auth="staff", entitlement=QUEUE_FEATURE, idempotency="state", rate_limit="W")
async def pair_display(
    device_id: UUID, body: PairIn, request: Request, principal: Manager, scheduling: Scheduling
) -> DisplayOut:
    """The admin types the 6-digit code the TV shows. A wrong or expired code, or a screen not waiting to be
    paired, is 422 VALIDATION_ERROR."""
    return display_out(await scheduling.displays.pair(principal, device_id, body.code, client_of(request)))


@router.delete("/display-devices/{device_id}", status_code=204)
@endpoint(auth="staff", entitlement=QUEUE_FEATURE, idempotency="natural", rate_limit="W")
async def revoke_display(
    device_id: UUID, request: Request, principal: Manager, scheduling: Scheduling
) -> None:
    """The screen stops showing the queue at its next check (within 60 s)."""
    await scheduling.displays.revoke(principal, device_id, client_of(request))
