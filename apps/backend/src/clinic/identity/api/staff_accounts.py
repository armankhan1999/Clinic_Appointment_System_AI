"""What an administrator does to a staff account, and the invitation page (backend LLD 7.3; P3-S02-T04,
P3-S03-T01, P3-S06-T02, P3-S07-T01)."""

from dataclasses import dataclass
from datetime import datetime
from typing import Annotated
from uuid import UUID

from fastapi import APIRouter, Request, Response
from pydantic import Field

from clinic.api.deps import Api
from clinic.identity.api.deps import requires
from clinic.identity.api.staff import SessionItemOut, limit_sign_in, session_items
from clinic.identity.api.staff_members import MAX_ROLES_PER_PERSON, AssignmentIn, StaffMemberOut, member_out
from clinic.identity.app.access import StaffPrincipal
from clinic.identity.domain.grants import Assignment
from clinic.identity.domain.invitation import TOKEN_CHARS
from clinic.identity.domain.permissions import Permission
from clinic.identity.domain.sign_in import MAX_EMAIL_LENGTH, normalise_email
from clinic.shared.api.concurrency import etag
from clinic.shared.api.endpoint import endpoint
from clinic.shared.api.routing import StrictRoute
from clinic.shared.api.schemas import PlainText, RequestBody
from clinic.shared.errors import FieldProblem, ValidationProblem
from clinic.shared.passwords import MAX_PASSWORD_LENGTH, MIN_PASSWORD_LENGTH

router = APIRouter(tags=["staff"], route_class=StrictRoute)

StaffManager = Annotated[StaffPrincipal, requires(Permission.STAFF_MANAGE)]


class InviteIn(RequestBody):
    email: PlainText = Field(min_length=3, max_length=MAX_EMAIL_LENGTH)
    display_name: PlainText = Field(min_length=1, max_length=80)
    roles: list[AssignmentIn] = Field(min_length=1, max_length=MAX_ROLES_PER_PERSON)


class InviteAgainIn(RequestBody):
    """The address only the first time, or to correct it."""

    email: PlainText | None = Field(default=None, min_length=3, max_length=MAX_EMAIL_LENGTH)


class InvitationIn(RequestBody):
    token: str = Field(max_length=TOKEN_CHARS)


class AcceptIn(InvitationIn):
    password: str = Field(min_length=MIN_PASSWORD_LENGTH, max_length=MAX_PASSWORD_LENGTH)


@dataclass(frozen=True)
class InvitedOut:
    staff_id: UUID
    expires_at: datetime


@dataclass(frozen=True)
class InvitationOut:
    """What the page shows before a password is typed. The address is the one the link was sent to."""

    hospital: str
    display_name: str
    email: str
    expires_at: datetime


@dataclass(frozen=True)
class SessionsOut:
    items: list[SessionItemOut]


def _address(text: str) -> str:
    email = normalise_email(text)
    if email is None:
        raise ValidationProblem(
            "Please check the email address.",
            [FieldProblem("/email", "invalid_email", "Enter an email address, such as asha@hospital.in.")],
        )
    return email


# --- an administrator and a colleague ---


@router.post("/staff/invitations", status_code=201)
@endpoint(auth="staff", entitlement=None, idempotency="natural", rate_limit="M")
async def invite(body: InviteIn, principal: StaffManager, api: Api) -> InvitedOut:
    """A new account with its roles. One address is one account per hospital, so a repeated call creates
    nothing and answers 409."""
    roles = [Assignment(each.role, each.branch_id, each.department_id) for each in body.roles]
    staff_id, expires_at = await api.lifecycle.invite_new(
        principal, _address(body.email), body.display_name, roles
    )
    return InvitedOut(staff_id, expires_at)


@router.post("/staff/{staff_id}/invitations/resend")
@endpoint(auth="staff", entitlement=None, idempotency="natural", rate_limit="M")
async def invite_again(staff_id: UUID, body: InviteAgainIn, principal: StaffManager, api: Api) -> InvitedOut:
    email = None if body.email is None else _address(body.email)
    return InvitedOut(staff_id, await api.lifecycle.invite_again(principal, staff_id, email))


@router.get("/staff/{staff_id}/sessions")
@endpoint(auth="staff", entitlement=None, idempotency="none", rate_limit="R")
async def staff_sessions(staff_id: UUID, principal: StaffManager, api: Api) -> SessionsOut:
    return SessionsOut(session_items(await api.lifecycle.sessions_of(principal, staff_id), principal))


@router.delete("/staff/{staff_id}/sessions", status_code=204)
@endpoint(auth="staff", entitlement=None, idempotency="state", rate_limit="M")
async def end_staff_sessions(staff_id: UUID, principal: StaffManager, api: Api) -> None:
    await api.lifecycle.end_sessions_of(principal, staff_id)


@router.post("/staff/{staff_id}/mfa-reset")
@endpoint(auth="staff", entitlement=None, idempotency="state", rate_limit="M")
async def reset_mfa(staff_id: UUID, response: Response, principal: StaffManager, api: Api) -> StaffMemberOut:
    member = await api.lifecycle.reset_mfa(principal, staff_id)
    response.headers["ETag"] = etag(member.version)
    return member_out(member)


@router.post("/staff/{staff_id}/deactivate")
@endpoint(auth="staff", entitlement=None, idempotency="state", rate_limit="M")
async def deactivate(staff_id: UUID, response: Response, principal: StaffManager, api: Api) -> StaffMemberOut:
    member = await api.lifecycle.deactivate(principal, staff_id)
    response.headers["ETag"] = etag(member.version)
    return member_out(member)


# --- the invited person, who has no session yet ---


@router.post("/auth/invitations/look")
@endpoint(auth="public", entitlement=None, idempotency="none", rate_limit="A")
async def look_at_invitation(body: InvitationIn, request: Request, api: Api) -> InvitationOut:
    """A POST, so the token stays out of URLs and their logs."""
    limit_sign_in(api, request)
    found = await api.invitations.look(body.token)
    return InvitationOut(found.hospital, found.display_name, found.email, found.expires_at)


@router.post("/auth/invitations/accept", status_code=204)
@endpoint(auth="public", entitlement=None, idempotency="state", rate_limit="A")
async def accept_invitation(body: AcceptIn, request: Request, api: Api) -> None:
    """Sets the password and opens no session: the next step is a normal sign-in with a code."""
    limit_sign_in(api, request)
    await api.invitations.accept(body.token, body.password)
