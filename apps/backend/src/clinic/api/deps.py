"""Request dependencies: the staff principal (session cookie + CSRF on writes) and role checks (E6-S1-AC4)."""

import ipaddress
from collections.abc import AsyncIterator
from dataclasses import dataclass, replace
from typing import Annotated, Final

from fastapi import Depends, HTTPException, Request
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from clinic.agent.rate_limit import RateLimiter
from clinic.api.errors import ApiError
from clinic.config import Settings
from clinic.services.admin import AdminService
from clinic.services.staff_auth import StaffAuthService, StaffPrincipal, csrf_matches
from clinic.services.staff_ops import StaffOpsService
from clinic.shared.problems import route_label
from clinic.shared.tenancy import Actor, current_tenant, tenant_one_scope, tenant_scope

SESSION_COOKIE = "clinic_session"
CSRF_HEADER = "X-CSRF-Token"
BACKGROUND_HEADER = "X-Background-Refresh"  # set by the dashboard on automatic polls
SAFE_METHODS = frozenset({"GET", "HEAD", "OPTIONS"})
# Who acts before a staff session is known: sign-in attempts and the readiness probe.
STAFF_API: Final = Actor(kind="system", audit_id="staff-api")


@dataclass(frozen=True)
class ApiServices:
    settings: Settings
    session_factory: async_sessionmaker[AsyncSession]
    auth: StaffAuthService
    ops: StaffOpsService
    admin: AdminService
    login_limiter: RateLimiter


def services(request: Request) -> ApiServices:
    api_services: ApiServices = request.app.state.services
    return api_services


def client_key(request: Request) -> str:
    """The browser's address: the Next.js rewrite on loopback appends it to X-Forwarded-For."""
    peer = request.client.host if request.client else "unknown"
    forwarded = request.headers.get("X-Forwarded-For", "")
    try:
        from_proxy = ipaddress.ip_address(peer).is_loopback
    except ValueError:
        from_proxy = False
    if from_proxy and forwarded:
        return forwarded.split(",")[-1].strip()
    return peer


async def tenant_one_request(request: Request) -> AsyncIterator[None]:
    """Release N0 (data LLD 4.5): a Phase 1 request runs as tenant 1 until staff sessions carry the tenant.

    Added to every Phase 1 router and the readiness probe. Routes without it have no tenant context and fail
    closed (P2-S02-AC3).
    """
    with tenant_one_scope(route_label(request), source="staff", actor=STAFF_API):
        yield


async def current_staff(
    request: Request, api: Annotated[ApiServices, Depends(services)]
) -> AsyncIterator[StaffPrincipal]:
    token = request.cookies.get(SESSION_COOKIE)
    if not token:
        raise HTTPException(401, "Please sign in.")
    # Polling is not activity: otherwise a screen left open never reaches the idle limit.
    background = request.method in SAFE_METHODS and request.headers.get(BACKGROUND_HEADER) == "1"
    principal = await api.auth.authenticate(token, touch=not background)
    if principal is None:
        raise HTTPException(401, "Your session has ended. Please sign in again.")
    if request.method not in SAFE_METHODS and not csrf_matches(token, request.headers.get(CSRF_HEADER)):
        raise ApiError(
            403,
            "FORBIDDEN",
            "This request is missing a valid security token. Please reload the page.",
            {"reason": "csrf"},
        )
    # The rest of the request acts as this staff user: `app.actor` and audit rows name them (data LLD 2.4).
    with tenant_scope(replace(current_tenant(), actor=Actor(kind="staff", audit_id=str(principal.user_id)))):
        yield principal


async def require_admin(principal: Annotated[StaffPrincipal, Depends(current_staff)]) -> StaffPrincipal:
    if principal.role != "admin":
        raise HTTPException(403, "Only an admin can do this.")
    return principal


Api = Annotated[ApiServices, Depends(services)]
Staff = Annotated[StaffPrincipal, Depends(current_staff)]
Admin = Annotated[StaffPrincipal, Depends(require_admin)]
