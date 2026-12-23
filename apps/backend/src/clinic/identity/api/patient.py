"""Patient one-time codes and the session of the patient web app (P8-S03; backend LLD 7.4; frontend LLD 12.9).

Rate-limit classes (backend LLD 7.2) are declared on each route as `x-rate-limit-class` until the limiter of
P2-S08-T02 enforces them: O for the code endpoints, P for the session. The patient API is not served to the
public before that limiter exists.
"""

from collections.abc import AsyncIterator
from dataclasses import dataclass
from datetime import UTC, datetime
from typing import Annotated, Final, Literal
from uuid import UUID

from fastapi import APIRouter, Depends, Request, Response
from pydantic import Field

from clinic.identity.app.patient_sessions import ChallengeSent, PatientPrincipal, patient_context
from clinic.identity.app.staff_auth import Client
from clinic.identity.domain.patient_otp import (
    CODE_DIGITS,
    SESSION_ABSOLUTE,
    NotAMobileNumberError,
    mobile_number,
)
from clinic.platform.api.patient import Api, Tenant
from clinic.services.staff_auth import csrf_matches, csrf_token_for
from clinic.shared.api.client import client_key
from clinic.shared.api.endpoint import endpoint
from clinic.shared.api.routing import StrictRoute
from clinic.shared.api.schemas import Identifier, PlainText, RequestBody
from clinic.shared.errors import FieldProblem, Forbidden, Unauthenticated, ValidationProblem
from clinic.shared.tenancy import current_tenant, tenant_scope

# __Host-: Secure, Path=/ and no Domain, so the cookie is bound to the exact tenant host (frontend LLD 12.9).
PATIENT_SESSION_COOKIE: Final = "__Host-ss_pt"
CSRF_HEADER: Final = "X-CSRF-Token"
BACKGROUND_HEADER: Final = "X-Background-Refresh"
SAFE_METHODS: Final = frozenset({"GET", "HEAD", "OPTIONS"})
MAX_PHONE_LENGTH: Final = 20
SIGN_IN_AGAIN: Final = "Please confirm your mobile number to continue."


def rate_class(name: Literal["O", "P", "M", "R", "W"]) -> dict[str, object]:
    """The route's rate-limit class in its OpenAPI operation (backend LLD 7.2)."""
    return {"x-rate-limit-class": name}


def client_of(request: Request) -> Client:
    return Client(client_key(request), request.headers.get("User-Agent", "")[:300] or None)


async def current_patient(request: Request, tenant: Tenant, api: Api) -> AsyncIterator[PatientPrincipal]:
    """The signed-in account holder of this host's tenant. The rest of the request acts as that holder."""
    token = request.cookies.get(PATIENT_SESSION_COOKIE)
    if not token:
        raise Unauthenticated(SIGN_IN_AGAIN)
    # Polling is not activity: otherwise a page left open never reaches the idle limit.
    touch = request.method not in SAFE_METHODS or request.headers.get(BACKGROUND_HEADER) != "1"
    principal = await api.patient_sessions.authenticate(token, touch=touch)
    if principal is None:
        raise Unauthenticated(SIGN_IN_AGAIN)
    if request.method not in SAFE_METHODS and not csrf_matches(token, request.headers.get(CSRF_HEADER)):
        raise Forbidden(
            "This request is missing a valid security token. Please reload the page.", reason="csrf"
        )
    with tenant_scope(patient_context(current_tenant(), principal.account_holder_id)):
        yield principal


PatientSession = Annotated[PatientPrincipal, Depends(current_patient)]

router = APIRouter(route_class=StrictRoute, tags=["patient session"])


class ChallengeIn(RequestBody):
    phone: PlainText = Field(min_length=10, max_length=MAX_PHONE_LENGTH)
    # SMS when the patient asks for it after waiting for WhatsApp (frontend LLD 12.9).
    channel: Literal["whatsapp", "sms"] = "whatsapp"


