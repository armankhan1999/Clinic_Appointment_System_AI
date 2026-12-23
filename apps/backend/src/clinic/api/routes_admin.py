"""Administration (docs/api/staff-api.md). Each route names the permission it needs (P3-S05-T04)."""

import datetime as dt
from dataclasses import dataclass
from typing import Annotated, Any, Literal
from uuid import UUID

from fastapi import APIRouter, Query, Response
from pydantic import Field, field_validator
from pydantic_core import PydanticKnownError

from clinic.agent.guardrails import normalise
from clinic.api.deps import Api
from clinic.db.models import ClinicInfo
from clinic.domain.messages import MAX_MESSAGE_CHARS
from clinic.identity.api.deps import requires
from clinic.identity.contracts import Permission, StaffPrincipal
from clinic.org.api.profiles import ProfileText
from clinic.services.admin import DoctorOut, StaffUserOut
from clinic.services.staff_ops import AppointmentOut
from clinic.shared.api.endpoint import endpoint
from clinic.shared.api.routing import Phase1Route
from clinic.shared.api.schemas import (
    ClockTime,
    Identifier,
    IsoDate,
    PageQuery,
    PatchBody,
    PlainText,
    QueryParams,
    RequestBody,
)

router = APIRouter(tags=["admin"], route_class=Phase1Route)

DoctorManager = Annotated[StaffPrincipal, requires(Permission.DOCTORS_MANAGE)]
RosterManager = Annotated[StaffPrincipal, requires(Permission.DOCTORS_SCHEDULE_MANAGE)]
AnswerManager = Annotated[StaffPrincipal, requires(Permission.ANSWERS_MANAGE)]
SettingsReader = Annotated[StaffPrincipal, requires(Permission.SETTINGS_READ)]
SettingsWriter = Annotated[StaffPrincipal, requires(Permission.SETTINGS_WRITE)]
AuditReader = Annotated[StaffPrincipal, requires(Permission.AUDIT_READ)]
AnalyticsReader = Annotated[StaffPrincipal, requires(Permission.ANALYTICS_READ)]
StaffReader = Annotated[StaffPrincipal, requires(Permission.STAFF_READ)]
StaffManager = Annotated[StaffPrincipal, requires(Permission.STAFF_MANAGE)]

TOPIC = r"^[a-z0-9_]{1,40}$"
HOUR_MINUTE = r"^([01][0-9]|2[0-3]):[0-5][0-9]$"
# Aliases and emergency phrases are compared with a patient message, so a longer one could never match.
Phrase = Annotated[PlainText, Field(max_length=MAX_MESSAGE_CHARS)]


class DoctorIn(RequestBody):
    name: ProfileText = Field(min_length=2, max_length=80)
    specialty: ProfileText = Field(min_length=2, max_length=80)


class DoctorPatch(PatchBody):
    name: ProfileText | None = Field(default=None, min_length=2, max_length=80)
    specialty: ProfileText | None = Field(default=None, min_length=2, max_length=80)
    active: bool | None = None


class LeaveDay(RequestBody):
    date: IsoDate
    branch_id: Identifier | None = None  # none: every branch the doctor works at (E01-S04-AC3)


class LeaveIn(LeaveDay):
    reason: PlainText = Field(min_length=1, max_length=200)
    confirm_affected: bool = False


class FaqIn(RequestBody):
    topic: str = Field(pattern=TOPIC, max_length=40)
    aliases: list[Phrase] = Field(default_factory=list, max_length=20)
    answer: PlainText = Field(min_length=1, max_length=2000)


class FaqPatch(PatchBody):
    topic: str | None = Field(default=None, pattern=TOPIC, max_length=40)
    aliases: list[Phrase] | None = Field(default=None, max_length=20)
    answer: PlainText | None = Field(default=None, min_length=1, max_length=2000)


