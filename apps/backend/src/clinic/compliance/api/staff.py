"""The staff API of the privacy settings (E02-S01-T02; backend LLD 7.3 compliance).

Notice wording and retention belong to the DPO (`consent_notices.manage`, `retention.manage`), contacts to
the DPO and the chain admin (`privacy_contacts.manage`); every staff member may read the contacts. Publishing
wording, changing retention and changing the contacts need a fresh sign-in.
"""

from datetime import datetime
from typing import Annotated, Literal
from uuid import UUID

from fastapi import APIRouter, Depends, Query, Request, Response
from pydantic import Field

from clinic.compliance.app.desk_consents import ConsentPage, ConsentView, DeskConsent
from clinic.compliance.app.notices import NoticeView
from clinic.compliance.app.privacy_contacts import Contact, ContactsView
from clinic.compliance.app.retention_policies import PoliciesView, PolicyChange
from clinic.compliance.app.rights import RightsKind, RightsPage, RightsView, StaffChannel
from clinic.compliance.app.rights_decisions import REASON_MAX, Correction, Decision
from clinic.compliance.domain.privacy import ContactRole, RetentionAction, has_invisible
from clinic.compliance.wiring import ComplianceServices
from clinic.identity.api.deps import requires
from clinic.identity.app.access import StaffPrincipal
from clinic.identity.domain.permissions import Permission
from clinic.identity.domain.sign_in import MAX_EMAIL_LENGTH, normalise_email
from clinic.shared.api.client import origin_of
from clinic.shared.api.concurrency import ExpectedVersion, etag
from clinic.shared.api.endpoint import endpoint
from clinic.shared.api.idempotency import REPLAYED_HEADER, IdempotencyKeyHeader
from clinic.shared.api.routing import StrictRoute
from clinic.shared.api.schemas import Instant, IsoDate, PageQuery, PlainText, RequestBody
from clinic.shared.errors import FieldProblem, ValidationProblem
from clinic.shared.ports import ConsentPurpose, NoticeKind

router = APIRouter(tags=["compliance"], route_class=StrictRoute)

NoticeManager = Annotated[StaffPrincipal, requires(Permission.CONSENT_NOTICES_MANAGE)]
RetentionManager = Annotated[StaffPrincipal, requires(Permission.RETENTION_MANAGE)]
ContactsManager = Annotated[StaffPrincipal, requires(Permission.PRIVACY_CONTACTS_MANAGE)]
Staff = Annotated[StaffPrincipal, requires(Permission.TENANT_READ)]
ConsentRecorder = Annotated[StaffPrincipal, requires(Permission.CONSENTS_RECORD)]
ConsentReader = Annotated[StaffPrincipal, requires(Permission.CONSENTS_READ)]
RightsLogger = Annotated[StaffPrincipal, requires(Permission.RIGHTS_REQUESTS_CREATE)]
RightsManager = Annotated[StaffPrincipal, requires(Permission.RIGHTS_REQUESTS_MANAGE)]


def compliance_services(request: Request) -> ComplianceServices:
    services: ComplianceServices = request.app.state.compliance
    return services


Compliance = Annotated[ComplianceServices, Depends(compliance_services)]


class NoticeIn(RequestBody):
    kind: NoticeKind
    locale: Literal["en", "hi"]
    body_text: str = Field(min_length=1, max_length=20_000)


class NoticeOut(RequestBody):
    id: UUID
    kind: str
    locale: str
    version_no: int
    status: str
    body_text: str
    published_at: datetime | None


class NoticesOut(RequestBody):
    notices: list[NoticeOut]


def notice_out(view: NoticeView) -> NoticeOut:
    return NoticeOut(
        id=view.id,
        kind=view.kind,
        locale=view.locale,
        version_no=view.version_no,
        status=view.status,
        body_text=view.body_text,
        published_at=view.published_at,
    )


class PolicyIn(RequestBody):
    data_category: str = Field(max_length=40, pattern=r"^[a-z0-9_]{1,40}$")
    period_days: int = Field(ge=1, le=36_500)
    action: RetentionAction = "delete"


class PoliciesIn(RequestBody):
    policies: list[PolicyIn] = Field(min_length=1, max_length=50)


class PolicyOut(RequestBody):
    data_category: str
    class_code: str
    floor_days: int
    default_days: int | None
    period_days: int | None
    action: str
    status: str


