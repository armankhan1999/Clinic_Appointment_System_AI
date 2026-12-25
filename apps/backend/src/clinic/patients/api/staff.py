"""Family links at the desk and the hospital's family settings (E06-S02, E06-S10; backend LLD 7.3).

Rate classes (backend LLD 7.2): R for reads, M for writes, declared per route for P2-S08-T02.
"""

from dataclasses import dataclass
from datetime import UTC, date, datetime
from typing import Annotated, Literal, Self
from uuid import UUID

from fastapi import APIRouter, Query, Request, Response
from pydantic import Field, model_validator
from pydantic_core import PydanticCustomError

from clinic.api.deps import Staff
from clinic.identity.api.patient import ChallengeOut, challenge_out, client_of, rate_class
from clinic.identity.domain.patient_otp import CODE_DIGITS
from clinic.patients.api.deps import Patients
from clinic.patients.api.schemas import (
    FamilyOut,
    Locale,
    MemberBody,
    MemberOut,
    PersonPatch,
    RelationshipBody,
    family_out,
    member_out,
)
from clinic.patients.app.change_requests import ChangeItem
from clinic.patients.app.claim_review import ClaimItem
from clinic.patients.app.family import DeskConsent
from clinic.patients.app.family_edits import MemberEdit
from clinic.patients.app.family_settings import FamilySettingsView
from clinic.patients.domain.family import RelationshipChange
from clinic.shared.api.concurrency import ExpectedVersion, etag
from clinic.shared.api.endpoint import endpoint
from clinic.shared.api.idempotency import REPLAYED_HEADER, IdempotencyKeyHeader
from clinic.shared.api.pagination import CursorQuery
from clinic.shared.api.routing import StrictRoute
from clinic.shared.api.schemas import Identifier, IsoDate, PatchBody, PlainText, QueryParams, RequestBody
from clinic.shared.tenancy import current_tenant

router = APIRouter(route_class=StrictRoute, tags=["family"])


@router.get("/account-holders/{holder_id}/persons", openapi_extra=rate_class("R"))
@endpoint(auth="staff", entitlement=None, idempotency="none", rate_limit="R")
async def get_persons(
    holder_id: Identifier, query: Locale, request: Request, principal: Staff, patients: Patients
) -> FamilyOut:
    locale = query.locale or current_tenant().locale
    family = await patients.family.family_for_staff(principal, holder_id, locale, client_of(request))
    return family_out(family)


class DeskMemberBody(MemberBody):
    """At the counter the holder consents by a code to their number or aloud to the staff member, who
    records it (E06-S09-AC2)."""

    consent_method: Literal["verbal", "otp"]
    verbal_consent_recorded: bool | None = None
    challenge_id: Identifier | None = None
    code: str | None = Field(default=None, max_length=CODE_DIGITS, pattern=rf"^[0-9]{{{CODE_DIGITS}}}$")

    @model_validator(mode="after")
    def _evidence(self) -> Self:
        if self.consent_method == "verbal" and self.verbal_consent_recorded is not True:
            raise PydanticCustomError("verbal_consent_required", "Confirm that the holder agreed aloud.")
        if self.consent_method == "otp" and (self.challenge_id is None or self.code is None):
            raise PydanticCustomError("code_required", "Enter the code sent to the holder's number.")
        return self

    def consent(self) -> DeskConsent:
        if self.consent_method == "verbal":
            return DeskConsent("verbal")
        return DeskConsent("otp", self.challenge_id, self.code)


@router.post("/account-holders/{holder_id}/consent-codes", status_code=201, openapi_extra=rate_class("O"))
@endpoint(auth="staff", entitlement=None, idempotency="none", rate_limit="O")
async def send_consent_code(
    holder_id: Identifier, request: Request, principal: Staff, patients: Patients
) -> ChallengeOut:
    sent = await patients.family.send_consent_code(principal, holder_id, client_of(request))
    return challenge_out(sent)


@router.post("/account-holders/{holder_id}/persons", status_code=201, openapi_extra=rate_class("M"))
@endpoint(auth="staff", entitlement=None, idempotency="key", rate_limit="M")
async def add_person(
    holder_id: Identifier,
    body: DeskMemberBody,
    key: IdempotencyKeyHeader,
    request: Request,
    response: Response,
    principal: Staff,
    patients: Patients,
) -> MemberOut:
    added = await patients.family.add_for_staff(
        principal, holder_id, body.member(), body.consent(), client_of(request), idempotency_key=key
    )
    if added.replayed:
        response.headers[REPLAYED_HEADER] = "true"
    return member_out(added.member)


