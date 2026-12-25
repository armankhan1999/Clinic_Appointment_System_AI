"""Doctor profiles for staff (E09-S01-T02; backend LLD 7.3): read, edit as a draft, publish by a second
person, and record the registration check."""

import datetime as dt
from dataclasses import dataclass
from typing import Annotated, Literal
from uuid import UUID

from fastapi import APIRouter, Request, Response
from pydantic import AfterValidator, Field
from pydantic_core import PydanticCustomError

from clinic.identity.api.deps import requires
from clinic.identity.app.access import StaffPrincipal
from clinic.identity.domain.permissions import Permission
from clinic.org.api.deps import Doctors
from clinic.org.app.profiles import BranchRoom, ProfileView
from clinic.org.domain.claims_check import hidden_characters
from clinic.shared.api.client import origin_of
from clinic.shared.api.concurrency import ExpectedVersion, etag
from clinic.shared.api.endpoint import endpoint
from clinic.shared.api.routing import StrictRoute
from clinic.shared.api.schemas import Identifier, PatchBody, PlainText, RequestBody, Room

router = APIRouter(tags=["doctors"], route_class=StrictRoute)

DoctorReader = Annotated[StaffPrincipal, requires(Permission.DOCTORS_READ)]
DoctorManager = Annotated[StaffPrincipal, requires(Permission.DOCTORS_MANAGE)]
Publisher = Annotated[StaffPrincipal, requires(Permission.PROFILE_PUBLISH)]
LanguageTag = Annotated[str, Field(min_length=2, max_length=35)]


def _visible(value: str) -> str:
    if hidden_characters(value):
        raise PydanticCustomError("hidden_characters", "Remove the hidden characters from this text.")
    return value


# Doctor profile text, which patients read and the banned-claims check folds (security review, E09-S06).
ProfileText = Annotated[PlainText, AfterValidator(_visible)]


class ProfilePatch(PatchBody):
    """An empty text clears the field; the specialty cannot be cleared."""

    specialty: ProfileText | None = Field(default=None, max_length=120)
    qualifications: ProfileText | None = Field(default=None, max_length=300)
    registration_council: ProfileText | None = Field(default=None, max_length=120)
    registration_number: ProfileText | None = Field(default=None, max_length=60)
    hpr_id: ProfileText | None = Field(default=None, max_length=64)
    languages: list[LanguageTag] | None = Field(default=None, max_length=20)
    branch_ids: list[Identifier] | None = Field(default=None, min_length=1, max_length=50)
    # English or Hindi, at most 120 words as the directory shows it; checked for banned claims at publish.
    bio: ProfileText | None = Field(default=None, max_length=1500)
    # Only false: removes the AI-assisted mark, an audited edit published by a second person. The mark is
    # set by the service alone, when a bio is saved after an AI draft.
    bio_ai_assisted: Literal[False] | None = None


class RoomIn(RequestBody):
    room: Room | None  # null clears it


class RegistrationCheckIn(RequestBody):
    public_register: PlainText = Field(min_length=1, max_length=200)  # such as "NMC Indian Medical Register"


@dataclass(frozen=True)
class OpdHoursOut:
    branch_id: UUID
    weekday: int
    start: dt.time
    end: dt.time


@dataclass(frozen=True)
class BranchRoomOut:
    branch_id: UUID
    room: str | None


@dataclass(frozen=True)
class ProfileOut:
    id: UUID
    name: str
    specialty: str
    qualifications: str | None
    registration_council: str | None
    registration_number: str | None
    hpr_id: str | None
    languages: list[str]
    branch_ids: list[UUID]
    department_id: UUID | None
    opd_hours: list[OpdHoursOut]
    rooms: list[BranchRoomOut]
    status: str
    slug: str | None
    edited_by_you: bool
    registration_entered_by_you: bool
    published_at: dt.datetime | None
    registration_checked: bool
    registration_checked_at: dt.datetime | None
    registration_check_register: str | None
    bio: str | None
    bio_status: str
    bio_ai_assisted: bool
    # When an edit removed the AI-assisted label since the last publish; the publisher checks it.
    bio_ai_unmarked_at: dt.datetime | None
    version: int


