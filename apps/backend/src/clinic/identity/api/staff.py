"""`/api/v1/auth/*`: staff sign-in with an email code, the session, and the hospital it works in (backend LLD
7.3; P3-S01, P3-S02, P2-S02-T05). The Phase 1 username sign-in stays here until LEGACY_PASSWORD_LOGIN is off.

The codes and the session live behind JSON bodies, which a page of another site cannot send without CORS, so a
foreign form can neither start nor finish a sign-in in somebody's browser.
"""

from dataclasses import dataclass
from datetime import UTC, datetime
from uuid import UUID

from fastapi import APIRouter, Request, Response
from pydantic import Field

from clinic.api.deps import SESSION_COOKIE, STAFF_API, Api, ApiServices, Staff
from clinic.api.errors import ApiError
from clinic.domain.results import ResultCode
from clinic.identity.app.access import StaffPrincipal
from clinic.identity.app.ports import CodeSent
from clinic.identity.app.staff_auth import Client, staff_context
from clinic.identity.domain.sign_in import (
    CODE_DIGITS,
    MAX_EMAIL_LENGTH,
    RESEND_AFTER,
    SESSION_ABSOLUTE,
    is_platform_session,
    normalise_email,
)
from clinic.identity.infra.staff_sessions import OpenSession
from clinic.services.staff_auth import LoginResult, csrf_token_for
from clinic.shared.api.client import client_key
from clinic.shared.api.endpoint import endpoint
from clinic.shared.api.routing import StrictRoute
from clinic.shared.api.schemas import Identifier, PlainText, RequestBody
from clinic.shared.errors import FieldProblem, LegacyLoginDisabled, RateLimited, ValidationProblem
from clinic.shared.passwords import MAX_PASSWORD_LENGTH
from clinic.shared.problems import route_label
from clinic.shared.tenancy import tenant_one_scope, tenant_scope

router = APIRouter(prefix="/auth", tags=["auth"], route_class=StrictRoute)


class LoginIn(RequestBody):
    """A work email, or a Phase 1 username; never both."""

    email: PlainText | None = Field(default=None, min_length=3, max_length=MAX_EMAIL_LENGTH)
    username: PlainText | None = Field(default=None, min_length=1, max_length=80)
    password: str = Field(min_length=1, max_length=MAX_PASSWORD_LENGTH)


class ResendIn(RequestBody):
    attempt_id: Identifier


class VerifyIn(RequestBody):
    attempt_id: Identifier
    code: str = Field(max_length=CODE_DIGITS, pattern=rf"^[0-9]{{{CODE_DIGITS}}}$")


class SwitchTenantIn(RequestBody):
    tenant_id: Identifier


@dataclass(frozen=True)
class StaffUserOut:
    id: UUID
    username: str
    display_name: str
    role: str
    active: bool


@dataclass(frozen=True)
class CodeSentOut:
    """The password was right and a code is on its way. Seconds, so a browser with a wrong clock still counts
    down correctly."""

    attempt_id: UUID
    expires_in_seconds: int
    resend_in_seconds: int


@dataclass(frozen=True)
class TenantOut:
    id: UUID
    name: str


@dataclass(frozen=True)
class DepartmentOut:
    id: UUID
    name: str


@dataclass(frozen=True)
class BranchOut:
    id: UUID
    name: str
    departments: list[DepartmentOut]


@dataclass(frozen=True)
class ScopeOut:
    """One role. Without a branch it reaches every branch."""

    role: str
    branch_id: UUID | None
    department_id: UUID | None


@dataclass(frozen=True)
class SessionItemOut:
    """One browser. `device` is empty for a browser without a known name; a city is never guessed."""

    id: UUID
    device: str | None
    signed_in_at: datetime
    last_seen_at: datetime
    current: bool


@dataclass(frozen=True)
class SessionListOut:
    items: list[SessionItemOut]


