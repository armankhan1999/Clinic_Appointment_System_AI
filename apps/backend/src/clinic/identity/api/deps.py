"""The permission check of a staff route (P3-S05-T04)."""

from typing import Annotated

from fastapi import Depends, params

from clinic.api.deps import current_staff
from clinic.identity.app.access import StaffPrincipal
from clinic.identity.domain.permissions import Permission


def requires(*permissions: Permission) -> params.Depends:
    """Use as `principal: Annotated[StaffPrincipal, requires(Permission.X)]`.

    It answers 403 before the request's data is read when the person holds none of `permissions` anywhere.
    It says nothing about places: the service still filters by the reach of the permission.
    """
    if not permissions:
        raise ValueError("name at least one permission")

    async def check(principal: Annotated[StaffPrincipal, Depends(current_staff)]) -> StaffPrincipal:
        if not principal.access.permissions.intersection(permissions):
            principal.access.authorize(permissions[0])  # raises and reports
        return principal

    dependency: params.Depends = Depends(check)
    return dependency
