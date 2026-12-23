"""The staff API of the privacy settings (E02-S01-T02; backend LLD 7.3 compliance).

Notice wording and retention belong to the DPO (`consent_notices.manage`, `retention.manage`), contacts to
the DPO and the chain admin (`privacy_contacts.manage`); every staff member may read the contacts. Publishing
wording, changing retention and changing the contacts need a fresh sign-in.
"""

from datetime import datetime
from typing import Annotated, Literal
from uuid import UUID

from fastapi import APIRouter, Depends, Request, Response
from pydantic import Field

from clinic.compliance.app.notices import NoticeView
from clinic.compliance.app.privacy_contacts import Contact, ContactsView
from clinic.compliance.app.retention_policies import PoliciesView, PolicyChange
from clinic.compliance.domain.privacy import ContactRole, RetentionAction, has_invisible
from clinic.compliance.wiring import ComplianceServices
from clinic.identity.api.deps import requires
from clinic.identity.app.access import StaffPrincipal
from clinic.identity.domain.permissions import Permission
from clinic.identity.domain.sign_in import MAX_EMAIL_LENGTH, normalise_email
from clinic.shared.api.client import origin_of
from clinic.shared.api.concurrency import ExpectedVersion, etag
from clinic.shared.api.endpoint import endpoint
from clinic.shared.api.routing import StrictRoute
from clinic.shared.api.schemas import PlainText, RequestBody
from clinic.shared.errors import FieldProblem, ValidationProblem
from clinic.shared.ports import NoticeKind

router = APIRouter(tags=["compliance"], route_class=StrictRoute)

NoticeManager = Annotated[StaffPrincipal, requires(Permission.CONSENT_NOTICES_MANAGE)]
RetentionManager = Annotated[StaffPrincipal, requires(Permission.RETENTION_MANAGE)]
ContactsManager = Annotated[StaffPrincipal, requires(Permission.PRIVACY_CONTACTS_MANAGE)]
Staff = Annotated[StaffPrincipal, requires(Permission.TENANT_READ)]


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
