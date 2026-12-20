"""The price list (E09-S02, E01-S05; backend LLD 7.3 fee-items). Amounts arrive as rupee text and leave as
integer paise; staff screens format them."""

import datetime as dt
from dataclasses import dataclass
from typing import Annotated, Literal
from uuid import UUID

from fastapi import APIRouter, Query, Response
from pydantic import Field

from clinic.api.deps import Staff
from clinic.identity.api.deps import requires
from clinic.identity.app.access import StaffPrincipal
from clinic.identity.domain.permissions import Permission
from clinic.org.api.deps import Doctors
from clinic.org.app.fee_master import FeeChange, FeeDraft, FeeItemView
from clinic.org.infra.fees_repo import ItemFilter
from clinic.shared.api.concurrency import ExpectedVersion, etag
from clinic.shared.api.endpoint import endpoint
from clinic.shared.api.idempotency import REPLAYED_HEADER, IdempotencyKeyHeader
from clinic.shared.api.pagination import CursorQuery
from clinic.shared.api.routing import StrictRoute
from clinic.shared.api.schemas import Identifier, IsoDate, PatchBody, RequestBody

router = APIRouter(tags=["fees"], route_class=StrictRoute)

FeeManager = Annotated[StaffPrincipal, requires(Permission.FEES_MANAGE)]
VisitTypeIn = Literal["new", "follow_up", "teleconsult", "procedure"]
RUPEE_TEXT = Field(min_length=1, max_length=20)


class FeeListParams(CursorQuery):
    branch_id: Identifier | None = None
    central: bool = False
    department_id: Identifier | None = None
    doctor_id: Identifier | None = None
    visit_type: VisitTypeIn | None = None
    on: IsoDate | None = None


class FeeIn(RequestBody):
    visit_type: VisitTypeIn
    fee: str = RUPEE_TEXT
    effective_from: IsoDate
    effective_to: IsoDate | None = None
    branch_id: Identifier | None = None
    department_id: Identifier | None = None
    doctor_id: Identifier | None = None
    tax_rate_bp: int = Field(default=0, ge=0, le=10_000)
    follow_up_window_days: int | None = Field(default=None, ge=1, le=365)


class FeePatch(PatchBody):
    fee: str | None = Field(default=None, min_length=1, max_length=20)
    tax_rate_bp: int | None = Field(default=None, ge=0, le=10_000)
    follow_up_window_days: int | None = Field(default=None, ge=1, le=365)
    effective_from: IsoDate | None = None
    effective_to: IsoDate | None = None


@dataclass(frozen=True)
class FeeItemOut:
    id: UUID
    branch_id: UUID | None
    department_id: UUID | None
    doctor_id: UUID | None
    visit_type: str
    fee_paise: int
    currency: str
    tax_rate_bp: int
    follow_up_window_days: int | None
    effective_from: dt.date
    effective_to: dt.date | None
    source: str
    synced_at: dt.datetime | None
    version: int
    read_only: bool


@dataclass(frozen=True)
class FeePageOut:
    items: list[FeeItemOut]
    next_cursor: str | None


@dataclass(frozen=True)
class FeeChangeOut:
    item: FeeItemOut
    previous: FeeItemOut | None


def item_out(view: FeeItemView) -> FeeItemOut:
    return FeeItemOut(**{name: getattr(view, name) for name in FeeItemOut.__dataclass_fields__})


@router.get("/fee-items")
@endpoint(auth="staff", entitlement=None, idempotency="none", rate_limit="R")
async def list_fee_items(
    query: Annotated[FeeListParams, Query()], principal: Staff, doctors: Doctors
) -> FeePageOut:
    where = ItemFilter(
        branch_id=query.branch_id,
        central=query.central,
        department_id=query.department_id,
        doctor_id=query.doctor_id,
        visit_type=query.visit_type,
        on=query.on,
    )
    page = await doctors.fees.list(where, query.cursor, query.limit)
    return FeePageOut([item_out(item) for item in page.items], page.next_cursor)


@router.post("/fee-items", status_code=201)
@endpoint(auth="staff", entitlement=None, idempotency="key", rate_limit="W")
async def create_fee_item(
    body: FeeIn, key: IdempotencyKeyHeader, response: Response, principal: FeeManager, doctors: Doctors
) -> FeeItemOut:
    draft = FeeDraft(
        visit_type=body.visit_type,
        fee_rupees=body.fee,
        effective_from=body.effective_from,
        effective_to=body.effective_to,
        branch_id=body.branch_id,
        department_id=body.department_id,
        doctor_id=body.doctor_id,
        tax_rate_bp=body.tax_rate_bp,
        follow_up_window_days=body.follow_up_window_days,
    )
    created = await doctors.fees.create(principal, draft, key)
    response.headers["ETag"] = etag(created.item.version)
    if created.replayed:
        response.headers[REPLAYED_HEADER] = "true"
    return item_out(created.item)


@router.patch("/fee-items/{fee_item_id}")
@endpoint(auth="staff", entitlement=None, idempotency="natural", rate_limit="W")
async def change_fee_item(
    fee_item_id: UUID,
    body: FeePatch,
    version: ExpectedVersion,
    response: Response,
    principal: FeeManager,
    doctors: Doctors,
) -> FeeChangeOut:
    change = FeeChange(
        fee_rupees=body.fee,
        tax_rate_bp=body.tax_rate_bp,
        follow_up_window_days=body.follow_up_window_days,
        effective_from=body.effective_from,
        effective_to=body.effective_to,
    )
    changed = await doctors.fees.change(principal, fee_item_id, version, change)
    response.headers["ETag"] = etag(changed.item.version)
    return FeeChangeOut(item_out(changed.item), item_out(changed.previous) if changed.previous else None)