class PoliciesOut(RequestBody):
    policies: list[PolicyOut]


def policies_out(view: PoliciesView) -> PoliciesOut:
    return PoliciesOut(
        policies=[
            PolicyOut(
                data_category=p.data_category,
                class_code=p.class_code,
                floor_days=p.floor_days,
                default_days=p.default_days,
                period_days=p.period_days,
                action=p.action,
                status=p.status,
            )
            for p in view.policies
        ]
    )


class ContactIn(RequestBody):
    name: PlainText = Field(min_length=1, max_length=120)
    email: PlainText = Field(min_length=3, max_length=MAX_EMAIL_LENGTH)
    phone: str | None = Field(default=None, max_length=16, pattern=r"^\+[1-9][0-9]{6,14}$")
    is_public: bool = True


class ContactsIn(RequestBody):
    dpo: ContactIn | None = None
    grievance_officer: ContactIn | None = None
    breach_contact: ContactIn | None = None


class ContactOut(RequestBody):
    role: str
    name: str
    email: str
    phone: str | None
    is_public: bool


class ContactsOut(RequestBody):
    contacts: list[ContactOut]


def contacts_out(view: ContactsView) -> ContactsOut:
    return ContactsOut(
        contacts=[
            ContactOut(role=c.role, name=c.name, email=c.email, phone=c.phone, is_public=c.is_public)
            for c in view.contacts
        ]
    )


def _contacts(body: ContactsIn) -> dict[ContactRole, Contact]:
    given: dict[ContactRole, ContactIn | None] = {
        "dpo": body.dpo,
        "grievance_officer": body.grievance_officer,
        "breach_contact": body.breach_contact,
    }
    found: dict[ContactRole, Contact] = {}
    for role, contact in given.items():
        if contact is None:
            continue
        if has_invisible(contact.name):
            raise ValidationProblem(
                "The name has invisible characters.",
                [FieldProblem(f"/{role}/name", "invisible_characters", "Remove invisible characters.")],
            )
        email = normalise_email(contact.email)
        if email is None:
            raise ValidationProblem(
                "That email address cannot be used.",
                [FieldProblem(f"/{role}/email", "invalid", "Give a work email address.")],
            )
        found[role] = Contact(role, contact.name, email, contact.phone, contact.is_public)
    if not found:
        raise ValidationProblem(
            "Give at least one contact.", [FieldProblem("", "empty", "Give at least one contact.")]
        )
    return found


@router.get("/consent-notices")
@endpoint(auth="staff", entitlement=None, idempotency="none", rate_limit="R")
async def list_notices(principal: NoticeManager, compliance: Compliance) -> NoticesOut:
    return NoticesOut(notices=[notice_out(view) for view in await compliance.notices.list(principal)])


@router.post("/consent-notices", status_code=201)
@endpoint(auth="staff", entitlement=None, idempotency="key", rate_limit="W")
async def draft_notice(
    body: NoticeIn, request: Request, principal: NoticeManager, compliance: Compliance
) -> NoticeOut:
    view = await compliance.notices.draft(
        principal, body.kind, body.locale, body.body_text, origin_of(request)
    )
    return notice_out(view)


@router.post("/consent-notices/{notice_id}/publish")
@endpoint(auth="staff", entitlement=None, idempotency="state", rate_limit="M")
async def publish_notice(
    notice_id: UUID, request: Request, principal: NoticeManager, compliance: Compliance
) -> NoticeOut:
    return notice_out(await compliance.notices.publish(principal, notice_id, origin_of(request)))


@router.get("/retention-policies")
@endpoint(auth="staff", entitlement=None, idempotency="none", rate_limit="R")
async def get_retention(
    response: Response, principal: RetentionManager, compliance: Compliance
) -> PoliciesOut:
    view = await compliance.retention.read(principal)
    response.headers["ETag"] = etag(view.version)
    return policies_out(view)


@router.put("/retention-policies")
@endpoint(auth="staff", entitlement=None, idempotency="natural", rate_limit="M")
async def put_retention(
    body: PoliciesIn,
    version: ExpectedVersion,
    request: Request,
    response: Response,
    principal: RetentionManager,
    compliance: Compliance,
) -> PoliciesOut:
    changes = [PolicyChange(p.data_category, p.period_days, p.action) for p in body.policies]
    view = await compliance.retention.update(principal, changes, version, origin_of(request))
    response.headers["ETag"] = etag(view.version)
    return policies_out(view)