class MobileSearch(RequestBody):
    """The number travels in the body only, never in a URL (E06-S09-T02)."""

    mobile: PlainText = Field(max_length=20)
    # The branch the person is being booked at: only its record group is searched (E01-S07-AC5).
    branch_id: Identifier | None = None


@dataclass(frozen=True)
class FoundFamilyOut:
    account_holder_id: UUID
    phone_last4: str
    status: str
    members: list[MemberOut]


@dataclass(frozen=True)
class FoundPersonOut:
    person_id: UUID
    full_name: str
    date_of_birth: date | None


@dataclass(frozen=True)
class SearchOut:
    families: list[FoundFamilyOut]
    unlinked: list[FoundPersonOut]
    records_not_shared: bool


@router.post("/persons/search", openapi_extra=rate_class("R"))
@endpoint(auth="staff", entitlement=None, idempotency="none", rate_limit="R")
async def search_persons(
    body: MobileSearch, request: Request, principal: Staff, patients: Patients
) -> SearchOut:
    found = await patients.directory.search_by_mobile(
        principal, body.mobile, client_of(request), branch_id=body.branch_id
    )
    return SearchOut(
        [
            FoundFamilyOut(f.account_holder_id, f.phone_last4, f.status, [member_out(m) for m in f.members])
            for f in found.families
        ],
        [FoundPersonOut(p.person_id, p.full_name, p.date_of_birth) for p in found.unlinked],
        found.records_not_shared,
    )


@dataclass(frozen=True)
class PersonAppointmentOut:
    """With `full` false only branch, date and department are given (E01-S07-AC3)."""

    branch_id: UUID
    branch_name: str
    date: date
    department_name: str | None
    full: bool
    appointment_id: UUID | None
    ref: str | None
    start_time: datetime | None
    status: str | None
    doctor_name: str | None
    consult_mode: str | None


@dataclass(frozen=True)
class PersonOut:
    person_id: UUID
    full_name: str
    date_of_birth: date | None
    sex: str | None
    phone_last4: str | None
    preferred_locale: str | None
    appointments: list[PersonAppointmentOut]
    next_before: date | None


class PersonQuery(QueryParams):
    before: IsoDate | None = None  # the `next_before` of the newer page: a day, never a time


@router.get("/persons/{person_id}", openapi_extra=rate_class("R"))
@endpoint(auth="staff", entitlement=None, idempotency="none", rate_limit="R")
async def get_person(
    person_id: UUID,
    request: Request,
    response: Response,
    principal: Staff,
    patients: Patients,
    query: Annotated[PersonQuery, Query()],
) -> PersonOut:
    view = await patients.record.view(principal, person_id, client_of(request), before=query.before)
    response.headers["ETag"] = etag(view.version)
    return PersonOut(
        view.person_id,
        view.full_name,
        view.date_of_birth,
        view.sex,
        view.phone_last4,
        view.preferred_locale,
        [
            PersonAppointmentOut(
                a.branch_id,
                a.branch_name,
                a.on,
                a.department_name,
                a.full,
                a.appointment_id,
                a.ref,
                a.start_time,
                a.status,
                a.doctor_name,
                a.consult_mode,
            )
            for a in view.appointments
        ],
        view.next_before,
    )


@dataclass(frozen=True)
class PersonDetailsOut:
    person_id: UUID
    full_name: str | None
    date_of_birth: date | None
    sex: str | None


@router.patch("/persons/{person_id}", openapi_extra=rate_class("M"))
@endpoint(auth="staff", entitlement=None, idempotency="natural", rate_limit="M")
async def correct_person(
    person_id: Identifier,
    body: PersonPatch,
    version: ExpectedVersion,
    request: Request,
    response: Response,
    principal: Staff,
    patients: Patients,
) -> PersonDetailsOut:
    """A demographic correction at the desk (E06-S08); the audit row keeps hashes of before and after."""
    details = await patients.edits.correct_person(
        principal,
        person_id,
        MemberEdit(body.full_name, body.sex, body.date_of_birth),
        version,
        client_of(request),
    )
    response.headers["ETag"] = etag(details.version)
    return PersonDetailsOut(details.person_id, details.full_name, details.date_of_birth, details.sex)


@router.delete("/family-links/{link_id}", status_code=204, openapi_extra=rate_class("M"))
@endpoint(auth="staff", entitlement=None, idempotency="natural", rate_limit="M")
async def unlink_person(
    link_id: Identifier, request: Request, principal: Staff, patients: Patients
) -> Response:
    """Ends a link; the person record stays (E06-S08-AC1), and a visit still ahead refuses it (AC2)."""
    await patients.edits.unlink(principal, link_id, client_of(request))
    return Response(status_code=204)


