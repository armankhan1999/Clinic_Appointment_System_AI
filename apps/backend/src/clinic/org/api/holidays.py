"""Holidays of a branch or of every branch (E01-S01). GET lists a date range, POST adds a day, DELETE removes
one; a second holiday on the same day and place is 409 HOLIDAY_EXISTS."""

import datetime as dt
from dataclasses import dataclass
from typing import Annotated, Literal
from uuid import UUID

from fastapi import APIRouter, Query, Response
from pydantic import Field

from clinic.identity.api.deps import requires
from clinic.identity.app.access import StaffPrincipal
from clinic.identity.domain.permissions import Permission
from clinic.org.api.deps import Doctors
from clinic.org.app.holidays import HolidayDraft, HolidayView
from clinic.shared.api.endpoint import endpoint
from clinic.shared.api.routing import StrictRoute
from clinic.shared.api.schemas import ClockTime, Identifier, IsoDate, PlainText, QueryParams, RequestBody

router = APIRouter(tags=["holidays"], route_class=StrictRoute)

OrgReader = Annotated[StaffPrincipal, requires(Permission.ORGANISATION_READ)]
# A branch's holiday needs branches.manage there, the hospital's organisation.manage: the service decides.
HolidayWriter = Annotated[
    StaffPrincipal, requires(Permission.BRANCHES_MANAGE, Permission.ORGANISATION_MANAGE)
]


class HolidayQuery(QueryParams):
    start: IsoDate = Field(alias="from")
    end: IsoDate = Field(alias="to")
    branch_id: Identifier | None = None


class HolidayIn(RequestBody):
    branch_id: Identifier | None = None  # none: every branch
    date: IsoDate
    name: PlainText = Field(min_length=1, max_length=120)
    kind: Literal["closed", "reduced_hours"] = "closed"
    open_from: ClockTime | None = None
    open_to: ClockTime | None = None


@dataclass(frozen=True)
class HolidayOut:
    id: UUID
    branch_id: UUID | None
    date: dt.date
    name: str
    kind: str
    open_from: str | None
    open_to: str | None


@dataclass(frozen=True)
class HolidayList:
    items: list[HolidayOut]


def _out(view: HolidayView) -> HolidayOut:
    def clock(value: dt.time | None) -> str | None:
        return None if value is None else value.strftime("%H:%M")

    return HolidayOut(
        view.id, view.branch_id, view.day, view.name, view.kind, clock(view.open_from), clock(view.open_to)
    )


@router.get("/holidays")
@endpoint(auth="staff", entitlement=None, idempotency="none", rate_limit="R")
async def list_holidays(
    query: Annotated[HolidayQuery, Query()], principal: OrgReader, doctors: Doctors
) -> HolidayList:
    found = await doctors.holidays.list(principal, query.start, query.end, query.branch_id)
    return HolidayList([_out(each) for each in found])


@router.post("/holidays", status_code=201)
@endpoint(auth="staff", entitlement=None, idempotency="natural", rate_limit="W")
async def add_holiday(body: HolidayIn, principal: HolidayWriter, doctors: Doctors) -> HolidayOut:
    draft = HolidayDraft(body.branch_id, body.date, body.name, body.kind, body.open_from, body.open_to)
    return _out(await doctors.holidays.create(principal, draft))


@router.delete("/holidays/{holiday_id}", status_code=204)
@endpoint(auth="staff", entitlement=None, idempotency="natural", rate_limit="W")
async def remove_holiday(holiday_id: UUID, principal: HolidayWriter, doctors: Doctors) -> Response:
    await doctors.holidays.delete(principal, holiday_id)
    return Response(status_code=204)
