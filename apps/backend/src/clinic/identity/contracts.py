"""What other contexts use of identity (backend LLD 6.1): who is asking, and what they may reach.

A route asks for a permission with `identity.api.deps.requires`. A service then passes the principal's access
on: `reach = principal.access.authorize(Permission.X)` and `within(reach, branch=..., department=...)` in the
query, or `authorize(Permission.X, HOSPITAL)` for something that belongs to no branch.
"""

from clinic.identity.app.access import HOSPITAL, Access, Place, Reach, RoleGrant, StaffPrincipal
from clinic.identity.app.account_rules import manages
from clinic.identity.domain.permissions import Permission
from clinic.identity.infra.scoping import within

__all__ = [
    "HOSPITAL",
    "Access",
    "Permission",
    "Place",
    "Reach",
    "RoleGrant",
    "StaffPrincipal",
    "manages",
    "within",
]