class ChangeRequestQuery(CursorQuery):
    status: Literal["pending"] = "pending"  # the desk's queue; decided requests stay in the audit log


@dataclass(frozen=True)
class ChangeRequestOut:
    change_request_id: UUID
    person_id: UUID
    person_name: str
    field: str
    old_value: date | None  # the stored date when the caregiver asked
    current_value: date | None  # the stored date now
    requested_value: date
    holder_phone_last4: str | None
    requested_at: datetime
    status: str


def _change_out(item: ChangeItem) -> ChangeRequestOut:
    return ChangeRequestOut(
        item.request_id,
        item.person_id,
        item.person_name,
        item.field,
        item.old_value,
        item.current_value,
        item.requested_value,
        item.holder_last4,
        item.requested_at,
        item.status,
    )


@dataclass(frozen=True)
class ChangeRequestPage:
    items: list[ChangeRequestOut]
    next_cursor: str | None
    etags: dict[str, str]  # per request id: the If-Match of its approve or reject


@router.get("/patient-change-requests", openapi_extra=rate_class("R"))
@endpoint(auth="staff", entitlement=None, idempotency="none", rate_limit="R")
async def list_change_requests(
    query: Annotated[ChangeRequestQuery, Query()], principal: Staff, patients: Patients
) -> ChangeRequestPage:
    page = await patients.change_requests.pending(principal, limit=query.limit, cursor=query.cursor)
    return ChangeRequestPage(
        [_change_out(item) for item in page.items],
        page.next_cursor,
        {str(item.request_id): etag(item.version) for item in page.items},
    )


class RejectBody(RequestBody):
    reason: PlainText = Field(min_length=1, max_length=300)


@router.post("/patient-change-requests/{request_id}/approve", openapi_extra=rate_class("M"))
@endpoint(auth="staff", entitlement=None, idempotency="state", rate_limit="M")
async def approve_change(
    request_id: Identifier,
    version: ExpectedVersion,
    request: Request,
    response: Response,
    principal: Staff,
    patients: Patients,
) -> ChangeRequestOut:
    """The stored date of birth changes only now (E06-S08-AC3)."""
    item = await patients.change_requests.decide(
        principal, request_id, "approved", version, client_of(request)
    )
    response.headers["ETag"] = etag(item.version)
    return _change_out(item)


@router.post("/patient-change-requests/{request_id}/reject", openapi_extra=rate_class("M"))
@endpoint(auth="staff", entitlement=None, idempotency="state", rate_limit="M")
async def reject_change(
    request_id: Identifier,
    body: RejectBody,
    version: ExpectedVersion,
    request: Request,
    response: Response,
    principal: Staff,
    patients: Patients,
) -> ChangeRequestOut:
    item = await patients.change_requests.decide(
        principal, request_id, "rejected", version, client_of(request), reason=body.reason
    )
    response.headers["ETag"] = etag(item.version)
    return _change_out(item)


class ClaimReviewQuery(CursorQuery):
    status: Literal["waiting"] = "waiting"  # disputed claims and refused ones not yet reviewed


@dataclass(frozen=True)
class ClaimReviewOut:
    claim_id: UUID
    kind: Literal["dispute", "held", "refused"]
    status: str
    person_id: UUID | None
    person_name: str | None
    claimant_last4: str | None
    disputed_by_last4: str | None
    created_at: datetime
    completes_at: datetime | None
    disputed_at: datetime | None
    # Why a held claim waits for the desk: caregivers_not_told, earlier_dispute or contested.
    hold_reason: str | None


def _claim_out(item: ClaimItem) -> ClaimReviewOut:
    return ClaimReviewOut(
        item.claim_id,
        item.kind,
        item.status,
        item.person_id,
        item.person_name,
        item.claimant_last4,
        item.disputed_by_last4,
        item.created_at,
        item.completes_at,
        item.disputed_at,
        item.hold_reason,
    )


@dataclass(frozen=True)
class ClaimReviewPage:
    items: list[ClaimReviewOut]
    next_cursor: str | None
    etags: dict[str, str]  # per claim id: the If-Match of its uphold or reject


@router.get("/profile-claims", openapi_extra=rate_class("R"))
@endpoint(auth="staff", entitlement=None, idempotency="none", rate_limit="R")
async def list_profile_claims(
    query: Annotated[ClaimReviewQuery, Query()], principal: Staff, patients: Patients
) -> ClaimReviewPage:
    """The front desk's claim review: disputed claims and claims refused after three mismatches (D-92)."""
    page = await patients.claim_review.waiting(principal, limit=query.limit, cursor=query.cursor)
    return ClaimReviewPage(
        [_claim_out(item) for item in page.items],
        page.next_cursor,
        {str(item.claim_id): etag(item.version) for item in page.items},
    )