@dataclass(frozen=True)
class SessionOut:
    user: StaffUserOut
    csrf_token: str
    tenant: TenantOut
    tenants: list[TenantOut]
    branches: list[BranchOut]
    permissions: list[str]
    scopes: list[ScopeOut]
    entitlements: list[str]
    # P2-S07-AC2: every plan switch as on, not_in_plan or off_by_admin
    features: dict[str, str]


def session_items(sessions: list[OpenSession], principal: StaffPrincipal) -> list[SessionItemOut]:
    return [
        SessionItemOut(
            each.id, each.device, each.signed_in_at, each.last_seen_at, each.id == principal.session_id
        )
        for each in sessions
    ]


def _client(request: Request) -> Client:
    return Client(client_key(request), request.headers.get("User-Agent", "")[:300] or None)


def limit_sign_in(api: ApiServices, request: Request) -> None:
    """Class A (backend LLD 7.2): ten sign-in requests per minute and address, on top of the account lock."""
    if api.login_limiter.check(client_key(request)) != "ok":
        raise RateLimited("Too many sign-in attempts. Please wait a minute.")


def _set_session(response: Response, api: ApiServices, token: str, seconds: float) -> None:
    response.set_cookie(
        SESSION_COOKIE,
        token,
        max_age=int(seconds),
        httponly=True,
        samesite="lax",
        secure=api.settings.env == "production",
        path="/",
    )


async def _session(api: ApiServices, principal: StaffPrincipal, token: str) -> SessionOut:
    with tenant_scope(staff_context(principal.tenant_id, principal.user_id)):
        workplace = await api.staff.workplace(principal)
        entitlements = await api.entitlements.enabled()
        features = await api.tenant_settings.feature_states()
    here = TenantOut(workplace.tenant_id, workplace.name)
    return SessionOut(
        user=StaffUserOut(
            principal.user_id, principal.username, principal.display_name, principal.role, True
        ),
        csrf_token=csrf_token_for(token),
        tenant=here,
        tenants=[TenantOut(each.tenant_id, each.name) for each in workplace.tenants] or [here],
        branches=[
            BranchOut(each.id, each.name, [DepartmentOut(d.id, d.name) for d in each.departments])
            for each in workplace.branches
        ],
        permissions=sorted(principal.access.permissions),
        scopes=[
            ScopeOut(grant.role, grant.branch_id, grant.department_id) for grant in principal.access.grants
        ],
        entitlements=entitlements,
        features=dict(features),
    )


def _code_sent(sent: CodeSent) -> CodeSentOut:
    remaining = (sent.expires_at - datetime.now(UTC)).total_seconds()
    return CodeSentOut(sent.attempt_id, max(0, round(remaining)), int(RESEND_AFTER.total_seconds()))


@router.post("/login")
@endpoint(auth="public", entitlement=None, idempotency="none", rate_limit="A")
async def login(body: LoginIn, request: Request, response: Response, api: Api) -> SessionOut | CodeSentOut:
    """With an email: checks the password and sends the code. With a Phase 1 username: signs in."""
    if (body.email is None) == (body.username is None):
        raise ValidationProblem(
            "Send an email or a username.", [FieldProblem("/email", "required", "Enter your work email.")]
        )
    if body.username is not None:
        return await _legacy_login(body.username, body.password, request, response, api)
    limit_sign_in(api, request)
    email = normalise_email(body.email or "")
    if email is None:
        raise ValidationProblem(
            "Please check your email address.",
            [FieldProblem("/email", "invalid_email", "Enter an email address, such as asha@hospital.in.")],
        )
    return _code_sent(await api.staff.begin_login(email, body.password, _client(request)))


@router.post("/login/resend")
@endpoint(auth="public", entitlement=None, idempotency="none", rate_limit="A")
async def resend(body: ResendIn, request: Request, api: Api) -> CodeSentOut:
    limit_sign_in(api, request)
    return _code_sent(await api.staff.resend_code(body.attempt_id, _client(request)))


