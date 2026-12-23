"""Request dependencies: the signed-in person, from the session cookie, with CSRF checked on writes
(E6-S1-AC4). `identity.api.deps.requires` adds the permission."""

from collections.abc import AsyncIterator
from dataclasses import dataclass
from typing import Annotated, Final

import structlog
from fastapi import Depends, HTTPException, Request
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker
from starlette.responses import Response

from clinic.agent.rate_limit import RateLimiter
from clinic.api.errors import ApiError
from clinic.config import Settings
from clinic.domain.results import ResultCode
from clinic.identity.app.access import StaffPrincipal
from clinic.identity.app.invitations import Invitations
from clinic.identity.app.staff_auth import StaffAuth, staff_context
from clinic.identity.app.staff_directory import StaffDirectory
from clinic.identity.app.staff_lifecycle import StaffLifecycle
from clinic.identity.domain.sign_in import is_platform_session
from clinic.org.app.branches import Branches
from clinic.org.app.departments import Departments
from clinic.platform.app.entitlements import Entitlements
from clinic.platform.app.tenant_settings import TenantSettings
from clinic.services.admin import AdminService
from clinic.services.staff_auth import StaffAuthService, csrf_matches
from clinic.services.staff_ops import StaffOpsService
from clinic.shared.api.client import client_key
from clinic.shared.api.endpoint import spec_of
from clinic.shared.observability import bind_entry_point
from clinic.shared.problems import route_label
from clinic.shared.tenancy import Actor, tenant_one_scope, tenant_scope

log = structlog.get_logger(__name__)

SESSION_COOKIE = "clinic_session"
CSRF_HEADER = "X-CSRF-Token"
BACKGROUND_HEADER = "X-Background-Refresh"  # set by the dashboard on automatic polls
TENANT_HEADER = "X-Tenant-Id"  # never read: the tenant comes from the session (P2-S02-AC1)
SAFE_METHODS = frozenset({"GET", "HEAD", "OPTIONS"})
# Who acts before a staff session is known: sign-in attempts and the readiness probe.
STAFF_API: Final = Actor(kind="system", audit_id="staff-api")


@dataclass(frozen=True)
class ApiServices:
    settings: Settings
    session_factory: async_sessionmaker[AsyncSession]
    auth: StaffAuthService  # Phase 1 sign-in and its sessions, tenant 1 only
    staff: StaffAuth
    directory: StaffDirectory
    lifecycle: StaffLifecycle
    invitations: Invitations
    entitlements: Entitlements
    ops: StaffOpsService
    admin: AdminService
    login_limiter: RateLimiter
    tenant_settings: TenantSettings
    branches: Branches
    departments: Departments


def services(request: Request) -> ApiServices:
    api_services: ApiServices = request.app.state.services
    return api_services


async def tenant_one_request(request: Request) -> AsyncIterator[None]:
    """Release N0 (data LLD 4.5): the readiness probe runs as tenant 1, for it has no session to ask."""
    with tenant_one_scope(route_label(request), source="staff", actor=STAFF_API):
        yield


def _session_error(message: str, reason: str) -> ApiError:
    """401 that also removes the cookie, so the browser stops sending a dead session (P3-S01-AC3)."""
    cleared = Response()
    cleared.delete_cookie(SESSION_COOKIE, path="/", httponly=True, samesite="lax")
    return ApiError(
        401,
        ResultCode.UNAUTHENTICATED,
        message,
        {"reason": reason},
        headers={"Set-Cookie": cleared.headers["set-cookie"]},
    )


def _counts_as_activity(request: Request) -> bool:
    """False for a route declared `activity=False`: the server decides it, never a header the client sends."""
    spec = spec_of(request.scope.get("endpoint"))
    return spec is None or spec.activity


async def current_staff(
    request: Request, api: Annotated[ApiServices, Depends(services)]
) -> AsyncIterator[StaffPrincipal]:
    """The signed-in person. The rest of the request runs in the tenant of their session row (P2-S02-T04)."""
    token = request.cookies.get(SESSION_COOKIE)
    if not token:
        raise HTTPException(401, "Please sign in.")
    # Polling and event streams are not activity: otherwise a screen left open never reaches the idle limit.
    touch = request.method not in SAFE_METHODS or (
        request.headers.get(BACKGROUND_HEADER) != "1" and _counts_as_activity(request)
    )
    route = route_label(request)
    with bind_entry_point(route):
        if is_platform_session(token):
            principal = await api.staff.authenticate(token, touch=touch)
        else:
            with tenant_one_scope(route, source="staff", actor=STAFF_API):
                principal = await api.auth.authenticate(token, touch=touch)
        if principal is None:
            raise _session_error("Your session has ended. Please sign in again.", "session_ended")
        # `app.actor` and audit rows name this person (data LLD 2.4).
        with tenant_scope(staff_context(principal.tenant_id, principal.user_id)):
            if TENANT_HEADER in request.headers or "tenant_id" in request.query_params:
                log.warning("tenant_override_attempt", route=route, client_ip=client_key(request))
            if request.method not in SAFE_METHODS and not csrf_matches(
                token, request.headers.get(CSRF_HEADER)
            ):
                raise ApiError(
                    403,
                    "FORBIDDEN",
                    "This request is missing a valid security token. Please reload the page.",
                    {"reason": "csrf"},
                )
            yield principal


Api = Annotated[ApiServices, Depends(services)]
Staff = Annotated[StaffPrincipal, Depends(current_staff)]
