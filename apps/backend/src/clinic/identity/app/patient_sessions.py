"""Patient one-time codes and the patient web session (P8-S03; backend LLD 7.4, 6.9; frontend LLD 12.9).

Every call runs as the tenant of the request's host. A code is stored as a keyed hash, and the number it went
to as a blind index and its last four digits; logs and audit rows carry those four digits only (NFR-PRIV-8).
The answer to a code request is the same whether or not the number is known.

Races, and what settles each: two requests for one number at once wait on a transaction-scoped advisory lock
of that number, so the count of codes per hour and the 15-minute lock hold; two answers to one code at once
wait on the challenge's row lock, so a code is used once and every wrong attempt counts.
"""

import asyncio
import uuid
from dataclasses import dataclass, field
from datetime import datetime, timedelta
from typing import Final
from uuid import UUID

import structlog
from sqlalchemy import func, select, update
from sqlalchemy.ext.asyncio import AsyncSession

from clinic.identity.app.patient_ports import (
    AccountHolders,
    CodeDelivered,
    CodeNotSent,
    HolderSummary,
    OtpSender,
)
from clinic.identity.app.staff_auth import Client
from clinic.identity.domain.patient_otp import (
    CODE_LIFETIME,
    CODE_WINDOW,
    CODES_PER_HOUR,
    LOCKOUT,
    SESSION_ABSOLUTE,
    SESSION_IDLE,
    TOUCH_AFTER,
    OtpChannel,
    OtpPurpose,
    code_hash,
    codes_match,
    last4,
    new_code,
    new_salt,
    new_session_token,
    session_token_hash,
)
from clinic.identity.infra.models import OtpChallenge, PatientSession
from clinic.patients.infra.models import AccountHolder
from clinic.shared.api.client import ip_or_none
from clinic.shared.crypto import Crypto, TenantKeys
from clinic.shared.db.unit_of_work import SessionSource, UnitOfWork
from clinic.shared.errors import (
    Forbidden,
    OtpExpired,
    OtpInvalid,
    OtpLocked,
    ProblemError,
    ProviderUnavailable,
    RateLimited,
)
from clinic.shared.observability import new_request_id, request_id_var
from clinic.shared.ports import AuditEntry, AuditWriter
from clinic.shared.tenancy import Actor, TenantContext, current_tenant

log = structlog.get_logger(__name__)

# A send has two channels, each with its own 10 s limit in the sender (E06-S08-AC4); this bounds both.
SEND_BUDGET: Final = timedelta(seconds=25)
NOT_SENT: Final = "We could not send the code. Please try again in a few minutes, or call the hospital."
EXPIRED: Final = "This code has expired. Please ask for a new code."
LOCKED: Final = "Too many wrong codes. Please wait before asking for a new code."
TOO_MANY: Final = "Too many codes were asked for this number. Please try again later."


@dataclass(frozen=True, slots=True)
class ChallengeSent:
    challenge_id: UUID
    expires_at: datetime
    channel: OtpChannel
    destination_last4: str


@dataclass(frozen=True, slots=True)
class OtpProof:
    """A code that was right, used up in the caller's transaction."""

    challenge_id: UUID
    purpose: OtpPurpose
    channel: OtpChannel
    account_holder_id: UUID | None


@dataclass(frozen=True, slots=True)
class PatientPrincipal:
    """Who a patient request comes from: an account holder of the host's tenant, from the session only."""

    session_id: UUID
    tenant_id: UUID
    account_holder_id: UUID
    expires_at: datetime


@dataclass(frozen=True, slots=True)
class PatientSignedIn:
    token: str = field(repr=False)
    principal: PatientPrincipal


def patient_context(base: TenantContext, account_holder_id: UUID) -> TenantContext:
    """The request's context once its session is known: audit rows and `app.actor` name the holder."""
    return TenantContext(
        tenant_id=base.tenant_id,
        actor=Actor(kind="patient", audit_id=str(account_holder_id)),
        source="patient",
        request_id=base.request_id or request_id_var.get() or new_request_id(),
        locale=base.locale,
        db_route=base.db_route,
    )


def _whole_seconds(delta: timedelta) -> int:
    return max(1, int(delta.total_seconds() + 0.999))


