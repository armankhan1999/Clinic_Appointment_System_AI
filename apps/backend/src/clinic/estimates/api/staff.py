"""Staff endpoints of the estimates context (E20-S09, E20-S06, E20-S05 desk steps; backend LLD 7.3
api-estimates).

Every route names its permission and the use case checks it again with the caller's reach, so another
branch's or tenant's case or another tenant's payer is 404. Creating writes take an Idempotency-Key; writes to
a versioned record take If-Match. A case step's time is always the server's: no route accepts one.
"""

import uuid
from typing import Annotated, Final, Literal

from fastapi import APIRouter, Depends, Query, Request, Response
from pydantic import Field, field_validator

from clinic.estimates.app.cases import CaseDetail, CaseView, NewCase, NewStep
from clinic.estimates.app.insurance_settings import PayerFields, PayerView, ValiditySetting
from clinic.estimates.domain.insurance import (
    ITEM_CODE,
    VALIDITY_DAYS,
    PayerItem,
    StepEvent,
    plain_text_problem,
)
from clinic.estimates.wiring import EstimateServices
from clinic.identity.api.deps import requires
from clinic.identity.app.access import StaffPrincipal
from clinic.identity.domain.permissions import Permission
from clinic.shared.api.concurrency import ExpectedVersion, etag
from clinic.shared.api.endpoint import endpoint
from clinic.shared.api.idempotency import REPLAYED_HEADER, IdempotencyKeyHeader
from clinic.shared.api.pagination import CursorPage, CursorQuery
from clinic.shared.api.routing import StrictRoute
from clinic.shared.api.schemas import Identifier, PatchBody, RequestBody

router = APIRouter(tags=["estimates"], route_class=StrictRoute)

FEATURE: Final = "F20"
# Work phone or email of the TPA desk (payers CHECK: 3 to 254 characters).
DESK_CONTACT: Final = r"^([^@\s]{1,64}@[^@\s]{1,189}\.[^@\s]{1,60}|\+?[0-9][0-9 -]{5,19})$"
# A HIS in-patient number, and policy or member numbers as insurers print them.
ADMISSION_REF: Final = r"^[A-Za-z0-9][A-Za-z0-9/._-]{0,99}$"
POLICY_VALUE: Final = r"^[A-Za-z0-9][A-Za-z0-9/-]{3,39}$"

type PayerKind = Literal["insurer", "tpa", "government_scheme", "corporate"]
type PayerStatus = Literal["active", "inactive"]

PayerReader = Annotated[StaffPrincipal, requires(Permission.PAYERS_READ)]
PayerManager = Annotated[StaffPrincipal, requires(Permission.PAYERS_MANAGE)]
CaseDesk = Annotated[StaffPrincipal, requires(Permission.INSURANCE_MANAGE)]


def estimate_services(request: Request) -> EstimateServices:
    services: EstimateServices = request.app.state.estimates
    return services


Estimates = Annotated[EstimateServices, Depends(estimate_services)]


def _plain(value: str | None, *, multiline: bool = False) -> str | None:
    if value is None:
        return None
    text = value.strip()
    if plain_text_problem("", text, multiline=multiline) is not None:
        raise ValueError("not_plain_text")
    return text


# --- payers and the estimate validity ---------------------------------------------------------------------


class PayerItemIn(RequestBody):
    code: str = Field(max_length=40, pattern=ITEM_CODE)
    name: str = Field(min_length=1, max_length=120)
    required: bool = True

    @field_validator("name")
    @classmethod
    def _visible(cls, value: str) -> str:
        return _plain(value) or ""


class PayerIn(RequestBody):
    code: str = Field(max_length=40, pattern=ITEM_CODE)
    name: str = Field(min_length=1, max_length=120)
    kind: PayerKind
    desk_contact: str | None = Field(default=None, max_length=254, pattern=DESK_CONTACT)
    status: PayerStatus = "active"
    non_payables: list[PayerItemIn] = Field(default_factory=list, max_length=200)
    checklist: list[PayerItemIn] = Field(default_factory=list, max_length=50)


class PayerPatch(PatchBody):
    name: str | None = Field(default=None, min_length=1, max_length=120)
    kind: PayerKind | None = None
    desk_contact: str | None = Field(default=None, max_length=254, pattern=r"^$|" + DESK_CONTACT[1:])
    status: PayerStatus | None = None
    non_payables: list[PayerItemIn] | None = Field(default=None, max_length=200)
    checklist: list[PayerItemIn] | None = Field(default=None, max_length=50)


def _items(items: list[PayerItemIn] | None) -> tuple[PayerItem, ...] | None:
    return None if items is None else tuple(PayerItem(i.code, i.name, i.required) for i in items)


class ValidityIn(RequestBody):
    validity_days: int = Field(ge=VALIDITY_DAYS[0], le=VALIDITY_DAYS[1])


@router.get("/payers")
@endpoint(auth="staff", entitlement=FEATURE, idempotency="none", rate_limit="R")
async def list_payers(principal: PayerReader, estimates: Estimates) -> list[PayerView]:
    return await estimates.settings.payers(principal)


@router.post("/payers", status_code=201)
@endpoint(auth="staff", entitlement=FEATURE, idempotency="key", rate_limit="W")
async def create_payer(
    body: PayerIn,
    key: IdempotencyKeyHeader,
    response: Response,
    principal: PayerManager,
    estimates: Estimates,
) -> PayerView:
    fields = PayerFields(
        name=body.name,
        kind=body.kind,
        desk_contact=body.desk_contact,
        status=body.status,
        non_payables=_items(body.non_payables),
        checklist=_items(body.checklist),
    )
    created = await estimates.settings.create(principal, body.code, fields, key)
    if created.replayed:
        response.headers[REPLAYED_HEADER] = "true"
    response.headers["ETag"] = etag(created.payer.version)
    return created.payer