@router.get("/privacy-contacts")
@endpoint(auth="staff", entitlement=None, idempotency="none", rate_limit="R")
async def get_contacts(response: Response, principal: Staff, compliance: Compliance) -> ContactsOut:
    view = await compliance.contacts.read(principal)
    response.headers["ETag"] = etag(view.version)
    return contacts_out(view)


@router.put("/privacy-contacts")
@endpoint(auth="staff", entitlement=None, idempotency="natural", rate_limit="W")
async def put_contacts(
    body: ContactsIn,
    version: ExpectedVersion,
    request: Request,
    response: Response,
    principal: ContactsManager,
    compliance: Compliance,
) -> ContactsOut:
    view = await compliance.contacts.update(principal, _contacts(body), version, origin_of(request))
    response.headers["ETag"] = etag(view.version)
    return contacts_out(view)


class DeskConsentIn(RequestBody):
    purpose: ConsentPurpose
    notice_version_id: UUID  # the published version the staff member read out
    channel: Literal["desk", "voice"] = "desk"


class ConsentOut(RequestBody):
    id: UUID
    purpose: str
    action: str
    notice_version_id: UUID
    locale: str
    channel: str
    actor_kind: str
    actor_id: UUID | None
    on_behalf_of_minor: bool
    recorded_at: datetime


class ConsentsOut(RequestBody):
    items: list[ConsentOut]
    page: int
    page_size: int
    total: int


class ConsentQuery(PageQuery):
    person_id: UUID


def consent_out(view: ConsentView) -> ConsentOut:
    return ConsentOut(
        id=view.id,
        purpose=view.purpose,
        action=view.action,
        notice_version_id=view.notice_version_id,
        locale=view.locale,
        channel=view.channel,
        actor_kind=view.actor_kind,
        actor_id=view.actor_id,
        on_behalf_of_minor=view.on_behalf_of_minor,
        recorded_at=view.recorded_at,
    )


def consents_out(page: ConsentPage) -> ConsentsOut:
    return ConsentsOut(
        items=[consent_out(view) for view in page.items],
        page=page.page,
        page_size=page.page_size,
        total=page.total,
    )


@router.post("/persons/{person_id}/consents", status_code=201)
@endpoint(auth="staff", entitlement=None, idempotency="key", rate_limit="M")
async def record_desk_consent(
    person_id: UUID, body: DeskConsentIn, request: Request, principal: ConsentRecorder, compliance: Compliance
) -> ConsentOut:
    view = await compliance.desk_consents.record(
        principal,
        person_id,
        DeskConsent(body.purpose, body.notice_version_id, body.channel),
        origin_of(request),
    )
    return consent_out(view)


@router.get("/consents")
@endpoint(auth="staff", entitlement=None, idempotency="none", rate_limit="R")
async def list_consents(
    principal: ConsentReader, compliance: Compliance, query: Annotated[ConsentQuery, Query()]
) -> ConsentsOut:
    page = await compliance.desk_consents.ledger(
        principal, query.person_id, page=query.page, page_size=query.page_size
    )
    return consents_out(page)


class RightsIn(RequestBody):
    kind: RightsKind
    channel: StaffChannel
    person_id: UUID | None = None
    received_at: Instant | None = None  # when it arrived, if earlier than now: the clock runs from then


class RightsEventOut(RequestBody):
    event: str
    actor: str
    note: str | None
    created_at: datetime


class LinkedHolderOut(RequestBody):
    account_holder_id: UUID
    name: str | None
    relationship: str


class RightsOut(RequestBody):
    id: UUID
    reference: str
    kind: str
    channel: str
    status: str
    person_id: UUID | None
    account_holder_id: UUID | None  # the requester: set at intake, or by the identity check
    received_at: datetime
    due_at: datetime
    target_at: datetime
    escalation_level: int
    events: list[RightsEventOut]
    # In the single read, when no requester is set yet: who may be named in verify-identity.
    linked_holders: list[LinkedHolderOut]


class RightsListOut(RequestBody):
    items: list[RightsOut]
    page: int
    page_size: int
    total: int
    server_time: datetime  # the deadlines count down on the server's clock, not the device's


class RightsQuery(PageQuery):
    open_only: bool = False


