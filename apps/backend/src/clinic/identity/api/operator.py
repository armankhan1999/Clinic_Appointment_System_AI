"""`/api/ops/v1/auth/*`: operator sign-in to the operations console, the session and logout (backend LLD 7.5;
P3-S08-T03; D-69, D-71).

Until the operator Cognito pool exists, the local adapter of D-69 stands in for its login and callback: POST
/auth/login checks the password and emails a code, POST /auth/login/verify proves the code and sets the
session cookie. Signing in again (with the code) replaces the session; that is the re-authentication the
pool's prompt=login gives. Every step is a JSON POST, which a page of another site cannot send without CORS.
"""

from collections.abc import AsyncIterator
from dataclasses import dataclass
from datetime import UTC, datetime
from typing import Annotated, Final
from uuid import UUID

from fastapi import APIRouter, Depends, Request, Response
from pydantic import Field

from clinic.agent.rate_limit import RateLimiter
from clinic.identity.app.operator_access import (
    Client,
    CodeSent,
    OperatorAccess,
    OperatorPrincipal,
)
from clinic.identity.domain.operator_sign_in import (
    CODE_DIGITS,
    MAX_USER_AGENT,
    RESEND_AFTER,
    SESSION_IDLE,
    csrf_matches,
    csrf_token_for,
)
from clinic.identity.domain.sign_in import MAX_EMAIL_LENGTH, normalise_email
from clinic.shared.api.client import client_key
from clinic.shared.api.endpoint import endpoint
from clinic.shared.api.routing import StrictRoute
from clinic.shared.api.schemas import Identifier, PlainText, RequestBody
from clinic.shared.errors import (
    FieldProblem,
    Forbidden,
    RateLimited,
    ServiceUnavailableError,
    Unauthenticated,
    ValidationProblem,
)
from clinic.shared.observability import bind_entry_point
from clinic.shared.passwords import MAX_PASSWORD_LENGTH
from clinic.shared.problems import route_label

# __Host-: Secure, Path=/ and no Domain, so no sibling host can plant or read it (backend LLD 7.1).
OPS_SESSION_COOKIE: Final = "__Host-ops_session"
CSRF_HEADER: Final = "X-CSRF-Token"
SAFE_METHODS: Final = frozenset({"GET", "HEAD", "OPTIONS"})
SIGN_IN_AGAIN: Final = "Your session has ended. Please sign in again."
SESSION_ENDED: Final = "session_ended"  # the reason that tells the app to clear the cookie
NOT_CONFIGURED: Final = "Operator sign-in is not set up on this server."
# Class A (backend LLD 7.2): ten sign-in requests per minute and address, on top of the lock per email.
SIGN_IN_ATTEMPTS_PER_MINUTE: Final = 10


@dataclass(frozen=True)
class OpsApiServices:
    """`access` is None while the server has no passwords for the two operator roles."""

    access: OperatorAccess | None
    limiter: RateLimiter


def _services(request: Request) -> OpsApiServices:
    services: OpsApiServices = request.app.state.services
    return services


def _access(services: Annotated[OpsApiServices, Depends(_services)]) -> OperatorAccess:
    if services.access is None:
        raise ServiceUnavailableError(NOT_CONFIGURED)
    return services.access


OpsServices = Annotated[OpsApiServices, Depends(_services)]
Access = Annotated[OperatorAccess, Depends(_access)]


async def current_operator(request: Request, access: Access) -> AsyncIterator[OperatorPrincipal]:
    """The operator of the session cookie, with the CSRF token checked on every write."""
    token = request.cookies.get(OPS_SESSION_COOKIE)
    if not token:
        raise Unauthenticated("Please sign in.")
    with bind_entry_point(route_label(request)):
        principal = await access.authenticate(token)
        if principal is None:
            raise Unauthenticated(SIGN_IN_AGAIN, reason=SESSION_ENDED)
        if request.method not in SAFE_METHODS and not csrf_matches(token, request.headers.get(CSRF_HEADER)):
            raise Forbidden(
                "This request is missing a valid security token. Please reload the page.", reason="csrf"
            )
        yield principal


Operator = Annotated[OperatorPrincipal, Depends(current_operator)]

router = APIRouter(prefix="/auth", tags=["operator auth"], route_class=StrictRoute)


class LoginIn(RequestBody):
    email: PlainText = Field(min_length=3, max_length=MAX_EMAIL_LENGTH)
    password: str = Field(min_length=1, max_length=MAX_PASSWORD_LENGTH)


class ResendIn(RequestBody):
    attempt_id: Identifier


class VerifyIn(RequestBody):
    attempt_id: Identifier
    code: str = Field(max_length=CODE_DIGITS, pattern=rf"^[0-9]{{{CODE_DIGITS}}}$")


