"""Staff endpoints of the organisation context: branches and departments (E01-S01 to S03; backend LLD 7.3)."""

from dataclasses import asdict, dataclass
from datetime import datetime
from decimal import Decimal
from typing import Annotated, Literal
from uuid import UUID

from fastapi import APIRouter, Request, Response
from pydantic import Field

from clinic.api.deps import Api
from clinic.identity.api.deps import requires
from clinic.identity.app.access import StaffPrincipal
from clinic.identity.domain.permissions import Permission
from clinic.org.app.departments import DepartmentView
from clinic.org.contracts import BranchView
from clinic.shared.api.client import origin_of
from clinic.shared.api.concurrency import ExpectedVersion, etag
from clinic.shared.api.endpoint import endpoint
from clinic.shared.api.idempotency import REPLAYED_HEADER, IdempotencyKeyHeader
from clinic.shared.api.routing import StrictRoute
from clinic.shared.api.schemas import Identifier, PatchBody, PlainText, RequestBody

router = APIRouter(tags=["organisation"], route_class=StrictRoute)

# Route-level checks answer 403 before any data is read; the services still check each place.
OrgReader = Annotated[StaffPrincipal, requires(Permission.ORGANISATION_READ)]
BranchManager = Annotated[StaffPrincipal, requires(Permission.BRANCHES_MANAGE)]
OrgManager = Annotated[StaffPrincipal, requires(Permission.ORGANISATION_MANAGE)]
DepartmentManager = Annotated[StaffPrincipal, requires(Permission.DEPARTMENTS_MANAGE)]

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
async def list_branches(principal: OrgReader, api: Api) -> BranchesOut:
    return BranchesOut([branch_out(each) for each in await api.branches.list(principal)])


@router.get("/branches/{branch_id}")
@endpoint(auth="staff", entitlement=None, idempotency="none", rate_limit="R")
async def get_branch(
    branch_id: UUID, request: Request, response: Response, principal: OrgReader, api: Api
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
    principal: BranchManager,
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
    principal: OrgManager,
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
    branch_id: UUID, request: Request, response: Response, principal: OrgManager, api: Api
) -> BranchOut:
    branch = await api.branches.activate(principal, branch_id, origin_of(request))
    response.headers["ETag"] = etag(branch.version)
    return branch_out(branch)


@router.post("/branches/{branch_id}/deactivate")
@endpoint(auth="staff", entitlement=None, idempotency="state", rate_limit="M")
async def deactivate_branch(
    branch_id: UUID, request: Request, response: Response, principal: OrgManager, api: Api
) -> BranchOut:
    branch = await api.branches.deactivate(principal, branch_id, origin_of(request))
    response.headers["ETag"] = etag(branch.version)
    return branch_out(branch)


DepartmentCode = Annotated[str, Field(min_length=2, max_length=40, pattern=r"^[a-z0-9_]+$")]
Locale = Annotated[str, Field(max_length=2, pattern=r"^[a-z]{2}$")]
DepartmentName = Annotated[PlainText, Field(min_length=1, max_length=120)]


class DepartmentIn(RequestBody):
    """`specialty_code` adopts an entry of the starter list; its name and code are used unless given."""

    specialty_code: DepartmentCode | None = None
    code: DepartmentCode | None = None
    name: DepartmentName | None = None
    is_emergency: bool = False
    branch_ids: list[Identifier] = Field(default_factory=list, max_length=500)


class LocalName(RequestBody):
    """The department's name in one language; an empty name removes it, so the English one shows again."""

    locale: Locale
    name: Annotated[PlainText, Field(max_length=120)]


class DepartmentPatch(PatchBody):
    name: DepartmentName | None = None
    is_emergency: bool | None = None
    status: Literal["active", "inactive"] | None = None
    branch_ids: list[Identifier] | None = Field(default=None, max_length=500)
    names: list[LocalName] | None = Field(default=None, max_length=20)


class DoctorLink(RequestBody):
    doctor_id: Identifier


@dataclass(frozen=True)
class DepartmentOut:
    id: UUID
    code: str
    name: str
    specialty_code: str | None
    is_emergency: bool
    status: str
    branch_ids: list[UUID]
    doctor_count: int
    names: dict[str, str]
    missing_languages: list[str]
    version: int
    updated_at: datetime