class VerifyIn(RequestBody):
    phone: PlainText = Field(min_length=10, max_length=MAX_PHONE_LENGTH)
    code: str = Field(max_length=CODE_DIGITS, pattern=rf"^[0-9]{{{CODE_DIGITS}}}$")


@dataclass(frozen=True)
class ChallengeOut:
    """Seconds, so a phone with a wrong clock still counts down correctly."""

    challenge_id: UUID
    expires_in_seconds: int
    channel: str
    destination_last4: str


@dataclass(frozen=True)
class SessionOut:
    csrf_token: str
    phone_last4: str | None
    locale: str
    persons: list[str]
    expires_in_seconds: int


def phone_number(raw: str) -> str:
    try:
        return mobile_number(raw)
    except NotAMobileNumberError:
        raise ValidationProblem(
            "Please check the mobile number.",
            [FieldProblem("/phone", "invalid_phone", "Enter a 10-digit mobile number.")],
        ) from None


def _seconds_until(moment: datetime) -> int:
    return max(0, round((moment - datetime.now(UTC)).total_seconds()))


async def _session_out(api: Api, principal: PatientPrincipal, token: str) -> SessionOut:
    summary = await api.patient_sessions.summary(principal)
    return SessionOut(
        csrf_token=csrf_token_for(token),
        phone_last4=summary.phone_last4,
        locale=summary.locale,
        persons=list(summary.person_names),
        expires_in_seconds=_seconds_until(principal.expires_at),
    )


@router.post("/otp/challenges", status_code=201, openapi_extra=rate_class("O"))
@endpoint(auth="public", entitlement=None, idempotency="none", rate_limit="O")
async def request_code(body: ChallengeIn, request: Request, tenant: Tenant, api: Api) -> ChallengeOut:
    """Send a sign-in code; the same answer whether or not the number is known (P8-S03-AC1)."""
    sent = await api.patient_sessions.send_code(
        phone_number(body.phone),
        "patient_login",
        client_of(request),
        locale=tenant.default_locale,
        first=body.channel,
    )
    return challenge_out(sent)


def challenge_out(sent: ChallengeSent) -> ChallengeOut:
    return ChallengeOut(
        sent.challenge_id, _seconds_until(sent.expires_at), sent.channel, sent.destination_last4
    )


@router.post("/otp/challenges/{challenge_id}/verify", openapi_extra=rate_class("O"))
@endpoint(auth="public", entitlement=None, idempotency="none", rate_limit="O")
async def verify_code(
    challenge_id: Identifier, body: VerifyIn, request: Request, response: Response, tenant: Tenant, api: Api
) -> SessionOut:
    """On a right code: the session cookie and a CSRF token (P8-S03-AC3)."""
    signed_in = await api.patient_sessions.sign_in(
        challenge_id, body.code, phone_number(body.phone), client_of(request)
    )
    with tenant_scope(patient_context(current_tenant(), signed_in.principal.account_holder_id)):
        out = await _session_out(api, signed_in.principal, signed_in.token)
    response.set_cookie(
        PATIENT_SESSION_COOKIE,
        signed_in.token,
        max_age=int(SESSION_ABSOLUTE.total_seconds()),
        httponly=True,
        secure=True,
        samesite="lax",
        path="/",
    )
    return out


@router.get("/session", openapi_extra=rate_class("P"))
@endpoint(auth="patient", entitlement=None, idempotency="none", rate_limit="P")
async def get_session(request: Request, principal: PatientSession, api: Api) -> SessionOut:
    return await _session_out(api, principal, request.cookies.get(PATIENT_SESSION_COOKIE, ""))


@router.post("/session/logout", status_code=204, openapi_extra=rate_class("P"))
@endpoint(auth="patient", entitlement=None, idempotency="state", rate_limit="P")
async def logout(request: Request, response: Response, principal: PatientSession, api: Api) -> None:
    await api.patient_sessions.sign_out(principal, client_of(request))
    response.delete_cookie(PATIENT_SESSION_COOKIE, path="/", secure=True, httponly=True, samesite="lax")
