"""`/api/v1/tenant/settings` and `/api/v1/branches/{branch_id}/settings` (backend LLD 7.3; P2-S06-T03,
E03-S10-T02, E09-S08-T02). Phase 1's `/api/v1/settings` stays as it was for the current dashboard."""

from dataclasses import dataclass
from datetime import datetime
from typing import Annotated, Any, Final, Literal
from uuid import UUID

from fastapi import APIRouter, Request, Response
from pydantic import Field, field_validator
from pydantic_core import PydanticCustomError, PydanticKnownError

from clinic.agent.guardrails import normalise
from clinic.api.deps import Api
from clinic.domain.messages import MAX_MESSAGE_CHARS
from clinic.identity.api.deps import requires
from clinic.identity.app.access import StaffPrincipal
from clinic.identity.domain.permissions import Permission
from clinic.platform.app.tenant_settings import SettingsPage
from clinic.platform.domain.settings import (
    BRANCH_KEYS,
    CHANNELS,
    ESCALATION_MINUTES,
    INTERLEAVE_RATIO,
    LABEL_PREFIX,
    LOCALES,
    LOCALES_IN_EVERY_PLAN,
    PROFILE_FIELDS,
    REQUIRED_PROFILE_FIELDS,
    TRAVEL_BUFFER_MINUTES,
)
from clinic.shared.api.client import origin_of
from clinic.shared.api.concurrency import ExpectedVersion, etag
from clinic.shared.api.endpoint import endpoint
from clinic.shared.api.routing import StrictRoute
from clinic.shared.api.schemas import ClockTime, Identifier, PatchBody, PlainText, RequestBody

router = APIRouter(tags=["settings"], route_class=StrictRoute)

# Route-level checks answer 403 before any data is read; the service still checks each place.
SettingsReader = Annotated[StaffPrincipal, requires(Permission.SETTINGS_READ)]
SettingsWriter = Annotated[StaffPrincipal, requires(Permission.SETTINGS_WRITE)]

Language = Literal["en", "hi", "bn", "gu", "kn", "ml", "mr", "or", "pa", "ta", "te"]
ProfileField = Literal[
    "photo",
    "qualifications",
    "specialty",
    "department",
    "languages",
    "consult_modes",
    "bio",
    "fee",
    "hpr_id",
    "registration_council",
    "registration_number",
]
Phrase = Annotated[PlainText, Field(min_length=1, max_length=MAX_MESSAGE_CHARS)]
Cutoff = Annotated[int, Field(ge=0, le=1440)]
Window = Annotated[int, Field(ge=1, le=365)]
Escalation = Annotated[int, Field(ge=ESCALATION_MINUTES[0], le=ESCALATION_MINUTES[1])]
TravelBuffer = Annotated[int, Field(ge=TRAVEL_BUFFER_MINUTES[0], le=TRAVEL_BUFFER_MINUTES[1])]
Interleave = Annotated[int, Field(ge=INTERLEAVE_RATIO[0], le=INTERLEAVE_RATIO[1])]


def _phrases(value: list[str] | None) -> list[str] | None:
    """Judged as the emergency check compares them: with no usable phrase no message could match."""
    if value is None:
        return None
    phrases = [phrase for phrase in value if normalise(phrase)]
    if not phrases:
        raise PydanticKnownError("too_short", {"field_type": "List", "min_length": 1, "actual_length": 0})
    return phrases


def _distinct(value: list[str] | None) -> list[str] | None:
    if value is not None and len(set(value)) != len(value):
        raise PydanticCustomError("duplicate", "Each entry may appear once.")
    return value


class TenantChannelsPatch(PatchBody):
    whatsapp: bool | None = None
    sms: bool | None = None
    email: bool | None = None
    telegram: bool | None = None
    web_chat: bool | None = None


class ProfilesPatch(PatchBody):
    visible_fields: list[ProfileField] | None = Field(default=None, max_length=len(PROFILE_FIELDS))

    @field_validator("visible_fields")
    @classmethod
    def _unique(cls, value: list[str] | None) -> list[str] | None:
        return _distinct(value)


class QueuePatch(PatchBody):
    token_prefix: str | None = Field(default=None, pattern=LABEL_PREFIX, max_length=4)
    interleave_ratio: Interleave | None = None