class SettingsPatch(PatchBody):
    clinic_name: PlainText | None = Field(default=None, min_length=2, max_length=120)
    phone: PlainText | None = Field(default=None, min_length=3, max_length=30)
    address: PlainText | None = Field(default=None, min_length=3, max_length=300)
    staff_hours_text: PlainText | None = Field(default=None, min_length=3, max_length=120)
    timezone: PlainText | None = Field(default=None, min_length=3, max_length=64)
    emergency_number: PlainText | None = Field(default=None, min_length=2, max_length=20)
    emergency_phrases: list[Phrase] | None = Field(default=None, max_length=100)
    cutoff_minutes: int | None = Field(default=None, ge=0, le=10080)
    booking_window_days: int | None = Field(default=None, ge=1, le=365)
    max_upcoming_per_patient: int | None = Field(default=None, ge=1, le=20)
    max_per_doctor_per_day: int | None = Field(default=None, ge=1, le=10)
    morning_end: ClockTime | None = None
    afternoon_end: ClockTime | None = None

    @field_validator("emergency_phrases")
    @classmethod
    def _phrases(cls, value: list[str] | None) -> list[str] | None:
        if value is None:
            return None
        # Judged as the emergency check compares them: a phrase of punctuation only could never match.
        phrases = [phrase for phrase in value if normalise(phrase)]
        if not phrases:  # with no phrase, no message would ever be recognised as an emergency
            raise PydanticKnownError("too_short", {"field_type": "List", "min_length": 1, "actual_length": 0})
        return phrases


class StaffUserIn(RequestBody):
    username: PlainText = Field(min_length=3, max_length=40)
    display_name: PlainText = Field(min_length=1, max_length=80)
    role: Literal["receptionist", "admin"]
    password: str = Field(min_length=12, max_length=256)


class StaffUserPatch(PatchBody):
    display_name: PlainText | None = Field(default=None, min_length=1, max_length=80)
    role: Literal["receptionist", "admin"] | None = None
    active: bool | None = None
    password: str | None = Field(default=None, min_length=12, max_length=256)


@dataclass(frozen=True)
class Items[T]:
    items: list[T]


@dataclass(frozen=True)
class Page[T]:
    items: list[T]
    page: int
    page_size: int
    total: int


class AuditQuery(PageQuery):
    start: IsoDate | None = Field(default=None, alias="from")
    end: IsoDate | None = Field(default=None, alias="to")
    actor_type: Literal["agent", "staff", "system", "patient_button"] | None = None
    action: PlainText | None = Field(default=None, max_length=60)
    patient_id: Identifier | None = None


class WeekQuery(QueryParams):
    week_start: IsoDate


@dataclass(frozen=True)
class FaqOut:
    id: UUID
    topic: str
    aliases: list[str]
    answer: str
    updated_at: dt.datetime
    # Revision 0038: approved (served) or pending (new, not served); a change waiting for a second person.
    status: str = "approved"
    pending_change: dict[str, Any] | None = None


def _faq(entry: ClinicInfo) -> FaqOut:
    return FaqOut(
        entry.id,
        entry.topic,
        list(entry.aliases),
        entry.answer,
        entry.updated_at,
        entry.status,
        entry.pending_change,
    )


@router.post("/doctors", status_code=201)
@endpoint(auth="staff", entitlement=None, idempotency="key", rate_limit="W")
async def create_doctor(body: DoctorIn, principal: DoctorManager, api: Api) -> DoctorOut:
    return await api.admin.create_doctor(principal, body.name, body.specialty)


@router.patch("/doctors/{doctor_id}")
@endpoint(auth="staff", entitlement=None, idempotency="natural", rate_limit="W")
async def update_doctor(doctor_id: UUID, body: DoctorPatch, principal: DoctorManager, api: Api) -> DoctorOut:
    return await api.admin.update_doctor(principal, doctor_id, body.model_dump(exclude_unset=True))


@router.get("/doctors/{doctor_id}/leaves")
@endpoint(auth="staff", entitlement=None, idempotency="none", rate_limit="R")
async def list_leaves(doctor_id: UUID, principal: DoctorManager, api: Api) -> Items[dict[str, Any]]:
    return Items(await api.admin.leaves(principal, doctor_id))


@router.post("/doctors/{doctor_id}/leaves/preview")
@endpoint(auth="staff", entitlement=None, idempotency="none", rate_limit="W")
async def preview_leave(
    doctor_id: UUID, body: LeaveDay, principal: RosterManager, api: Api
) -> dict[str, list[AppointmentOut]]:
    return {"affected": await api.admin.preview_leave(principal, doctor_id, body.date, body.branch_id)}


@router.post("/doctors/{doctor_id}/leaves", status_code=201)
@endpoint(auth="staff", entitlement=None, idempotency="key", rate_limit="W")
async def create_leave(doctor_id: UUID, body: LeaveIn, principal: RosterManager, api: Api) -> dict[str, Any]:
    leave, cancelled = await api.admin.create_leave(
        principal, doctor_id, body.date, body.reason, body.confirm_affected, body.branch_id
    )
    return {"leave": leave, "cancelled": cancelled}