@dataclass(frozen=True)
class CodeSentOut:
    """Seconds, so a browser with a wrong clock still counts down correctly."""

    attempt_id: UUID
    expires_in_seconds: int
    resend_in_seconds: int


@dataclass(frozen=True)
class OperatorOut:
    id: UUID
    email: str
    display_name: str
    role: str


@dataclass(frozen=True)
class GrantOut:
    id: UUID
    tenant_id: UUID
    scope: str
    expires_at: datetime


@dataclass(frozen=True)
class OperatorSessionOut:
    operator: OperatorOut
    csrf_token: str
    expires_at: datetime
    mfa_at: datetime
    idle_timeout_seconds: int
    active_grants: list[GrantOut]


def _client(request: Request) -> Client:
    return Client(client_key(request), request.headers.get("User-Agent", "")[:MAX_USER_AGENT] or None)


def _limit(services: OpsApiServices, request: Request) -> None:
    if services.limiter.check(client_key(request)) != "ok":
        raise RateLimited("Too many sign-in attempts. Please wait a minute.")


def _code_sent(sent: CodeSent) -> CodeSentOut:
    remaining = (sent.expires_at - datetime.now(UTC)).total_seconds()
    return CodeSentOut(sent.attempt_id, max(0, round(remaining)), int(RESEND_AFTER.total_seconds()))


async def _session_out(
    access: OperatorAccess, principal: OperatorPrincipal, token: str
) -> OperatorSessionOut:
    grants = await access.active_grants(principal)
    return OperatorSessionOut(
        operator=OperatorOut(principal.operator_id, principal.email, principal.display_name, principal.role),
        csrf_token=csrf_token_for(token),
        expires_at=principal.expires_at,
        mfa_at=principal.mfa_at,
        idle_timeout_seconds=int(SESSION_IDLE.total_seconds()),
        active_grants=[GrantOut(g.grant_id, g.tenant_id, g.scope, g.expires_at) for g in grants],
    )


def clear_session_cookie(response: Response) -> None:
    response.delete_cookie(OPS_SESSION_COOKIE, path="/", secure=True, httponly=True, samesite="strict")


@router.post("/login")
@endpoint(auth="public", entitlement=None, idempotency="none", rate_limit="A")
async def login(body: LoginIn, request: Request, services: OpsServices, access: Access) -> CodeSentOut:
    """Checks the password and emails the code; the same answer for an unknown email and a wrong password."""
    _limit(services, request)
    email = normalise_email(body.email)
    if email is None:
        raise ValidationProblem(
            "Please check your email address.",
            [FieldProblem("/email", "invalid_email", "Enter an email address, such as asha@slotsense.ai.")],
        )
    return _code_sent(await access.begin_login(email, body.password, _client(request)))


@router.post("/login/resend")
@endpoint(auth="public", entitlement=None, idempotency="none", rate_limit="A")
async def resend(body: ResendIn, request: Request, services: OpsServices, access: Access) -> CodeSentOut:
    _limit(services, request)
    return _code_sent(await access.resend_code(body.attempt_id, _client(request)))


@router.post("/login/verify")
@endpoint(auth="public", entitlement=None, idempotency="none", rate_limit="A")
async def verify(
    body: VerifyIn, request: Request, response: Response, services: OpsServices, access: Access
) -> OperatorSessionOut:
    """On the right code: a new session, its cookie and its CSRF token."""
    _limit(services, request)
    signed_in = await access.complete_login(
        body.attempt_id,
        body.code,
        _client(request),
        previous_token=request.cookies.get(OPS_SESSION_COOKIE),
    )
    principal = signed_in.principal
    left = (principal.expires_at - datetime.now(UTC)).total_seconds()
    response.set_cookie(
        OPS_SESSION_COOKIE,
        signed_in.token,
        max_age=max(0, int(left)),
        httponly=True,
        secure=True,
        samesite="strict",
        path="/",
    )
    return await _session_out(access, principal, signed_in.token)


@router.post("/logout", status_code=204)
@endpoint(auth="ops", entitlement=None, idempotency="state", rate_limit="W")
async def logout(request: Request, response: Response, _: Operator, access: Access) -> None:
    await access.logout(request.cookies.get(OPS_SESSION_COOKIE, ""))
    clear_session_cookie(response)


@router.get("/me")
@endpoint(auth="ops", entitlement=None, idempotency="none", rate_limit="R")
async def me(request: Request, principal: Operator, access: Access) -> OperatorSessionOut:
    return await _session_out(access, principal, request.cookies.get(OPS_SESSION_COOKIE, ""))