class CarePatch(PatchBody):
    signature_tier: Literal["image_signature", "dsc", "esign"] | None = None
    delivery_mode: Literal["otp_link", "pdf"] | None = None


class BranchCarePatch(RequestBody):
    """Null returns the value to the hospital's."""

    signature_tier: Literal["image_signature", "dsc", "esign"] | None = None
    delivery_mode: Literal["otp_link", "pdf"] | None = None


class TenantSettingsPatch(PatchBody):
    clinic_name: PlainText | None = Field(default=None, min_length=2, max_length=120)
    phone: PlainText | None = Field(default=None, min_length=3, max_length=30)
    address: PlainText | None = Field(default=None, min_length=3, max_length=300)
    timezone: PlainText | None = Field(default=None, min_length=3, max_length=64)
    staff_hours_text: PlainText | None = Field(default=None, min_length=3, max_length=120)
    emergency_casualty_number: PlainText | None = Field(default=None, min_length=2, max_length=20)
    emergency_phrases: list[Phrase] | None = Field(default=None, max_length=100)
    emergency_escalation_minutes: Escalation | None = None
    cutoff_minutes: Cutoff | None = None
    booking_window_days: Window | None = None
    max_upcoming_per_patient: int | None = Field(default=None, ge=1, le=20)
    max_per_doctor_per_day: int | None = Field(default=None, ge=1, le=10)
    morning_end: ClockTime | None = None
    afternoon_end: ClockTime | None = None
    default_language: Language | None = None
    enabled_languages: list[Language] | None = Field(default=None, min_length=1, max_length=len(LOCALES))
    channels: TenantChannelsPatch | None = None
    profiles: ProfilesPatch | None = None
    queue: QueuePatch | None = None
    care: CarePatch | None = None
    roster_travel_buffer_minutes: TravelBuffer | None = None
    share_patient_record_across_branches: bool | None = None
    handoff_central_queue_id: Identifier | None = None  # E01-S06-AC2: null means no central queue
    confirm_fallback: bool | None = None  # E03-S10-AC3: the admin saw the queued-message count

    @field_validator("emergency_phrases")
    @classmethod
    def _usable(cls, value: list[str] | None) -> list[str] | None:
        return _phrases(value)

    @field_validator("enabled_languages")
    @classmethod
    def _unique(cls, value: list[str] | None) -> list[str] | None:
        return _distinct(value)


class BranchChannelsPatch(RequestBody):
    """Null removes the branch's own value."""

    whatsapp: bool | None = None
    sms: bool | None = None
    email: bool | None = None
    telegram: bool | None = None
    web_chat: bool | None = None


class BranchSettingsPatch(RequestBody):
    """Overrides of one branch. A field set to null returns to the hospital's value ('Reset to hospital
    default'); a field left out keeps what the branch has."""

    staff_hours_text: PlainText | None = Field(default=None, min_length=3, max_length=120)
    emergency_casualty_number: PlainText | None = Field(default=None, min_length=2, max_length=20)
    emergency_phrases: list[Phrase] | None = Field(default=None, max_length=100)
    emergency_escalation_minutes: Escalation | None = None
    cutoff_minutes: Cutoff | None = None
    booking_window_days: Window | None = None
    max_upcoming_per_patient: int | None = Field(default=None, ge=1, le=20)
    max_per_doctor_per_day: int | None = Field(default=None, ge=1, le=10)
    default_language: Language | None = None
    channels: BranchChannelsPatch | None = None
    queue: QueuePatch | None = None
    care: BranchCarePatch | None = None
    # E15-S07, E17-S07: a staff account with a doctor link; null clears it.
    alerts_on_call_doctor_staff_user_id: Identifier | None = None
    confirm_fallback: bool | None = None

    @field_validator("emergency_phrases")
    @classmethod
    def _usable(cls, value: list[str] | None) -> list[str] | None:
        return _phrases(value)


@dataclass(frozen=True)
class SettingOut:
    value: Any
    source: Literal["tenant", "branch"]
    tenant_value: Any


@dataclass(frozen=True)
class SettingsOut:
    version: int
    branch_id: UUID | None
    updated_at: datetime | None
    settings: dict[str, SettingOut]
    branch_keys: list[str]
    channels: list[str]
    languages: list[str]
    languages_in_every_plan: list[str]
    profile_fields: list[str]
    required_profile_fields: list[str]


