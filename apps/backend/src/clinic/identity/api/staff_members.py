"""`/api/v1/staff` and `/api/v1/roles`: the staff list and who holds which role where (backend LLD 7.3;
P3-S05-T03)."""

from dataclasses import dataclass
from datetime import datetime
from typing import Annotated
from uuid import UUID

from fastapi import APIRouter, Query, Response
from pydantic import Field

from clinic.api.deps import Api
from clinic.identity.api.deps import requires
from clinic.identity.app.access import StaffPrincipal
from clinic.identity.app.staff_directory import StaffMember
from clinic.identity.domain.grants import Assignment
from clinic.identity.domain.permissions import Permission
from clinic.shared.api.concurrency import ExpectedVersion, etag
from clinic.shared.api.endpoint import endpoint
from clinic.shared.api.pagination import CursorPage, CursorQuery, Cursors
from clinic.shared.api.routing import StrictRoute
from clinic.shared.api.schemas import Identifier, RequestBody

router = APIRouter(tags=["staff"], route_class=StrictRoute)

MAX_ROLES_PER_PERSON = 50


class AssignmentIn(RequestBody):
    """No branch means the whole hospital; no department means every department there."""

    role: str = Field(min_length=2, max_length=40, pattern=r"^[a-z0-9_]+$")
    branch_id: Identifier | None = None
    department_id: Identifier | None = None


class RolesIn(RequestBody):
    roles: list[AssignmentIn] = Field(max_length=MAX_ROLES_PER_PERSON)


@dataclass(frozen=True)
class AssignmentOut:
    role: str
    branch_id: UUID | None
    department_id: UUID | None


@dataclass(frozen=True)
class StaffMemberOut:
    id: UUID
    display_name: str
    email: str | None
    username: str | None
    active: bool
    roles: list[AssignmentOut]
    mfa_factor: str | None
    last_sign_in_at: datetime | None
    version: int
    invitation_open: bool
    manageable: bool


@dataclass(frozen=True)
class RoleOut:
    code: str
    name: str
    description: str
    permissions: list[str]
    chain: bool
    grantable: bool


@dataclass(frozen=True)
class RolesOut:
    items: list[RoleOut]


def member_out(member: StaffMember) -> StaffMemberOut:
    return StaffMemberOut(
        member.id,
        member.display_name,
        member.email,
        member.username,
        member.active,
        [AssignmentOut(each.role, each.branch_id, each.department_id) for each in member.roles],
        member.mfa_factor,
        member.last_sign_in_at,
        member.version,
        member.invitation_open,
        member.manageable,
    )


def _cursors(api: Api) -> Cursors:
    return Cursors(api.settings.auth_secret.get_secret_value().encode(), "staff")


StaffReader = Annotated[StaffPrincipal, requires(Permission.STAFF_READ)]


@router.get("/staff")
@endpoint(auth="staff", entitlement=None, idempotency="none", rate_limit="R")
async def list_staff(
    principal: StaffReader, api: Api, query: Annotated[CursorQuery, Query()]
) -> CursorPage[StaffMemberOut]:
    cursors = _cursors(api)
    after = cursors.decode(query.cursor) if query.cursor else None
    members = await api.directory.members(principal, limit=query.limit, after=after)
    return cursors.page([member_out(each) for each in members], query.limit, [each.id for each in members])


@router.get("/staff/{staff_id}")
@endpoint(auth="staff", entitlement=None, idempotency="none", rate_limit="R")
async def get_staff(staff_id: UUID, response: Response, principal: StaffReader, api: Api) -> StaffMemberOut:
    member = await api.directory.member(principal, staff_id)
    response.headers["ETag"] = etag(member.version)
    return member_out(member)


@router.put("/staff/{staff_id}/roles")
@endpoint(auth="staff", entitlement=None, idempotency="natural", rate_limit="M")
async def set_staff_roles(
    staff_id: UUID,
    body: RolesIn,
    version: ExpectedVersion,
    response: Response,
    principal: Annotated[StaffPrincipal, requires(Permission.STAFF_ROLES_GRANT)],
    api: Api,
) -> StaffMemberOut:
    wanted = [Assignment(each.role, each.branch_id, each.department_id) for each in body.roles]
    member = await api.directory.set_roles(principal, staff_id, version, wanted)
    response.headers["ETag"] = etag(member.version)
    return member_out(member)


@router.get("/roles")
@endpoint(auth="staff", entitlement=None, idempotency="none", rate_limit="R")
async def list_roles(principal: StaffReader, api: Api) -> RolesOut:
    options = await api.directory.role_options(principal)
    return RolesOut(
        [
            RoleOut(
                each.code,
                each.name,
                each.description,
                list(each.permissions),
                each.chain,
                each.grantable,
            )
            for each in options
        ]
    )