def rights_out(view: RightsView) -> RightsOut:
    return RightsOut(
        id=view.id,
        reference=view.reference,
        kind=view.kind,
        channel=view.channel,
        status=view.status,
        person_id=view.patient_id,
        account_holder_id=view.account_holder_id,
        received_at=view.received_at,
        due_at=view.due_at,
        target_at=view.target_at,
        escalation_level=view.escalation_level,
        events=[
            RightsEventOut(event=e.event, actor=e.actor, note=e.note, created_at=e.created_at)
            for e in view.events
        ],
        linked_holders=[
            LinkedHolderOut(account_holder_id=h.account_holder_id, name=h.name, relationship=h.relationship)
            for h in view.linked_holders
        ],
    )


def rights_list_out(page: RightsPage) -> RightsListOut:
    return RightsListOut(
        items=[rights_out(view) for view in page.items],
        page=page.page,
        page_size=page.page_size,
        total=page.total,
        server_time=page.server_time,
    )


@router.post("/rights-requests", status_code=201)
@endpoint(auth="staff", entitlement=None, idempotency="key", rate_limit="W")
async def log_rights_request(
    body: RightsIn,
    key: IdempotencyKeyHeader,
    request: Request,
    response: Response,
    principal: RightsLogger,
    compliance: Compliance,
) -> RightsOut:
    view = await compliance.rights.log_by_staff(
        principal,
        body.kind,
        body.channel,
        body.person_id,
        origin_of(request),
        received_at=body.received_at,
        idempotency_key=key,
    )
    if view.replayed:
        response.headers[REPLAYED_HEADER] = "true"
    response.headers["ETag"] = etag(view.version)
    return rights_out(view)


@router.get("/rights-requests")
@endpoint(auth="staff", entitlement=None, idempotency="none", rate_limit="R")
async def list_rights_requests(
    principal: RightsManager, compliance: Compliance, query: Annotated[RightsQuery, Query()]
) -> RightsListOut:
    page = await compliance.rights.list(
        principal, page=query.page, page_size=query.page_size, open_only=query.open_only
    )
    return rights_list_out(page)


@router.get("/rights-requests/{request_id}")
@endpoint(auth="staff", entitlement=None, idempotency="none", rate_limit="R")
async def get_rights_request(
    request_id: UUID, response: Response, principal: RightsManager, compliance: Compliance
) -> RightsOut:
    view = await compliance.rights.get(principal, request_id)
    response.headers["ETag"] = etag(view.version)
    return rights_out(view)


class CorrectionIn(RequestBody):
    person_version: int = Field(ge=1, le=2_147_483_647)  # an integer column
    full_name: PlainText | None = Field(default=None, max_length=200)
    date_of_birth: IsoDate | None = None


class VerifyIdentityIn(RequestBody):
    """`account_holder_id`: who made a desk request about a person with several linked holders."""

    account_holder_id: UUID | None = None


class RightsDecisionIn(RequestBody):
    decision: Decision
    reason: PlainText | None = Field(default=None, max_length=REASON_MAX)
    correction: CorrectionIn | None = None


@router.post("/rights-requests/{request_id}/verify-identity")
@endpoint(auth="staff", entitlement=None, idempotency="state", rate_limit="W")
async def verify_rights_identity(
    request_id: UUID,
    body: VerifyIdentityIn,
    version: ExpectedVersion,
    request: Request,
    response: Response,
    principal: RightsManager,
    compliance: Compliance,
) -> RightsOut:
    view = await compliance.decisions.verify_identity(
        principal, request_id, version, origin_of(request), account_holder_id=body.account_holder_id
    )
    response.headers["ETag"] = etag(view.version)
    return rights_out(view)


@router.post("/rights-requests/{request_id}/decide")
@endpoint(auth="staff", entitlement=None, idempotency="state", rate_limit="M")
async def decide_rights_request(
    request_id: UUID,
    body: RightsDecisionIn,
    version: ExpectedVersion,
    request: Request,
    response: Response,
    principal: RightsManager,
    compliance: Compliance,
) -> RightsOut:
    correction = (
        Correction(body.correction.person_version, body.correction.full_name, body.correction.date_of_birth)
        if body.correction is not None
        else None
    )
    view = await compliance.decisions.decide(
        principal,
        request_id,
        body.decision,
        version,
        origin_of(request),
        reason=body.reason,
        correction=correction,
    )
    response.headers["ETag"] = etag(view.version)
    return rights_out(view)