@dataclass(frozen=True, slots=True)
class Destination:
    """A mobile number as the tables hold it: the index to store, and every live index to look up by."""

    e164: str = field(repr=False)
    index: bytes = field(repr=False)
    candidates: tuple[bytes, ...] = field(repr=False)

    @classmethod
    def of(cls, keys: TenantKeys, e164: str) -> Destination:
        return cls(e164, keys.blind_index("phone", e164).value, keys.blind_index_candidates("phone", e164))

    @property
    def lock_key(self) -> int:
        """One advisory lock per number: the index is keyed per tenant, so tenants never share one."""
        return int.from_bytes(self.index[:8], "big", signed=True)


class PatientSessions:
    def __init__(
        self,
        sessions: SessionSource,
        *,
        crypto: Crypto,
        sender: OtpSender,
        holders: AccountHolders,
        audit: AuditWriter,
        secret: bytes,
    ) -> None:
        self._sessions = sessions
        self._crypto = crypto
        self._sender = sender
        self._holders = holders
        self._audit = audit
        self._secret = secret

    # --- codes ---

    async def send_code(
        self, e164: str, purpose: OtpPurpose, client: Client, *, locale: str, first: OtpChannel = "whatsapp"
    ) -> ChallengeSent:
        """Send a code to a mobile number of the current tenant, or raise; the same for a known and an
        unknown number."""
        keys = await self._crypto.keys(current_tenant())
        destination = Destination.of(keys, e164)
        challenge_id, code, salt = uuid.uuid7(), new_code(), new_salt()
        refusal: ProblemError | None = None
        async with UnitOfWork(self._sessions, current_tenant()) as uow:
            session = uow.session
            await session.execute(select(func.pg_advisory_xact_lock(destination.lock_key)))
            refusal = await self._refusal(session, destination)
            if refusal is None:
                holder = await self._holders.find_by_phone(session, keys, e164)
                now: datetime = (await session.execute(select(func.now()))).scalar_one()
                # A new code replaces the ones still open for the same number and purpose.
                await session.execute(
                    update(OtpChallenge)
                    .where(
                        OtpChallenge.destination_bidx.in_(destination.candidates),
                        OtpChallenge.purpose == purpose,
                        OtpChallenge.consumed_at.is_(None),
                    )
                    .values(consumed_at=now)
                )
                session.add(
                    OtpChallenge(
                        id=challenge_id,
                        account_holder_id=holder.holder_id if holder else None,
                        destination_bidx=destination.index,
                        destination_last4=last4(e164),
                        channel=first,
                        purpose=purpose,
                        code_hash=code_hash(self._secret, challenge_id, salt, code),
                        salt=salt,
                        expires_at=now + CODE_LIFETIME,
                        created_ip=ip_or_none(client.ip),
                    )
                )
                expires_at = now + CODE_LIFETIME
                self._audit.write(
                    session,
                    AuditEntry(
                        action="patient.otp_requested",
                        entity_type="otp_challenge",
                        entity_id=str(challenge_id),
                        args={"purpose": purpose, "destination_last4": last4(e164)},
                        ip=client.ip,
                        user_agent=client.user_agent,
                    ),
                )
        if refusal is not None:
            log.info("patient.otp_refused", code=refusal.code, destination_last4=last4(e164), purpose=purpose)
            raise refusal
        delivery = await self._deliver(e164, code, purpose, locale, first)
        if isinstance(delivery, CodeNotSent):
            for provider in delivery.failed:  # counted per provider (E06-S08-AC4)
                log.warning("otp_send_failed", provider=provider, purpose=purpose)
            async with UnitOfWork(self._sessions, current_tenant()) as uow:
                await uow.session.execute(
                    update(OtpChallenge).where(OtpChallenge.id == challenge_id).values(consumed_at=func.now())
                )
            raise ProviderUnavailable(NOT_SENT)
        if delivery.channel != first:
            async with UnitOfWork(self._sessions, current_tenant()) as uow:
                await uow.session.execute(
                    update(OtpChallenge)
                    .where(OtpChallenge.id == challenge_id)
                    .values(channel=delivery.channel)
                )
        log.info("patient.otp_sent", channel=delivery.channel, destination_last4=last4(e164), purpose=purpose)
        return ChallengeSent(challenge_id, expires_at, delivery.channel, last4(e164))

    async def _refusal(self, session: AsyncSession, destination: Destination) -> ProblemError | None:
        recent = OtpChallenge.created_at > func.now() - CODE_WINDOW
        row = (
            await session.execute(
                select(
                    func.max(OtpChallenge.locked_until).filter(OtpChallenge.locked_until > func.now()),
                    func.count(),
                    func.min(OtpChallenge.created_at),
                    func.now(),
                ).where(OtpChallenge.destination_bidx.in_(destination.candidates), recent)
            )
        ).one()
        locked_until, count, oldest, now = row
        if locked_until is not None:
            return OtpLocked(LOCKED, retry_after_seconds=_whole_seconds(locked_until - now))
        if count >= CODES_PER_HOUR:
            return RateLimited(TOO_MANY, retry_after_seconds=_whole_seconds(oldest + CODE_WINDOW - now))
        return None

    async def _deliver(
        self, e164: str, code: str, purpose: OtpPurpose, locale: str, first: OtpChannel
    ) -> CodeDelivered | CodeNotSent:
        try:
            async with asyncio.timeout(SEND_BUDGET.total_seconds()):
                return await self._sender.send_code(
                    destination=e164, code=code, purpose=purpose, locale=locale, first=first
                )
        except TimeoutError:
            return CodeNotSent(failed=("timeout",))

    async def redeem(
        self,
        uow: UnitOfWork,
        challenge_id: UUID,
        code: str,
        purpose: OtpPurpose,
        client: Client,
        *,
        destination: Destination | None = None,
    ) -> OtpProof | ProblemError:
        """Check a code inside the caller's transaction and use it up when it is right.

        A refusal is returned, not raised: a wrong attempt must commit before the caller raises it.
        `destination` binds the code to the number the caller names; without it any destination is taken,
        so pass it whenever the caller knows the number.
        """
        session = uow.session
        row = await session.scalar(
            select(OtpChallenge).where(OtpChallenge.id == challenge_id).with_for_update()
        )
        now: datetime = (await session.execute(select(func.now()))).scalar_one()
        unusable = (
            row is None
            or row.purpose != purpose
            or (destination is not None and row.destination_bidx not in destination.candidates)
            or row.consumed_at is not None
        )
        if row is None or unusable:
            return OtpExpired(EXPIRED)
        if row.locked_until is not None and row.locked_until > now:
            return OtpLocked(LOCKED, retry_after_seconds=_whole_seconds(row.locked_until - now))
        if row.attempts >= row.max_attempts or row.expires_at <= now:
            return OtpExpired(EXPIRED)
        entry = {"purpose": purpose, "destination_last4": row.destination_last4}
        if not codes_match(self._secret, row.id, row.salt, code, row.code_hash):
            row.attempts += 1
            if row.attempts < row.max_attempts:
                return OtpInvalid("That code is not right.", attempts_left=row.max_attempts - row.attempts)
            row.locked_until = now + LOCKOUT
            self._write(session, "patient.otp_locked", row.id, entry, client)
            log.warning("patient.otp_locked", purpose=purpose, destination_last4=row.destination_last4)
            return OtpLocked(LOCKED, retry_after_seconds=_whole_seconds(LOCKOUT))
        row.consumed_at = now
        self._write(session, "patient.otp_verified", row.id, entry, client)
        channel: OtpChannel = "sms" if row.channel == "sms" else "whatsapp"
        return OtpProof(row.id, purpose, channel, row.account_holder_id)

    def _write(
        self, session: AsyncSession, action: str, challenge_id: UUID, args: dict[str, str], client: Client
    ) -> None:
        self._audit.write(
            session,
            AuditEntry(
                action=action,
                entity_type="otp_challenge",
                entity_id=str(challenge_id),
                args=args,
                ip=client.ip,
                user_agent=client.user_agent,
            ),
        )

    # --- sessions ---

    async def sign_in(self, challenge_id: UUID, code: str, e164: str, client: Client) -> PatientSignedIn:
        """A session bound to the tenant and the holder of the proven number (P8-S03-AC3)."""
        keys = await self._crypto.keys(current_tenant())
        destination = Destination.of(keys, e164)
        token, session_id = new_session_token(), uuid.uuid7()
        result: OtpProof | ProblemError
        async with UnitOfWork(self._sessions, current_tenant()) as uow:
            result = await self.redeem(
                uow, challenge_id, code, "patient_login", client, destination=destination
            )
            if isinstance(result, OtpProof):
                holder = await self._holders.register_verified_phone(uow.session, keys, e164)
                if not holder.active:
                    result = Forbidden("This number cannot sign in here. Please call the hospital.")
                else:
                    now: datetime = (await uow.session.execute(select(func.now()))).scalar_one()
                    expires_at = now + SESSION_ABSOLUTE
                    uow.session.add(
                        PatientSession(
                            id=session_id,
                            account_holder_id=holder.holder_id,
                            token_hash=session_token_hash(token),
                            verified_by=f"otp_{result.channel}",
                            expires_at=expires_at,
                            created_ip=ip_or_none(client.ip),
                            user_agent=(client.user_agent or None) and client.user_agent[:300],
                        )
                    )
                    self._audit.write(
                        uow.session,
                        AuditEntry(
                            action="patient.signed_in",
                            entity_type="patient_session",
                            entity_id=str(session_id),
                            args={"account_holder_id": str(holder.holder_id), "channel": result.channel},
                            ip=client.ip,
                            user_agent=client.user_agent,
                        ),
                    )
                    principal = PatientPrincipal(
                        session_id, uow.context.tenant_id, holder.holder_id, expires_at
                    )
        if not isinstance(result, OtpProof):
            raise result
        return PatientSignedIn(token, principal)

    async def authenticate(self, token: str, *, touch: bool) -> PatientPrincipal | None:
        """The live session behind a cookie on this tenant's host; a session past its idle or absolute limit
        ends here. A cookie of another tenant's host finds nothing (P8-S02-AC4)."""
        async with UnitOfWork(self._sessions, current_tenant()) as uow:
            session = uow.session
            row = (
                await session.execute(
                    select(
                        PatientSession.id,
                        PatientSession.account_holder_id,
                        PatientSession.expires_at,
                        PatientSession.last_seen_at,
                        func.now(),
                        AccountHolder.status == "active",
                    )
                    .join(AccountHolder, AccountHolder.id == PatientSession.account_holder_id)
                    .where(
                        PatientSession.token_hash == session_token_hash(token),
                        PatientSession.revoked_at.is_(None),
                    )
                )
            ).one_or_none()
            if row is None:
                return None
            session_id, holder_id, expires_at, last_seen_at, now, active = row
            # A holder blocked or erased since sign-in has no session, even if nothing revoked it.
            if not active or expires_at <= now or last_seen_at <= now - SESSION_IDLE:
                await session.execute(
                    update(PatientSession).where(PatientSession.id == session_id).values(revoked_at=now)
                )
                return None
            if touch and last_seen_at <= now - TOUCH_AFTER:
                await session.execute(
                    update(PatientSession).where(PatientSession.id == session_id).values(last_seen_at=now)
                )
            return PatientPrincipal(session_id, uow.context.tenant_id, holder_id, expires_at)

    async def summary(self, principal: PatientPrincipal) -> HolderSummary:
        async with UnitOfWork(self._sessions, current_tenant()) as uow:
            return await self._holders.summary(uow.session, principal.account_holder_id)

    async def sign_out(self, principal: PatientPrincipal, client: Client) -> None:
        async with UnitOfWork(self._sessions, current_tenant()) as uow:
            ended = await uow.session.scalar(
                update(PatientSession)
                .where(PatientSession.id == principal.session_id, PatientSession.revoked_at.is_(None))
                .values(revoked_at=func.now())
                .returning(PatientSession.id)
            )
            if ended is not None:
                self._write_session(uow.session, "patient.signed_out", principal.session_id, client)

    def _write_session(self, session: AsyncSession, action: str, session_id: UUID, client: Client) -> None:
        self._audit.write(
            session,
            AuditEntry(
                action=action,
                entity_type="patient_session",
                entity_id=str(session_id),
                ip=client.ip,
                user_agent=client.user_agent,
            ),
        )