@router.post("/login/verify")
@endpoint(auth="public", entitlement=None, idempotency="none", rate_limit="A")
async def verify(body: VerifyIn, request: Request, response: Response, api: Api) -> SessionOut:
    limit_sign_in(api, request)
    signed_in = await api.staff.complete_login(body.attempt_id, body.code, _client(request))
    session = await _session(api, signed_in.principal, signed_in.token)
    _set_session(response, api, signed_in.token, SESSION_ABSOLUTE.total_seconds())
    return session


async def _legacy_login(
    username: str, password: str, request: Request, response: Response, api: ApiServices
) -> SessionOut:
    if not api.settings.legacy_password_login:
        raise LegacyLoginDisabled("Please sign in with your work email.")
    if api.login_limiter.check(client_key(request)) != "ok":
        raise ApiError(429, ResultCode.RATE_LIMITED, "Too many sign-in attempts. Please wait a minute.")
    with tenant_one_scope(route_label(request), source="staff", actor=STAFF_API):
        result: LoginResult = await api.auth.login(username, password)
    if result.code is ResultCode.ACCOUNT_LOCKED and result.locked_until is not None:
        raise ApiError(
            423,
            ResultCode.ACCOUNT_LOCKED,
            "This account is locked after too many failed attempts. Please try again later.",
            {"locked_until": result.locked_until.isoformat()},
        )
    if result.code is not ResultCode.OK or result.principal is None or result.session_token is None:
        raise ApiError(401, ResultCode.UNAUTHENTICATED, "Wrong username or password.")
    session = await _session(api, result.principal, result.session_token)
    _set_session(response, api, result.session_token, SESSION_ABSOLUTE.total_seconds())
    return session


@router.post("/logout", status_code=204)
@endpoint(auth="staff", entitlement=None, idempotency="state", rate_limit="W")
async def logout(request: Request, response: Response, principal: Staff, api: Api) -> None:
    if is_platform_session(request.cookies.get(SESSION_COOKIE, "")):
        await api.staff.logout(principal)
    else:
        await api.auth.logout(principal.session_id)
    response.delete_cookie(SESSION_COOKIE, path="/")


@router.get("/me")
@endpoint(auth="staff", entitlement=None, idempotency="none", rate_limit="R")
async def me(request: Request, principal: Staff, api: Api) -> SessionOut:
    return await _session(api, principal, request.cookies.get(SESSION_COOKIE, ""))


@router.post("/session/tenant")
@endpoint(auth="staff", entitlement=None, idempotency="state", rate_limit="W")
async def switch_tenant(
    body: SwitchTenantIn, request: Request, response: Response, principal: Staff, api: Api
) -> SessionOut:
    """Moves the session to another hospital of the same person: new cookie, new CSRF token (P2-S02-AC4)."""
    token = request.cookies.get(SESSION_COOKIE, "")
    switched = await api.staff.switch_tenant(principal, token, body.tenant_id)
    session = await _session(api, switched.principal, switched.token)
    facts = switched.principal.session
    left = (facts.expires_at - datetime.now(UTC)).total_seconds() if facts else 0
    _set_session(response, api, switched.token, max(0, left))
    return session


@router.get("/sessions")
@endpoint(auth="staff", entitlement=None, idempotency="none", rate_limit="R")
async def my_sessions(principal: Staff, api: Api) -> SessionListOut:
    return SessionListOut(session_items(await api.staff.open_sessions(principal), principal))


@router.delete("/sessions/{session_id}", status_code=204)
@endpoint(auth="staff", entitlement=None, idempotency="state", rate_limit="W")
async def end_my_session(session_id: UUID, response: Response, principal: Staff, api: Api) -> None:
    await api.staff.end_session(principal, session_id)
    if session_id == principal.session_id:
        response.delete_cookie(SESSION_COOKIE, path="/")


@router.post("/sessions/revoke-all", status_code=204)
@endpoint(auth="staff", entitlement=None, idempotency="state", rate_limit="W")
async def end_all_my_sessions(response: Response, principal: Staff, api: Api) -> None:
    """Sign out everywhere, this browser included."""
    await api.staff.end_session(principal, None)
    response.delete_cookie(SESSION_COOKIE, path="/")