_RENAMED = {
    "emergency_casualty_number": "emergency.casualty_number",
    "emergency_escalation_minutes": "emergency.escalation_minutes",
    "roster_travel_buffer_minutes": "roster.travel_buffer_minutes",
    "handoff_central_queue_id": "handoff.central_queue_id",
    "alerts_on_call_doctor_staff_user_id": "alerts.on_call_doctor_staff_user_id",
}


_NESTED: Final = (
    TenantChannelsPatch, BranchChannelsPatch, ProfilesPatch, QueuePatch, CarePatch, BranchCarePatch,
)  # fmt: skip


def changes_of(body: TenantSettingsPatch | BranchSettingsPatch) -> dict[str, object]:
    """The settings keys the body names, nested objects flattened to dotted keys; None means reset."""
    changes: dict[str, object] = {}
    for name in body.model_fields_set - {"confirm_fallback"}:
        value = getattr(body, name)
        if isinstance(value, _NESTED):
            for inner in value.model_fields_set:
                changes[f"{name}.{inner}"] = getattr(value, inner)
        elif name == "channels":  # null on a branch: every channel back to the hospital's value
            changes.update({f"channels.{channel}": None for channel in CHANNELS})
        elif name == "care":  # null on a branch: both document settings back to the hospital's values
            changes.update({f"care.{inner}": None for inner in BranchCarePatch.model_fields})
        elif value is None:
            changes[_RENAMED.get(name, name)] = None
        else:  # the settings document is JSON: an id is kept as text
            changes[_RENAMED.get(name, name)] = str(value) if isinstance(value, UUID) else value
    return changes


def settings_out(page: SettingsPage) -> SettingsOut:
    return SettingsOut(
        version=page.version,
        branch_id=page.branch_id,
        updated_at=page.updated_at,
        settings={
            name: SettingOut(each.value, each.source, each.tenant_value) for name, each in page.values.items()
        },
        branch_keys=list(BRANCH_KEYS),
        channels=list(CHANNELS),
        languages=list(LOCALES),
        languages_in_every_plan=sorted(LOCALES_IN_EVERY_PLAN),
        profile_fields=list(PROFILE_FIELDS),
        required_profile_fields=sorted(REQUIRED_PROFILE_FIELDS),
    )


@router.get("/tenant/settings")
@endpoint(auth="staff", entitlement=None, idempotency="none", rate_limit="R")
async def get_tenant_settings(principal: SettingsReader, api: Api, response: Response) -> SettingsOut:
    page = await api.tenant_settings.tenant(principal)
    response.headers["ETag"] = etag(page.version)
    return settings_out(page)


@router.patch("/tenant/settings")
@endpoint(auth="staff", entitlement=None, idempotency="natural", rate_limit="W")
async def patch_tenant_settings(
    body: TenantSettingsPatch,
    version: ExpectedVersion,
    request: Request,
    response: Response,
    principal: SettingsWriter,
    api: Api,
) -> SettingsOut:
    page = await api.tenant_settings.update_tenant(
        principal,
        version,
        changes_of(body),
        origin_of(request),
        confirm_fallback=bool(body.confirm_fallback),
    )
    response.headers["ETag"] = etag(page.version)
    return settings_out(page)


@router.get("/branches/{branch_id}/settings")
@endpoint(auth="staff", entitlement=None, idempotency="none", rate_limit="R")
async def get_branch_settings(
    branch_id: UUID, request: Request, response: Response, principal: SettingsReader, api: Api
) -> SettingsOut:
    page = await api.tenant_settings.branch(principal, branch_id, origin_of(request))
    response.headers["ETag"] = etag(page.version)
    return settings_out(page)


@router.patch("/branches/{branch_id}/settings")
@endpoint(auth="staff", entitlement=None, idempotency="natural", rate_limit="W")
async def patch_branch_settings(
    branch_id: UUID,
    body: BranchSettingsPatch,
    version: ExpectedVersion,
    request: Request,
    response: Response,
    principal: SettingsWriter,
    api: Api,
) -> SettingsOut:
    page = await api.tenant_settings.update_branch(
        principal,
        branch_id,
        version,
        changes_of(body),
        origin_of(request),
        confirm_fallback=bool(body.confirm_fallback),
    )
    response.headers["ETag"] = etag(page.version)
    return settings_out(page)