@dataclass(frozen=True)
class BioDraftOut:
    en: str
    hi: str
    label: str


def profile_out(view: ProfileView, response: Response) -> ProfileOut:
    response.headers["ETag"] = etag(view.version)
    built = {"opd_hours", "rooms"}
    fields = {name: getattr(view, name) for name in ProfileOut.__dataclass_fields__ if name not in built}
    hours = [OpdHoursOut(h.branch_id, h.weekday, h.start, h.end) for h in view.opd_hours]
    return ProfileOut(**fields, opd_hours=hours, rooms=[_room_out(each) for each in view.rooms])


def _room_out(room: BranchRoom) -> BranchRoomOut:
    return BranchRoomOut(room.branch_id, room.room)


@router.get("/doctors/{doctor_id}/profile")
@endpoint(auth="staff", entitlement=None, idempotency="none", rate_limit="R")
async def read_profile(
    doctor_id: UUID, request: Request, response: Response, principal: DoctorReader, doctors: Doctors
) -> ProfileOut:
    return profile_out(await doctors.profiles.read(principal, doctor_id, origin_of(request)), response)


@router.patch("/doctors/{doctor_id}/profile")
@endpoint(auth="staff", entitlement=None, idempotency="natural", rate_limit="W")
async def change_profile(
    doctor_id: UUID,
    body: ProfilePatch,
    version: ExpectedVersion,
    request: Request,
    response: Response,
    principal: DoctorManager,
    doctors: Doctors,
) -> ProfileOut:
    changes = body.model_dump(exclude_unset=True)
    view = await doctors.profiles.change(principal, doctor_id, version, changes, origin_of(request))
    return profile_out(view, response)


@router.put("/doctors/{doctor_id}/branches/{branch_id}/room")
@endpoint(auth="staff", entitlement=None, idempotency="natural", rate_limit="W")
async def set_room(
    doctor_id: UUID,
    branch_id: UUID,
    body: RoomIn,
    request: Request,
    response: Response,
    principal: DoctorManager,
    doctors: Doctors,
) -> ProfileOut:
    """Where the doctor sees patients at this branch (D-96); Call next shows it on the waiting-hall
    screens. It needs no new publish. A branch outside the caller's reach, or one the doctor does not work
    at, is 404."""
    view = await doctors.profiles.set_room(principal, doctor_id, branch_id, body.room, origin_of(request))
    return profile_out(view, response)


@router.post("/doctors/{doctor_id}/profile/publish")
@endpoint(auth="staff", entitlement=None, idempotency="state", rate_limit="W")
async def publish_profile(
    doctor_id: UUID,
    version: ExpectedVersion,
    request: Request,
    response: Response,
    principal: Publisher,
    doctors: Doctors,
) -> ProfileOut:
    view = await doctors.profiles.publish(principal, doctor_id, version, origin_of(request))
    return profile_out(view, response)


@router.post("/doctors/{doctor_id}/profile/bio-drafts")
@endpoint(auth="staff", entitlement=None, idempotency="key", rate_limit="AI")
async def draft_bio(
    doctor_id: UUID, request: Request, principal: DoctorManager, doctors: Doctors
) -> BioDraftOut:
    draft = await doctors.profiles.draft_bio(principal, doctor_id, origin_of(request))
    return BioDraftOut(draft.en, draft.hi, draft.label)


@router.post("/doctors/{doctor_id}/registration-check")
@endpoint(auth="staff", entitlement=None, idempotency="state", rate_limit="W")
async def check_registration(
    doctor_id: UUID,
    body: RegistrationCheckIn,
    version: ExpectedVersion,
    request: Request,
    response: Response,
    principal: Publisher,
    doctors: Doctors,
) -> ProfileOut:
    view = await doctors.profiles.check_registration(
        principal, doctor_id, version, body.public_register, origin_of(request)
    )
    return profile_out(view, response)
