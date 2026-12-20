"""Staff sign-in with an email code, and the sessions behind the cookie (P3-S01, P3-S02, P2-S02; D-69).

The tenant of a request comes from its session row only. A session token is made here at every sign-in and
every switch and stored as a hash, so a token planted before a sign-in is worth nothing afterwards.
"""

import hashlib
import uuid
from dataclasses import dataclass, field
from typing import Final
from uuid import UUID

import structlog
from sqlalchemy import func, select, update

from clinic.db.models import ClinicSettings, StaffUser
from clinic.identity.app.access import SessionFacts, StaffPrincipal
from clinic.identity.app.ports import (
    CodeSent,
    Gone,
    IdentityProvider,
    Locked,
    NewSession,
    Proven,
    Rejected,
    TooManyCodes,
    WrongCode,
)
from clinic.identity.domain.sign_in import new_session_token
from clinic.identity.infra.staff_accounts import SqlStaffAccounts, StaffAccount
from clinic.identity.infra.staff_sessions import OpenSession, SqlStaffSessions, StaffTenant
from clinic.org import contracts as org
from clinic.org.contracts import BranchRef
from clinic.services.audit import AuditService
from clinic.shared.db.unit_of_work import SessionSource, UnitOfWork
from clinic.shared.errors import (
    AccountLocked,
    Forbidden,
    LoginStateInvalid,
    NotFound,
    OtpInvalid,
    RateLimited,
    Unauthenticated,
)
from clinic.shared.events import SESSION_REVOKED
from clinic.shared.observability import new_request_id, request_id_var
from clinic.shared.outbox import DomainEvent
from clinic.shared.tenancy import Actor, TenantContext

log = structlog.get_logger(__name__)

LOCKED: Final = "Sign-in is locked after too many failed attempts. Please try again later."
START_AGAIN: Final = "This sign-in has ended. Please enter your email and password again."


@dataclass(frozen=True, slots=True)
class Client:
    """Where a request came from, for the session list and security events."""

    ip: str | None
    user_agent: str | None


@dataclass(frozen=True, slots=True)
class SignedIn:
    token: str = field(repr=False)
    principal: StaffPrincipal


@dataclass(frozen=True, slots=True)
class Workplace:
    """The hospital the person works in now, and every hospital they may switch to."""

    tenant_id: UUID
    name: str
    tenants: tuple[StaffTenant, ...]
    branches: tuple[BranchRef, ...]  # those the person's roles reach


def token_hash(token: str) -> bytes:
    return hashlib.sha256(token.encode()).digest()


def staff_context(tenant_id: UUID, staff_user_id: UUID) -> TenantContext:
    return TenantContext(
        tenant_id=tenant_id,
        actor=Actor(kind="staff", audit_id=str(staff_user_id)),
        source="staff",
        request_id=request_id_var.get() or new_request_id(),
    )