@router.post("/profile-claims/{claim_id}/uphold", openapi_extra=rate_class("M"))
@endpoint(auth="staff", entitlement=None, idempotency="state", rate_limit="M")
async def uphold_profile_claim(
    claim_id: Identifier,
    version: ExpectedVersion,
    request: Request,
    response: Response,
    principal: Staff,
    patients: Patients,
) -> ClaimReviewOut:
    """The dispute fails and the claim completes now, unless the record changed meanwhile."""
    item = await patients.claim_review.uphold(principal, claim_id, version, client_of(request))
    response.headers["ETag"] = etag(item.version)
    return _claim_out(item)


@router.post("/profile-claims/{claim_id}/reject", openapi_extra=rate_class("M"))
@endpoint(auth="staff", entitlement=None, idempotency="state", rate_limit="M")
async def reject_profile_claim(
    claim_id: Identifier,
    body: RejectBody,
    version: ExpectedVersion,
    request: Request,
    response: Response,
    principal: Staff,
    patients: Patients,
) -> ClaimReviewOut:
    """A disputed claim ends and the caregivers keep everything; a refused claim is marked reviewed."""
    item = await patients.claim_review.reject(
        principal, claim_id, version, client_of(request), reason=body.reason
    )
    response.headers["ETag"] = etag(item.version)
    return _claim_out(item)


class FamilySettingsPatch(PatchBody):
    relationships: list[RelationshipBody] | None = Field(default=None, max_length=7)
    # Wide bounds here: the family rules refuse anything outside 1 to 6 with the reason (E06-S10-AC2).
    max_members: int | None = Field(default=None, ge=0, le=100)


@dataclass(frozen=True)
class RelationshipSettingOut:
    code: str
    offered: bool
    label_en: str | None
    label_hi: str | None


@dataclass(frozen=True)
class FamilySettingsOut:
    relationships: list[RelationshipSettingOut]
    max_members: int
    accounts_over_limit: int


def _settings_out(view: FamilySettingsView, response: Response) -> FamilySettingsOut:
    response.headers["ETag"] = etag(view.version)
    return FamilySettingsOut(
        [
            RelationshipSettingOut(s.code, s.offered, s.label_en, s.label_hi)
            for s in view.policy.relationships
        ],
        view.policy.max_members,
        view.accounts_over_limit,
    )


@router.get("/tenant/settings/family", openapi_extra=rate_class("R"))
@endpoint(auth="staff", entitlement=None, idempotency="none", rate_limit="R")
async def get_family_settings(response: Response, principal: Staff, patients: Patients) -> FamilySettingsOut:
    return _settings_out(await patients.family_settings.read(principal), response)


@router.patch("/tenant/settings/family", openapi_extra=rate_class("M"))
@endpoint(auth="staff", entitlement=None, idempotency="natural", rate_limit="M")
async def patch_family_settings(
    body: FamilySettingsPatch,
    version: ExpectedVersion,
    request: Request,
    response: Response,
    principal: Staff,
    patients: Patients,
) -> FamilySettingsOut:
    changes = None
    if body.relationships is not None:
        changes = [RelationshipChange(r.code, r.offered, r.label_en, r.label_hi) for r in body.relationships]
    view = await patients.family_settings.update(
        principal, version, changes, body.max_members, client_of(request)
    )
    return _settings_out(view, response)


class ConsentReportQuery(QueryParams):
    segment: Literal["children"]


@dataclass(frozen=True)
class ConsentCountOut:
    purpose: str
    branch_id: UUID | None
    branch_name: str | None
    given: int
    withdrawn: int


@dataclass(frozen=True)
class ConsentReportOut:
    segment: Literal["children"]
    rows: list[ConsentCountOut]


@router.get("/compliance/consents/report", openapi_extra=rate_class("R"))
@endpoint(auth="staff", entitlement=None, idempotency="none", rate_limit="R")
async def get_consent_report(
    query: Annotated[ConsentReportQuery, Query()], principal: Staff, patients: Patients
) -> ConsentReportOut:
    """Counts only: no person's name, phone or id (E06-S07-AC4)."""
    rows = await patients.children_consents.report(principal, datetime.now(UTC))
    return ConsentReportOut(
        query.segment,
        [ConsentCountOut(r.purpose, r.branch_id, r.branch_name, r.given, r.withdrawn) for r in rows],
    )
