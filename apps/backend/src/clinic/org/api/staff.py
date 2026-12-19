"""Staff endpoints of the organisation context: branches (E01-S01, E01-S02; backend LLD 7.3)."""

from dataclasses import asdict, dataclass
from datetime import datetime
from decimal import Decimal
from typing import Annotated, Literal
from uuid import UUID

from fastapi import APIRouter, Request, Response
from pydantic import Field

from clinic.api.deps import Api, Staff
from clinic.org.contracts import BranchView
from clinic.shared.api.client import origin_of
from clinic.shared.api.concurrency import ExpectedVersion, etag
from clinic.shared.api.endpoint import endpoint
from clinic.shared.api.idempotency import REPLAYED_HEADER, IdempotencyKeyHeader
from clinic.shared.api.routing import StrictRoute
from clinic.shared.api.schemas import PatchBody, PlainText, RequestBody

router = APIRouter(tags=["organisation"], route_class=StrictRoute)

Kind = Literal["hospital", "clinic", "satellite", "diagnostic_centre"]
Code = Annotated[str, Field(min_length=2, max_length=20, pattern=r"^[a-z0-9_]+$")]
StateCode = Annotated[str, Field(max_length=2, pattern=r"^[A-Z]{2}$")]
Pincode = Annotated[str, Field(max_length=6, pattern=r"^[1-9][0-9]{5}$")]
MapUrl = Annotated[str, Field(min_length=9, max_length=2048, pattern=r"^https://")]


class BranchPatch(PatchBody):
    code: Code | None = None
    name: PlainText | None = Field(default=None, min_length=1, max_length=120)
    kind: Kind | None = None
    address: PlainText | None = Field(default=None, min_length=1, max_length=500)
    city: PlainText | None = Field(default=None, min_length=1, max_length=80)
    state_code: StateCode | None = None
    pincode: Pincode | None = None
    phone: PlainText | None = Field(default=None, min_length=4, max_length=30)
    timezone: PlainText | None = Field(default=None, min_length=1, max_length=64)
    hfr_id: PlainText | None = Field(default=None, min_length=1, max_length=64)
    map_url: MapUrl | None = None


class BranchIn(RequestBody):
    code: Code
    name: PlainText = Field(min_length=1, max_length=120)
    kind: Kind = "hospital"
    address: PlainText = Field(min_length=1, max_length=500)
    city: PlainText = Field(min_length=1, max_length=80)
    state_code: StateCode
    pincode: Pincode
    phone: PlainText = Field(min_length=4, max_length=30)
    timezone: PlainText | None = Field(default=None, min_length=1, max_length=64)
    hfr_id: PlainText | None = Field(default=None, min_length=1, max_length=64)


@dataclass(frozen=True)
class BranchOut:
    id: UUID
    code: str
    name: str
    kind: str
    address: str
    city: str | None
    state_code: str | None
    pincode: str | None
    phone: str
    timezone: str | None
    hfr_id: str | None
    status: str
    went_live_at: datetime | None
    latitude: Decimal | None
    longitude: Decimal | None
    map_url: str | None
    patient_channels_paused: bool
    version: int
    updated_at: datetime


@dataclass(frozen=True)
class BranchesOut:
    items: list[BranchOut]


def branch_out(branch: BranchView) -> BranchOut:
    return BranchOut(**asdict(branch))


@router.get("/branches")
@endpoint(auth="staff", entitlement=None, idempotency="none", rate_limit="R")
async def list_branches(principal: Staff, api: Api) -> BranchesOut:
    return BranchesOut([branch_out(each) for each in await api.branches.list(principal)])


@router.get("/branches/{branch_id}")
@endpoint(auth="staff", entitlement=None, idempotency="none", rate_limit="R")
async def get_branch(
    branch_id: UUID, request: Request, response: Response, principal: Staff, api: Api
) -> BranchOut:
    branch = await api.branches.get(principal, branch_id, origin_of(request))
    response.headers["ETag"] = etag(branch.version)
    return branch_out(branch)


@router.patch("/branches/{branch_id}")
@endpoint(auth="staff", entitlement=None, idempotency="natural", rate_limit="W")
async def patch_branch(
    branch_id: UUID,
    body: BranchPatch,
    version: ExpectedVersion,
    request: Request,
    response: Response,
    principal: Staff,
    api: Api,
) -> BranchOut:
    changes = {name: getattr(body, name) for name in body.model_fields_set}
    branch = await api.branches.update(principal, branch_id, version, changes, origin_of(request))
    response.headers["ETag"] = etag(branch.version)
    return branch_out(branch)


@router.post("/branches", status_code=201)
@endpoint(auth="staff", entitlement="F1.chain", idempotency="key", rate_limit="W")
async def create_branch(
    body: BranchIn,
    key: IdempotencyKeyHeader,
    request: Request,
    response: Response,
    principal: Staff,
    api: Api,
) -> BranchOut:
    details = body.model_dump(exclude_none=True)
    created = await api.branches.create(principal, details, origin_of(request), idempotency_key=key)
    response.headers["ETag"] = etag(created.branch.version)
    if created.replayed:
        response.headers[REPLAYED_HEADER] = "true"
    return branch_out(created.branch)


@router.post("/branches/{branch_id}/activate")
@endpoint(auth="staff", entitlement=None, idempotency="state", rate_limit="M")
async def activate_branch(
    branch_id: UUID, request: Request, response: Response, principal: Staff, api: Api
) -> BranchOut:
    branch = await api.branches.activate(principal, branch_id, origin_of(request))
    response.headers["ETag"] = etag(branch.version)
    return branch_out(branch)


@router.post("/branches/{branch_id}/deactivate")
@endpoint(auth="staff", entitlement=None, idempotency="state", rate_limit="M")
async def deactivate_branch(
    branch_id: UUID, request: Request, response: Response, principal: Staff, api: Api
) -> BranchOut:
    branch = await api.branches.deactivate(principal, branch_id, origin_of(request))
    response.headers["ETag"] = etag(branch.version)
    return branch_out(branch)
