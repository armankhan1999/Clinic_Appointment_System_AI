"""A doctor's weekly roster per branch and department (E01-S04; backend LLD 7.3 schedule rows).

They replace the Phase 1 handlers of the same paths, which knew one clinic: a save names its branch and
replaces the doctor's in-person sessions there, with If-Match on the doctor's version. Clashes are 409
ROSTER_OVERLAP or TRAVEL_BUFFER_TOO_SHORT, an HIS-mastered branch is 409 MANAGED_BY_HIS, and upcoming bookings
outside the new hours are never cancelled: without `confirm_affected` the save is 409 AFFECTED_BOOKINGS with
their list, with it they go to the front desk to reschedule.
"""

import datetime as dt
from dataclasses import dataclass
from typing import Annotated
from uuid import UUID

from fastapi import APIRouter, Query, Response
from pydantic import Field

from clinic.identity.api.deps import requires
from clinic.identity.app.access import StaffPrincipal
from clinic.identity.domain.permissions import Permission
from clinic.org.api.deps import Doctors
from clinic.org.app.rosters import AffectedView, RosterChange, RosterView, SessionView
from clinic.org.domain.roster import Session
from clinic.shared.api.concurrency import ExpectedVersion, etag
from clinic.shared.api.endpoint import endpoint
from clinic.shared.api.routing import StrictRoute
from clinic.shared.api.schemas import ClockTime, Identifier, IsoDate, QueryParams, RequestBody

router = APIRouter(tags=["rosters"], route_class=StrictRoute)

RosterReader = Annotated[StaffPrincipal, requires(Permission.DOCTORS_READ)]
RosterManager = Annotated[StaffPrincipal, requires(Permission.DOCTORS_SCHEDULE_MANAGE)]
MAX_SESSIONS = 70  # ten a day; a week's roster at one branch


class RosterQuery(QueryParams):
    branch_id: Identifier | None = None


class SessionIn(RequestBody):
    department_id: Identifier | None = None
    weekday: int = Field(ge=0, le=6)
    start: ClockTime
    end: ClockTime
    slot_minutes: int = Field(ge=1, le=240)
    valid_from: IsoDate | None = None
    valid_to: IsoDate | None = None


class RosterIn(RequestBody):
    branch_id: Identifier
    sessions: list[SessionIn] = Field(max_length=MAX_SESSIONS)


class RosterSaveIn(RosterIn):
    confirm_affected: bool = False


@dataclass(frozen=True)
class SessionOut:
    id: UUID
    branch_id: UUID
    department_id: UUID | None
    weekday: int
    start: str
    end: str
    slot_minutes: int
    valid_from: dt.date | None
    valid_to: dt.date | None
    consult_mode: str
    source: str
    synced_at: dt.datetime | None


@dataclass(frozen=True)
class BranchRosterOut:
    branch_id: UUID
    branch_name: str
    managed_by_his: bool
    last_synced_at: dt.datetime | None


@dataclass(frozen=True)
class RosterOut:
    doctor_id: UUID
    version: int
    branches: list[BranchRosterOut]
    sessions: list[SessionOut]


@dataclass(frozen=True)
class AffectedOut:
    appointment_id: UUID
    reference: str
    branch_id: UUID
    start: dt.datetime
    end: dt.datetime


@dataclass(frozen=True)
class PreviewOut:
    affected: list[AffectedOut]


@dataclass(frozen=True)
class RosterSavedOut:
    roster: RosterOut
    queued: list[AffectedOut]


def _session_out(each: SessionView) -> SessionOut:
    return SessionOut(
        id=each.id,
        branch_id=each.branch_id,
        department_id=each.department_id,
        weekday=each.weekday,
        start=each.start.strftime("%H:%M"),
        end=each.end.strftime("%H:%M"),
        slot_minutes=each.slot_minutes,
        valid_from=each.valid_from,
        valid_to=each.valid_to,
        consult_mode=each.consult_mode,
        source=each.source,
        synced_at=each.synced_at,
    )


def roster_out(view: RosterView) -> RosterOut:
    return RosterOut(
        doctor_id=view.doctor_id,
        version=view.version,
        branches=[
            BranchRosterOut(each.branch_id, each.branch_name, each.managed_by_his, each.last_synced_at)
            for each in view.branches
        ],
        sessions=[_session_out(each) for each in view.sessions],
    )


def _affected_out(item: AffectedView) -> AffectedOut:
    return AffectedOut(item.appointment_id, item.reference, item.branch_id, item.start, item.end)


def _change(doctor_id: UUID, body: RosterIn, *, confirm_affected: bool = False) -> RosterChange:
    sessions = tuple(
        Session(
            branch_id=body.branch_id,
            department_id=each.department_id,
            weekday=each.weekday,
            start=each.start,
            end=each.end,
            slot_minutes=each.slot_minutes,
            valid_from=each.valid_from,
            valid_to=each.valid_to,
        )
        for each in body.sessions
    )
    return RosterChange(doctor_id, body.branch_id, sessions, confirm_affected=confirm_affected)


@router.get("/doctors/{doctor_id}/schedule")
@endpoint(auth="staff", entitlement=None, idempotency="none", rate_limit="R")
async def get_roster(
    doctor_id: UUID,
    query: Annotated[RosterQuery, Query()],
    response: Response,
    principal: RosterReader,
    doctors: Doctors,
) -> RosterOut:
    """The sessions at the branches the caller may see; `branch_id` narrows to one."""
    view = await doctors.rosters.read(principal, doctor_id, query.branch_id)
    response.headers["ETag"] = etag(view.version)
    return roster_out(view)


@router.post("/doctors/{doctor_id}/schedule/preview")
@endpoint(auth="staff", entitlement=None, idempotency="none", rate_limit="W")
async def preview_roster(
    doctor_id: UUID, body: RosterIn, principal: RosterManager, doctors: Doctors
) -> PreviewOut:
    """The upcoming bookings the proposed roster would leave outside its hours; writes nothing."""
    affected = await doctors.rosters.preview(principal, _change(doctor_id, body))
    return PreviewOut([_affected_out(each) for each in affected])


@router.put("/doctors/{doctor_id}/schedule")
@endpoint(auth="staff", entitlement=None, idempotency="natural", rate_limit="W")
async def put_roster(
    doctor_id: UUID,
    body: RosterSaveIn,
    principal: RosterManager,  # before If-Match: a caller without the permission is told 403, not 428
    version: ExpectedVersion,
    response: Response,
    doctors: Doctors,
) -> RosterSavedOut:
    change = _change(doctor_id, body, confirm_affected=body.confirm_affected)
    saved = await doctors.rosters.save(principal, change, version)
    response.headers["ETag"] = etag(saved.roster.version)
    return RosterSavedOut(roster_out(saved.roster), [_affected_out(each) for each in saved.queued])