@router.delete("/doctors/{doctor_id}/leaves/{leave_id}", status_code=204)
@endpoint(auth="staff", entitlement=None, idempotency="natural", rate_limit="W")
async def delete_leave(doctor_id: UUID, leave_id: UUID, principal: RosterManager, api: Api) -> Response:
    await api.admin.delete_leave(principal, doctor_id, leave_id)
    return Response(status_code=204)


@router.get("/faq")
@endpoint(auth="staff", entitlement=None, idempotency="none", rate_limit="R")
async def list_faq(principal: AnswerManager, api: Api, query: Annotated[PageQuery, Query()]) -> Page[FaqOut]:
    entries, total = await api.admin.faq(principal, query.page, query.page_size)
    return Page([_faq(e) for e in entries], query.page, query.page_size, total)


@router.post("/faq", status_code=201)
@endpoint(auth="staff", entitlement=None, idempotency="key", rate_limit="W")
async def create_faq(body: FaqIn, principal: AnswerManager, api: Api) -> FaqOut:
    return _faq(await api.admin.save_faq(principal, None, body.model_dump()))


@router.patch("/faq/{entry_id}")
@endpoint(auth="staff", entitlement=None, idempotency="natural", rate_limit="W")
async def update_faq(entry_id: UUID, body: FaqPatch, principal: AnswerManager, api: Api) -> FaqOut:
    return _faq(await api.admin.save_faq(principal, entry_id, body.model_dump(exclude_unset=True)))


@router.delete("/faq/{entry_id}", status_code=204)
@endpoint(auth="staff", entitlement=None, idempotency="natural", rate_limit="W")
async def delete_faq(entry_id: UUID, principal: AnswerManager, api: Api) -> Response:
    await api.admin.delete_faq(principal, entry_id)
    return Response(status_code=204)


@router.get("/settings")
@endpoint(auth="staff", entitlement=None, idempotency="none", rate_limit="R")
async def get_settings(principal: SettingsReader, api: Api) -> dict[str, Any]:
    return await api.admin.get_settings(principal)


@router.patch("/settings")
@endpoint(auth="staff", entitlement=None, idempotency="natural", rate_limit="W")
async def patch_settings(body: SettingsPatch, principal: SettingsWriter, api: Api) -> dict[str, Any]:
    return await api.admin.update_settings(principal, body.model_dump(exclude_unset=True))


@router.get("/audit")
@endpoint(auth="staff", entitlement=None, idempotency="none", rate_limit="R")
async def audit(
    principal: AuditReader, api: Api, query: Annotated[AuditQuery, Query()]
) -> Page[dict[str, Any]]:
    filters = query.model_dump(by_alias=True, exclude={"page", "page_size"})
    items, total = await api.admin.audit(principal, filters, query.page, query.page_size)
    return Page(items, query.page, query.page_size, total)


@router.get("/metrics/weekly")
@endpoint(auth="staff", entitlement=None, idempotency="none", rate_limit="R")
async def weekly_metrics(
    principal: AnalyticsReader, api: Api, query: Annotated[WeekQuery, Query()]
) -> dict[str, Any]:
    return await api.admin.weekly_metrics(principal, query.week_start)


@router.get("/staff-users")
@endpoint(auth="staff", entitlement=None, idempotency="none", rate_limit="R")
async def list_staff_users(
    principal: StaffReader, api: Api, query: Annotated[PageQuery, Query()]
) -> Page[StaffUserOut]:
    users, total = await api.admin.staff_users(principal, query.page, query.page_size)
    return Page(users, query.page, query.page_size, total)


@router.post("/staff-users", status_code=201)
@endpoint(auth="staff", entitlement=None, idempotency="key", rate_limit="M")
async def create_staff_user(body: StaffUserIn, principal: StaffManager, api: Api) -> StaffUserOut:
    return await api.admin.create_staff_user(
        principal, body.username, body.display_name, body.role, body.password
    )


@router.patch("/staff-users/{user_id}")
@endpoint(auth="staff", entitlement=None, idempotency="natural", rate_limit="M")
async def update_staff_user(
    user_id: UUID, body: StaffUserPatch, principal: StaffManager, api: Api
) -> StaffUserOut:
    return await api.admin.update_staff_user(principal, user_id, body.model_dump(exclude_unset=True))


@router.post("/staff-users/{user_id}/unlock")
@endpoint(auth="staff", entitlement=None, idempotency="state", rate_limit="M")
async def unlock_staff_user(user_id: UUID, principal: StaffManager, api: Api) -> StaffUserOut:
    return await api.admin.unlock_staff_user(principal, user_id)
