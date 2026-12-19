"""The one door to a permission: `Access.authorize` (P3-S05-T02; backend LLD 6.9, CTL-15).

A staff member holds roles, each for the whole hospital, one branch or one department of a branch. A missing
permission is 403. A permission that does not reach the object asked for is 404, so the answer never tells
that another branch's object exists. Lists ask without a place and filter by the returned reach in the query.
"""

from collections.abc import Iterable
from dataclasses import dataclass, field
from datetime import datetime
from typing import Final, Literal
from uuid import UUID

import structlog

from clinic.identity.domain.permissions import Permission
from clinic.shared.errors import Forbidden, NotFound
from clinic.shared.tenancy import TENANT_1_ID

log = structlog.get_logger(__name__)

type Role = Literal["receptionist", "admin"]  # Phase 1


@dataclass(frozen=True, slots=True)
class Place:
    """Where a permission is used. Without a branch it is the hospital as a whole, such as its settings."""

    branch_id: UUID | None = None
    department_id: UUID | None = None


HOSPITAL: Final = Place()


@dataclass(frozen=True, slots=True)
class RoleGrant:
    """One role of one person. No branch means every branch, no department every department of the branch."""

    role: str
    permissions: frozenset[str]
    branch_id: UUID | None = None
    department_id: UUID | None = None

    def covers(self, place: Place) -> bool:
        return (self.branch_id is None or self.branch_id == place.branch_id) and (
            self.department_id is None or self.department_id == place.department_id
        )


@dataclass(frozen=True, slots=True)
class Reach:
    """The places one permission reaches; `identity.contracts.within` turns it into a query filter."""

    grants: tuple[RoleGrant, ...]

    @property
    def everywhere(self) -> bool:
        return any(grant.branch_id is None and grant.department_id is None for grant in self.grants)


class Access:
    """What one signed-in person may do, read from the database for this request."""

    def __init__(self, grants: Iterable[RoleGrant] = ()) -> None:
        self.grants = tuple(grants)

    @property
    def permissions(self) -> frozenset[str]:
        return frozenset(code for grant in self.grants for code in grant.permissions)

    def reach(self, permission: Permission) -> Reach:
        """Where the person holds `permission`, nowhere included. For a list that leaves out what is not
        theirs; `authorize` is for an action that is refused."""
        return Reach(tuple(grant for grant in self.grants if permission in grant.permissions))

    def reaches(self, permission: Permission, place: Place) -> bool:
        return any(grant.covers(place) for grant in self.reach(permission).grants)

    def authorize(self, permission: Permission, place: Place | None = None) -> Reach:
        """The reach of `permission`, or `Forbidden` (403) or `NotFound` (404).

        Pass the place of the object acted on, or `HOSPITAL` for something that belongs to no branch. Without
        a place the caller must apply the returned reach itself.
        """
        reach = self.reach(permission)
        if reach.grants and (place is None or self.reaches(permission, place)):
            return reach
        outside = bool(reach.grants) and place is not None and place != HOSPITAL
        # A security event (P3-S05-AC3); the log context names the tenant and the request.
        log.warning("access_denied", permission=str(permission), outside_scope=outside)
        if outside:
            raise NotFound()
        raise Forbidden("Your role does not allow this. Ask your administrator if you need it.")


@dataclass(frozen=True, slots=True)
class SessionFacts:
    """A session of platform.staff_sessions; a Phase 1 session has none."""

    auth_method: str
    expires_at: datetime
    mfa_at: datetime | None = None
    reauth_at: datetime | None = None


@dataclass(frozen=True)
class StaffPrincipal:
    """Who is making this request, from the session only."""

    user_id: UUID
    username: str
    display_name: str
    role: Role
    session_id: UUID
    tenant_id: UUID = TENANT_1_ID
    access: Access = field(default_factory=Access)
    session: SessionFacts | None = None