@router.patch("/payers/{payer_id}")
@endpoint(auth="staff", entitlement=FEATURE, idempotency="natural", rate_limit="W")
async def update_payer(
    payer_id: uuid.UUID,
    body: PayerPatch,
    version: ExpectedVersion,
    response: Response,
    principal: PayerManager,
    estimates: Estimates,
) -> PayerView:
    fields = PayerFields(
        name=body.name,
        kind=body.kind,
        desk_contact=body.desk_contact,
        status=body.status,
        non_payables=_items(body.non_payables),
        checklist=_items(body.checklist),
    )
    view = await estimates.settings.update(principal, payer_id, fields, version)
    response.headers["ETag"] = etag(view.version)
    return view


@router.get("/insurance-settings")
@endpoint(auth="staff", entitlement=FEATURE, idempotency="none", rate_limit="R")
async def get_insurance_settings(
    response: Response, principal: PayerReader, estimates: Estimates
) -> ValiditySetting:
    setting = await estimates.settings.validity(principal)
    response.headers["ETag"] = etag(setting.version)
    return setting


@router.put("/insurance-settings")
@endpoint(auth="staff", entitlement=FEATURE, idempotency="natural", rate_limit="W")
async def put_insurance_settings(
    body: ValidityIn,
    version: ExpectedVersion,
    response: Response,
    principal: PayerManager,
    estimates: Estimates,
) -> ValiditySetting:
    setting = await estimates.settings.set_validity(principal, body.validity_days, version)
    response.headers["ETag"] = etag(setting.version)
    return setting


# --- cashless cases ---------------------------------------------------------------------------------------


class CaseListParams(CursorQuery):
    status: Literal["open", "all"] = "open"


class CaseIn(RequestBody):
    patient_id: Identifier
    branch_id: Identifier
    payer_id: Identifier
    admission_ref: str | None = Field(default=None, max_length=100, pattern=ADMISSION_REF)
    is_emergency: bool = False
    policy_number: str | None = Field(default=None, max_length=40, pattern=POLICY_VALUE)
    member_id: str | None = Field(default=None, max_length=40, pattern=POLICY_VALUE)


class StepIn(RequestBody):
    event: StepEvent | Literal["correction"]
    outcome: Literal["approved", "rejected"] | None = None
    note: str | None = Field(default=None, min_length=1, max_length=1000)
    corrects_event_id: Identifier | None = None
    reason: str | None = Field(default=None, min_length=1, max_length=500)

    @field_validator("note")
    @classmethod
    def _visible_note(cls, value: str | None) -> str | None:
        return _plain(value, multiline=True)

    @field_validator("reason")
    @classmethod
    def _visible_reason(cls, value: str | None) -> str | None:
        return _plain(value)


@router.get("/insurance-cases")
@endpoint(auth="staff", entitlement=FEATURE, idempotency="none", rate_limit="R")
async def list_cases(
    query: Annotated[CaseListParams, Query()], principal: CaseDesk, estimates: Estimates
) -> CursorPage[CaseView]:
    return await estimates.cases.find(principal, query.status, query.cursor, query.limit)


@router.post("/insurance-cases", status_code=201)
@endpoint(auth="staff", entitlement=FEATURE, idempotency="key", rate_limit="W")
async def open_case(
    body: CaseIn, key: IdempotencyKeyHeader, response: Response, principal: CaseDesk, estimates: Estimates
) -> CaseDetail:
    new = NewCase(
        body.patient_id,
        body.branch_id,
        body.payer_id,
        body.admission_ref,
        body.is_emergency,
        body.policy_number,
        body.member_id,
    )
    opened = await estimates.cases.open(principal, new, key)
    if opened.replayed:
        response.headers[REPLAYED_HEADER] = "true"
    return opened.detail


@router.get("/insurance-cases/{case_id}")
@endpoint(auth="staff", entitlement=FEATURE, idempotency="none", rate_limit="R")
async def get_case(case_id: uuid.UUID, principal: CaseDesk, estimates: Estimates) -> CaseDetail:
    return await estimates.cases.get(principal, case_id)


@router.post("/insurance-cases/{case_id}/events", status_code=201)
@endpoint(auth="staff", entitlement=FEATURE, idempotency="key", rate_limit="W")
async def record_step(
    case_id: uuid.UUID,
    body: StepIn,
    key: IdempotencyKeyHeader,
    response: Response,
    principal: CaseDesk,
    estimates: Estimates,
) -> CaseDetail:
    step = NewStep(body.event, body.outcome, body.note, body.corrects_event_id, body.reason)
    recorded = await estimates.cases.record(principal, case_id, step, key)
    if recorded.replayed:
        response.headers[REPLAYED_HEADER] = "true"
    return recorded.detail


@router.get("/insurance-cases/{case_id}/timeline.pdf", response_class=Response)
@endpoint(auth="staff", entitlement=FEATURE, idempotency="none", rate_limit="R")
async def timeline_pdf(case_id: uuid.UUID, principal: CaseDesk, estimates: Estimates) -> Response:
    reference, pdf = await estimates.cases.timeline_pdf(principal, case_id)
    return Response(
        pdf,
        media_type="application/pdf",
        headers={
            "Content-Disposition": f'attachment; filename="{reference}-timeline.pdf"',
            "Cache-Control": "no-store",
        },
    )