@dataclass(frozen=True)
class SpecialtyOut:
    code: str
    name: str


@dataclass(frozen=True)
class DepartmentsOut:
    items: list[DepartmentOut]
    starter: list[SpecialtyOut]


@dataclass(frozen=True)
class UnmatchedOut:
    doctor_id: UUID
    doctor_name: str
    specialty: str


@dataclass(frozen=True)
class MappingReviewOut:
    items: list[UnmatchedOut]


def department_out(department: DepartmentView) -> DepartmentOut:
    return DepartmentOut(
        id=department.id,
        code=department.code,
        name=department.name,
        specialty_code=department.specialty_code,
        is_emergency=department.is_emergency,
        status=department.status,
        branch_ids=list(department.branch_ids),
        doctor_count=department.doctor_count,
        names=dict(department.names),
        missing_languages=list(department.missing_languages),
        version=department.version,
        updated_at=department.updated_at,
    )


@router.get("/departments")
@endpoint(auth="staff", entitlement="F1.departments", idempotency="none", rate_limit="R")
async def list_departments(principal: OrgReader, api: Api) -> DepartmentsOut:
    catalogue = await api.departments.catalogue(principal)
    return DepartmentsOut(
        [department_out(each) for each in catalogue.departments],
        [SpecialtyOut(each.code, each.name) for each in catalogue.starter],
    )


@router.get("/departments/mapping-review")
@endpoint(auth="staff", entitlement="F1.departments", idempotency="none", rate_limit="R")
async def department_mapping_review(principal: OrgReader, api: Api) -> MappingReviewOut:
    rows = await api.departments.mapping_review(principal)
    return MappingReviewOut([UnmatchedOut(each.doctor_id, each.doctor_name, each.specialty) for each in rows])


@router.post("/departments", status_code=201)
@endpoint(auth="staff", entitlement="F1.departments", idempotency="key", rate_limit="W")
async def create_department(
    body: DepartmentIn,
    key: IdempotencyKeyHeader,
    request: Request,
    response: Response,
    principal: DepartmentManager,
    api: Api,
) -> DepartmentOut:
    details = body.model_dump(exclude_none=True)
    created = await api.departments.create(principal, details, origin_of(request), idempotency_key=key)
    response.headers["ETag"] = etag(created.department.version)
    if created.replayed:
        response.headers[REPLAYED_HEADER] = "true"
    return department_out(created.department)


@router.patch("/departments/{department_id}")
@endpoint(auth="staff", entitlement="F1.departments", idempotency="natural", rate_limit="W")
async def patch_department(
    department_id: UUID,
    body: DepartmentPatch,
    version: ExpectedVersion,
    request: Request,
    response: Response,
    principal: DepartmentManager,
    api: Api,
) -> DepartmentOut:
    changes: dict[str, object] = {name: getattr(body, name) for name in body.model_fields_set}
    if body.names is not None:
        changes["names"] = {each.locale: each.name for each in body.names}
    department = await api.departments.update(principal, department_id, version, changes, origin_of(request))
    response.headers["ETag"] = etag(department.version)
    return department_out(department)


@router.delete("/departments/{department_id}", status_code=204)
@endpoint(auth="staff", entitlement="F1.departments", idempotency="natural", rate_limit="W")
async def delete_department(
    department_id: UUID, request: Request, principal: DepartmentManager, api: Api
) -> Response:
    await api.departments.delete(principal, department_id, origin_of(request))
    return Response(status_code=204)


@router.post("/departments/{department_id}/doctors")
@endpoint(auth="staff", entitlement="F1.departments", idempotency="natural", rate_limit="W")
async def link_department_doctor(
    department_id: UUID,
    body: DoctorLink,
    request: Request,
    response: Response,
    principal: DepartmentManager,
    api: Api,
) -> DepartmentOut:
    """The mapping review's decision: this doctor belongs to this department (E01-S03-AC2)."""
    department = await api.departments.link_doctor(
        principal, department_id, body.doctor_id, origin_of(request)
    )
    response.headers["ETag"] = etag(department.version)
    return department_out(department)
