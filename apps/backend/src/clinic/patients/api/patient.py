"""The family of the signed-in account holder in the patient app (E06-S02, E06-S08; backend LLD 7.4). Rate
class P."""

from dataclasses import dataclass
from datetime import datetime
from typing import Literal, Self
from uuid import UUID

from fastapi import APIRouter, Request, Response
from pydantic import Field, model_validator
from pydantic_core import PydanticCustomError

from clinic.identity.api.patient import (
    MAX_PHONE_LENGTH,
    ChallengeOut,
    PatientSession,
    challenge_out,
    client_of,
    phone_number,
    rate_class,
)
from clinic.identity.domain.patient_otp import CODE_DIGITS
from clinic.patients.api.deps import Patients
from clinic.patients.api.schemas import (
    ConsentTextOut,
    EditedOut,
    FamilyOut,
    Locale,
    MemberBody,
    MemberOut,
    PersonPatch,
    ReviewOut,
    family_out,
    member_out,
)
from clinic.patients.app.claims import ClaimRequest, OpenClaim, Role
from clinic.patients.app.family_edits import MemberEdit
from clinic.patients.domain.family import NAME_MAX
from clinic.platform.api.patient import Tenant
from clinic.shared.api.endpoint import endpoint
from clinic.shared.api.idempotency import REPLAYED_HEADER, IdempotencyKeyHeader
from clinic.shared.api.routing import StrictRoute
from clinic.shared.api.schemas import Identifier, IsoDate, PlainText, RequestBody
from clinic.shared.tenancy import current_tenant

router = APIRouter(route_class=StrictRoute, tags=["family"])


@router.get("/family", openapi_extra=rate_class("P"))
@endpoint(auth="patient", entitlement=None, idempotency="none", rate_limit="P")
async def get_family(query: Locale, principal: PatientSession, patients: Patients) -> FamilyOut:
    family = await patients.family.family(
        principal.account_holder_id, query.locale or current_tenant().locale
    )
    return family_out(family)


@router.post("/family", status_code=201, openapi_extra=rate_class("P"))
@endpoint(auth="patient", entitlement=None, idempotency="key", rate_limit="P")
async def add_member(
    body: MemberBody,
    key: IdempotencyKeyHeader,
    request: Request,
    response: Response,
    principal: PatientSession,
    patients: Patients,
) -> MemberOut:
    added = await patients.family.add_for_patient(
        principal.account_holder_id, body.member(), client_of(request), idempotency_key=key
    )
    if added.replayed:
        response.headers[REPLAYED_HEADER] = "true"
    return member_out(added.member)


class MemberPatch(PersonPatch):
    """A new date of birth is saved twice: first without a code, which sends one to the holder's number, then
    with it (E06-S08-AC3)."""

    challenge_id: Identifier | None = None
    code: str | None = Field(default=None, max_length=CODE_DIGITS, pattern=rf"^[0-9]{{{CODE_DIGITS}}}$")

    @model_validator(mode="after")
    def _code_with_its_challenge(self) -> Self:
        if (self.challenge_id is None) != (self.code is None):
            raise PydanticCustomError("code_required", "Send the code together with its challenge.")
        return self


@router.patch("/family/{person_id}", openapi_extra=rate_class("P"))
@endpoint(auth="patient", entitlement=None, idempotency="natural", rate_limit="P")
async def edit_member(
    person_id: Identifier, body: MemberPatch, request: Request, principal: PatientSession, patients: Patients
) -> EditedOut:
    edited = await patients.edits.edit_for_patient(
        principal.account_holder_id,
        person_id,
        MemberEdit(body.full_name, body.sex, body.date_of_birth, body.challenge_id, body.code),
        client_of(request),
    )
    return EditedOut(
        member_out(edited.member, waiting=edited.waiting),
        None if edited.code_sent is None else challenge_out(edited.code_sent),
        None if edited.review is None else ReviewOut(edited.review.request_id, edited.review.date_of_birth),
    )


@router.delete("/family/{link_id}", status_code=204, openapi_extra=rate_class("P"))
@endpoint(auth="patient", entitlement=None, idempotency="natural", rate_limit="P")
async def remove_member(
    link_id: Identifier, request: Request, principal: PatientSession, patients: Patients
) -> Response:
    await patients.edits.remove_for_patient(principal.account_holder_id, link_id, client_of(request))
    return Response(status_code=204)


class ClaimStartBody(RequestBody):
    phone: PlainText = Field(min_length=10, max_length=MAX_PHONE_LENGTH)
    channel: Literal["whatsapp", "sms"] = "whatsapp"