class StaffAuth:
    def __init__(
        self,
        sessions: SessionSource,
        provider: IdentityProvider,
        store: SqlStaffSessions,
        accounts: SqlStaffAccounts,
    ) -> None:
        self._sessions = sessions
        self._provider = provider
        self._store = store
        self._accounts = accounts

    # --- sign-in ---

    async def begin_login(self, email: str, password: str, client: Client) -> CodeSent:
        match await self._provider.begin(email, password):
            case CodeSent() as sent:
                return sent
            case Rejected():
                raise Unauthenticated("Wrong email or password.")
            case Locked(until):
                raise self._locked(until.isoformat(), client)
            case TooManyCodes():
                raise RateLimited("Too many codes were sent. Please try again in 15 minutes.")

    async def resend_code(self, attempt_id: UUID, client: Client) -> CodeSent:
        match await self._provider.resend(attempt_id):
            case CodeSent() as sent:
                return sent
            case TooManyCodes(retry_at):
                extra = {} if retry_at is None else {"retry_at": retry_at.isoformat()}
                raise RateLimited("No new code can be sent right now.", **extra)
            case Gone():
                raise self._rejected("resend", client)

    async def complete_login(self, attempt_id: UUID, code: str, client: Client) -> SignedIn:
        match await self._provider.verify(attempt_id, code):
            case Proven() as proof:
                return await self._open(proof, client)
            case Locked(until):
                raise self._locked(until.isoformat(), client)
            case WrongCode(_, locked_until) if locked_until is not None:
                raise self._locked(locked_until.isoformat(), client)
            case WrongCode(attempts_left):
                raise OtpInvalid("That code is not right.", attempts_left=attempts_left)
            case Gone():
                raise self._rejected("verify", client)

    async def _open(self, proof: Proven, client: Client) -> SignedIn:
        """A session in the first hospital where the person's account is active; they can switch later."""
        for tenant in await self._store.tenants_of_subject(proof.subject):
            if tenant.status == "closed":
                continue
            async with UnitOfWork(
                self._sessions, staff_context(tenant.tenant_id, tenant.staff_user_id)
            ) as uow:
                account = await self._accounts.load(uow.session, tenant.staff_user_id)
                if account is None or not account.active:
                    continue
                token, session_id = new_session_token(), uuid.uuid7()
                expires_at = await self._provider.open_session(
                    uow.session,
                    proof,
                    NewSession(session_id, account.user_id, token_hash(token), client.ip, client.user_agent),
                )
                if expires_at is None:
                    raise self._rejected("finish", client)
                signed_in: dict[str, object] = {"last_login_at": func.now()}
                if account.mfa_factor is None:
                    # The code proved the mailbox, which is the second factor until P3-S09 (P3-S02-AC1).
                    signed_in |= {"mfa_factor": "email_otp", "mfa_enrolled_at": func.now()}
                    self._audit(uow, account.user_id, "auth.mfa_enrolled", {"factor": "email_otp"})
                await uow.session.execute(
                    update(StaffUser).where(StaffUser.id == account.user_id).values(**signed_in)
                )
                self._audit(uow, account.user_id, "auth.signed_in", {"session_id": str(session_id)})
            facts = SessionFacts("password_otp", expires_at)
            return SignedIn(token, _principal(account, tenant.tenant_id, session_id, facts))
        raise Forbidden("Your account is not active at any hospital. Please ask your administrator.")

    # --- sessions ---

    async def authenticate(self, token: str, *, touch: bool) -> StaffPrincipal | None:
        """Who a cookie belongs to; `touch=False` does not count the request as activity."""
        live = await self._store.resolve(token_hash(token), touch=touch)
        if live is None:
            return None
        async with UnitOfWork(self._sessions, staff_context(live.tenant_id, live.staff_user_id)) as uow:
            account = await self._accounts.load(uow.session, live.staff_user_id)
        if account is None or not account.active:
            return None
        return _principal(account, live.tenant_id, live.session_id, live.facts)

    async def logout(self, principal: StaffPrincipal) -> None:
        async with UnitOfWork(self._sessions, staff_context(principal.tenant_id, principal.user_id)) as uow:
            ended = await self._store.revoke(
                uow.session, principal.user_id, "logout", session_id=principal.session_id
            )
            if ended:
                session_id = str(principal.session_id)
                self._audit(uow, principal.user_id, "auth.signed_out", {"session_id": session_id})

    async def open_sessions(self, principal: StaffPrincipal) -> list[OpenSession]:
        async with UnitOfWork(self._sessions, staff_context(principal.tenant_id, principal.user_id)) as uow:
            return await self._store.open_sessions(uow.session, principal.user_id)

    async def end_session(self, principal: StaffPrincipal, session_id: UUID | None) -> None:
        """End one of the person's own sessions, or with None every one of them."""
        async with UnitOfWork(self._sessions, staff_context(principal.tenant_id, principal.user_id)) as uow:
            ended = await self._store.revoke(uow.session, principal.user_id, "logout", session_id=session_id)
            if not ended and session_id is not None:
                raise NotFound("That session has ended already.")
            args = {"session_id": str(session_id)} if session_id else {"count": str(ended)}
            self._audit(uow, principal.user_id, "session.revoked", args)
            uow.outbox.add(
                DomainEvent.of(
                    SESSION_REVOKED,
                    principal.user_id,
                    {
                        "staff_user_id": principal.user_id,
                        "extent": "all" if session_id is None else "one",
                        "reason": "logout",
                    },
                )
            )

    async def switch_tenant(self, principal: StaffPrincipal, token: str, tenant_id: UUID) -> SignedIn:
        """A new session in another hospital of the same person (P2-S02-AC4).

        `tenant_id` is the one tenant id a client may send: it is looked up among the person's own accounts,
        and the database checks the link again when it moves the session.
        """
        async with UnitOfWork(self._sessions, staff_context(principal.tenant_id, principal.user_id)) as uow:
            hospitals = await self._store.tenants_of(uow.session, principal.user_id)
        target = next((each for each in hospitals if each.tenant_id == tenant_id), None)
        if target is None or tenant_id == principal.tenant_id:
            raise NotFound("That hospital is not one of yours.")
        new_token = new_session_token()
        async with UnitOfWork(self._sessions, staff_context(target.tenant_id, target.staff_user_id)) as uow:
            account = await self._accounts.load(uow.session, target.staff_user_id)
            if account is None or not account.active:
                raise NotFound("That hospital is not one of yours.")
            switched = await self._store.switch(
                uow.session,
                old_hash=token_hash(token),
                new_hash=token_hash(new_token),
                staff_user_id=target.staff_user_id,
            )
            if switched is None:
                raise Unauthenticated("Your session has ended. Please sign in again.")
            session_id, expires_at = switched
            self._audit(uow, account.user_id, "session.tenant_switched", {"session_id": str(session_id)})
        facts = principal.session
        moved = SessionFacts(
            facts.auth_method if facts else "password_otp",
            expires_at,
            facts.mfa_at if facts else None,
            facts.reauth_at if facts else None,
        )
        return SignedIn(new_token, _principal(account, target.tenant_id, session_id, moved))

    async def workplace(self, principal: StaffPrincipal) -> Workplace:
        async with UnitOfWork(self._sessions, staff_context(principal.tenant_id, principal.user_id)) as uow:
            hospitals = tuple(await self._store.tenants_of(uow.session, principal.user_id))
            own = next((each for each in hospitals if each.tenant_id == principal.tenant_id), None)
            # A Phase 1 account has no identity link yet, so its hospital's name comes from the settings.
            name = own.name if own else await uow.session.scalar(select(ClinicSettings.clinic_name))
            places = {grant.branch_id for grant in principal.access.grants}
            branches = await org.branches(
                uow.session, None if None in places else {place for place in places if place}
            )
        return Workplace(principal.tenant_id, name or "", hospitals, tuple(branches))

    # --- security events ---

    @staticmethod
    def _locked(until: str, client: Client) -> AccountLocked:
        log.warning("auth.sign_in_locked", client_ip=client.ip, user_agent=client.user_agent)
        return AccountLocked(LOCKED, locked_until=until)

    @staticmethod
    def _rejected(step: str, client: Client) -> LoginStateInvalid:
        log.warning("login.callback_rejected", step=step, client_ip=client.ip, user_agent=client.user_agent)
        return LoginStateInvalid(START_AGAIN)

    @staticmethod
    def _audit(uow: UnitOfWork, actor_id: UUID, action: str, args: dict[str, str]) -> None:
        AuditService.record(
            uow.session,
            actor_type="staff",
            actor_id=str(actor_id),
            action=action,
            args=args,
            result="OK",
            patient_id=None,
            latency_ms=None,
        )


def _principal(
    account: StaffAccount, tenant_id: UUID, session_id: UUID, facts: SessionFacts
) -> StaffPrincipal:
    return StaffPrincipal(
        account.user_id,
        account.username or account.email or account.display_name,
        account.display_name,
        account.role,
        session_id,
        tenant_id,
        account.access,
        facts,
    )