class ClaimVerifyBody(RequestBody):
    phone: PlainText = Field(min_length=10, max_length=MAX_PHONE_LENGTH)
    code: str = Field(max_length=CODE_DIGITS, pattern=rf"^[0-9]{{{CODE_DIGITS}}}$")
    full_name: PlainText = Field(min_length=1, max_length=NAME_MAX * 2)
    date_of_birth: IsoDate
    notice_version_id: Identifier
    # What the former caregiver keeps (E06-S05-AC2, E06-S06-AC4); nothing unless the claimant says so.
    share_history: bool = False
    caregiver_reminders: bool = False


@dataclass(frozen=True)
class ClaimOut:
    """An open claim. Its person is named to a caregiver only: the claimant gets nothing of the record until
    the dispute window ends (D-92)."""

    claim_id: UUID
    role: Role
    status: str
    completes_at: datetime
    person_id: UUID | None
    person_name: str | None
    time_zone: str
    objected: bool  # to a caregiver: a caregiver objected already, so the desk decides it


@dataclass(frozen=True)
class ClaimsOut:
    claims: list[ClaimOut]


def claim_out(claim: OpenClaim) -> ClaimOut:
    return ClaimOut(
        claim.claim_id,
        claim.role,
        claim.status,
        claim.completes_at,
        claim.person_id,
        claim.person_name,
        claim.time_zone,
        claim.objected,
    )


@dataclass(frozen=True)
class ClaimStartedOut:
    challenge: ChallengeOut
    # What the claimant agrees to by claiming; null until the hospital publishes it (verify then refuses).
    consent_text: ConsentTextOut | None


@router.post("/family/claims", status_code=201, openapi_extra=rate_class("O"))
@endpoint(auth="public", entitlement=None, idempotency="none", rate_limit="O")
async def start_claim(
    body: ClaimStartBody, query: Locale, request: Request, tenant: Tenant, patients: Patients
) -> ClaimStartedOut:
    """A code to the claimant's own number; the same answer whether or not a record matches (E06-S06)."""
    sent, notice = await patients.claims.start(
        phone_number(body.phone),
        client_of(request),
        locale=query.locale or tenant.default_locale,
        first=body.channel,
    )
    text = None
    if notice is not None:
        text = ConsentTextOut(
            notice.notice_version_id, notice.kind, notice.locale, notice.version_no, notice.body_text
        )
    return ClaimStartedOut(challenge_out(sent), text)


@router.get("/family/claims", openapi_extra=rate_class("P"))
@endpoint(auth="patient", entitlement=None, idempotency="none", rate_limit="P")
async def list_claims(principal: PatientSession, patients: Patients) -> ClaimsOut:
    """The open claims this number made, and those on persons of its family."""
    return ClaimsOut([claim_out(claim) for claim in await patients.claims.mine(principal.account_holder_id)])


@router.post("/family/claims/{claim_id}/verify", openapi_extra=rate_class("O"))
@endpoint(auth="public", entitlement=None, idempotency="none", rate_limit="O")
async def verify_claim(
    claim_id: Identifier, body: ClaimVerifyBody, request: Request, tenant: Tenant, patients: Patients
) -> ClaimOut:
    """The code, then the exact full name and date of birth; a match opens the claim for the dispute window.
    A replay finds the code used up (OTP_EXPIRED), so the claim opens once without an Idempotency-Key."""
    opened = await patients.claims.verify(
        ClaimRequest(
            claim_id,
            body.code,
            phone_number(body.phone),
            body.full_name,
            body.date_of_birth,
            body.notice_version_id,
            body.share_history,
            body.caregiver_reminders,
        ),
        client_of(request),
    )
    return claim_out(opened)


@router.post("/family/claims/{claim_id}/cancel", status_code=204, openapi_extra=rate_class("P"))
@endpoint(auth="patient", entitlement=None, idempotency="state", rate_limit="P")
async def cancel_claim(
    claim_id: Identifier, request: Request, principal: PatientSession, patients: Patients
) -> Response:
    """The claimant withdraws their open claim; the caregivers keep everything."""
    await patients.claims.cancel(principal.account_holder_id, claim_id, client_of(request))
    return Response(status_code=204)


@router.post("/family/claims/{claim_id}/dispute", openapi_extra=rate_class("P"))
@endpoint(auth="patient", entitlement=None, idempotency="state", rate_limit="P")
async def dispute_claim(
    claim_id: Identifier, request: Request, principal: PatientSession, patients: Patients
) -> ClaimOut:
    """A caregiver of the person stops the claim until the front desk decides."""
    return claim_out(await patients.claims.dispute(principal.account_holder_id, claim_id, client_of(request)))
