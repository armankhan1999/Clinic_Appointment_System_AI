"""The hospital's own gateway account: connect by partner OAuth, list, disconnect, refresh tokens and react to
the merchant revoking our app (E19-S01-T02, T03; backend LLD 7.3 payment-gateways, 8.5, 10.9, 10.10).

Connect (finance manager or chain admin, with a sign-in in the last few minutes) returns the gateway's
authorize URL with a `state` bound to this tenant and this staff session, valid for 10 minutes. The state is
signed, so a forged one never reaches the database, and used once: the callback burns it in its own
transaction before anything else happens. A missing, reused, expired or foreign state stores nothing, says
Connection failed and logs `payments.oauth_state_invalid`. The code is exchanged server to server; a timeout
or an error stores nothing and says Try again. Tokens are sealed with the tenant's key into
`payment_gateway_accounts` and no API returns them (E19-S01-AC1 to AC3, AC7).

Incoming webhooks need a route approved by two SlotSense operators (CTL-30), so connecting writes none and the
list shows `awaiting_route_approval` until they approve it. Once connected, the account's webhook is
registered with the gateway under its own secret (`PaymentGateway.register_webhook`, after the commit); a
failure is logged, since the partner app's webhook and the status poller still confirm payments.

Revocation (`account.app.authorization_revoked`, or a disconnect here) sets the account `revoked`, clears
its tokens and stops new intents with GATEWAY_NOT_CONNECTED (E19-S01-AC5). The webhook secret stays: a
patient can still pay a link sent before, and a refund can still settle, so the daily job retires it only
when the account's last link expired and its refunds settled more than a day ago, Razorpay's retry window
(`retire_webhook_secrets`). The daily refresh rotates tokens
30 days before they expire, well before Razorpay's 90 days run out; a failed refresh marks the account
`error`, alerts, and bookings follow the hospital's fallback.
"""

import base64
import hashlib
import hmac
import secrets
import time
import uuid
from collections.abc import Awaitable, Callable
from dataclasses import dataclass
from datetime import datetime, timedelta
from functools import partial
from typing import Final, Literal

import structlog
from pydantic import SecretStr
from sqlalchemy import exists, func, or_, select, update
from sqlalchemy.ext.asyncio import AsyncSession

from clinic.identity.app.access import HOSPITAL, StaffPrincipal
from clinic.identity.domain.permissions import Permission
from clinic.payments.app.common import (
    ACCESS_TOKEN,
    REFRESH_TOKEN,
    WEBHOOK_SECRET,
    GatewayRunner,
    actor_of,
    require_fresh_sign_in,
)
from clinic.payments.app.finance_notice import FinanceNotice, PendingNotice
from clinic.payments.app.ports import GatewayCallFailed, GatewayCapabilities, GatewayTokens
from clinic.payments.domain.errors import GatewayNotConnected, PaymentUnavailable
from clinic.payments.infra.models import Payment, PaymentGatewayAccount, PaymentIntent, Refund
from clinic.payments.infra.routes import routed_tenant
from clinic.platform.app.entitlements import Entitlements
from clinic.services.availability import utc_now
from clinic.shared.api.idempotency import claim, complete
from clinic.shared.crypto import TenantKeys
from clinic.shared.db.unit_of_work import SessionSource, UnitOfWork
from clinic.shared.errors import IdempotencyConflict, NotFound, PreconditionFailed
from clinic.shared.ports import AuditEntry, AuditWriter
from clinic.shared.tenancy import TenantContext, current_tenant

log = structlog.get_logger(__name__)

FEATURE: Final = "F19"
STATE_SECONDS: Final = 600  # E19-S01-T02: 10 minutes
STATE_SCOPE: Final = "payments.oauth_state"
REFRESH_BEFORE: Final = timedelta(days=30)
# Razorpay retries a webhook for 24 hours, then disables it (backend LLD 10.9).
WEBHOOK_RETRIES: Final = timedelta(hours=24)
UNSETTLED_REFUND: Final = ("requested", "approved", "processing")
STATE_INVALID_EVENT: Final = "payments.oauth_state_invalid"

type Outcome = Literal["connected", "failed", "try_again"]
type Incoming = Literal["active", "awaiting_route_approval"]


@dataclass(frozen=True, slots=True)
class GatewayAccountView:
    id: uuid.UUID
    provider: str
    status: str
    merchant_account_id: str
    branch_id: uuid.UUID | None
    access_expires_at: datetime | None
    last_verified_at: datetime | None
    revoked_at: datetime | None
    connected_at: datetime
    incoming: Incoming
    capabilities: GatewayCapabilities
    version: int


@dataclass(frozen=True, slots=True)
class ConnectStart:
    authorize_url: str


class OauthStates:
    """Signed states: `v1.<tenant>.<session>.<expiry>.<nonce>.<mac>`, all URL-safe."""

    def __init__(self, secret: bytes, *, clock: Callable[[], float] = time.time) -> None:
        self._secret = secret
        self._clock = clock

    def issue(self, tenant_id: uuid.UUID, session_id: uuid.UUID, seed: str) -> str:
        """A retry with the same Idempotency-Key (`seed`) gets the same state, until a new minute's expiry."""
        expiry = int(self._clock()) + STATE_SECONDS
        nonce = hashlib.sha256(f"{seed}|{session_id}".encode()).hexdigest()[:24]
        body = f"v1.{tenant_id.hex}.{session_id.hex}.{expiry}.{nonce}"
        return f"{body}.{self._mac(body)}"

    def check(self, state: str | None, tenant_id: uuid.UUID, session_id: uuid.UUID | None) -> str | None:
        """None when the state is ours, for this tenant and session, and not expired; else the reason."""
        if not state or len(state) > 300:
            return "missing"
        body, _, mac = state.rpartition(".")
        if not hmac.compare_digest(self._mac(body).encode(), mac.encode()):
            return "signature"
        parts = body.split(".")
        if len(parts) != 5 or parts[0] != "v1":
            return "malformed"
        if parts[1] != tenant_id.hex or session_id is None or parts[2] != session_id.hex:
            return "foreign"
        if not parts[3].isdigit() or int(parts[3]) < self._clock():
            return "expired"
        return None

    def _mac(self, body: str) -> str:
        digest = hmac.new(self._secret, f"payments-oauth-state|{body}".encode(), hashlib.sha256).digest()
        return base64.urlsafe_b64encode(digest).decode().rstrip("=")


class GatewayAccounts:
    def __init__(
        self,
        router: SessionSource,
        runner: GatewayRunner,
        entitlements: Entitlements,
        audit: AuditWriter,
        states: OauthStates,
        *,
        platform_schema: str,
        redirect_uri: str | None,
        step_up_max_age: timedelta,
        hooks_base_url: str | None = None,
        notice: FinanceNotice | None = None,
        clock: Callable[[], datetime] = utc_now,
    ) -> None:
        self._router = router
        self._notice = notice
        self._runner = runner
        self._entitlements = entitlements
        self._audit = audit
        self._states = states
        self._schema = platform_schema
        self._redirect_uri = redirect_uri
        self._step_up_max_age = step_up_max_age
        self._hooks_base_url = hooks_base_url
        self._clock = clock

    async def list(self, principal: StaffPrincipal) -> list[GatewayAccountView]:
        await self._entitlements.require(FEATURE)
        principal.access.authorize(Permission.PAYMENTS_GATEWAYS_MANAGE, HOSPITAL)
        async with UnitOfWork(self._router, current_tenant()) as uow:
            rows = await uow.session.scalars(
                select(PaymentGatewayAccount).order_by(
                    PaymentGatewayAccount.created_at, PaymentGatewayAccount.id
                )
            )
            return [await self._view(uow, row) for row in rows]

    async def connect(self, principal: StaffPrincipal, idempotency_key: str) -> ConnectStart:
        await self._entitlements.require(FEATURE)
        principal.access.authorize(Permission.PAYMENTS_GATEWAYS_MANAGE, HOSPITAL)
        if self._redirect_uri is None:
            raise GatewayNotConnected("Payment gateways are not set up for this environment yet.")
        ctx = current_tenant()
        async with UnitOfWork(self._router, ctx) as uow:
            await require_fresh_sign_in(
                uow, principal, self._step_up_max_age, "Please sign in again to connect a payment gateway."
            )
        state = self._states.issue(ctx.tenant_id, principal.session_id, idempotency_key)
        return ConnectStart(self._runner.gateway.authorize_url(state, self._redirect_uri))

    async def callback(self, principal: StaffPrincipal, state: str | None, code: SecretStr | None) -> Outcome:
        """Never raises for the browser: the outcome becomes a redirect to the payments settings page."""
        await self._entitlements.require(FEATURE)
        principal.access.authorize(Permission.PAYMENTS_GATEWAYS_MANAGE, HOSPITAL)
        ctx = current_tenant()
        reason = self._states.check(state, ctx.tenant_id, principal.session_id)
        if reason is None and state is not None:
            reason = await self._burn(ctx, principal, state)
        if reason is not None or code is None or not code.get_secret_value() or self._redirect_uri is None:
            log.warning(
                STATE_INVALID_EVENT, reason=reason or "missing_code", staff_user_id=str(principal.user_id)
            )
            return "failed"
        try:
            tokens = await self._runner.gateway.exchange_code(code, self._redirect_uri)
        except GatewayCallFailed as error:
            log.warning("payments_gateway_exchange_failed", code=error.code, unknown=error.unknown)
            return "try_again"
        async with UnitOfWork(self._router, ctx) as uow:
            account = await self._store(uow, principal, tokens)
            registration = await self._registration(uow, account)
            self._audit.write(
                uow.session,
                AuditEntry(
                    action="payments.gateway_connect",
                    entity_type="payment_gateway_account",
                    entity_id=str(account.id),
                    args={"provider": account.provider, "gateway_account_id": str(account.id)},
                ),
            )
        log.info("payments_gateway_connected", gateway_account_id=str(account.id))
        if registration is not None:
            if await self._runner.attempt(ctx.tenant_id, account.id, "register_webhook", registration):
                log.info("payments_webhook_registered", gateway_account_id=str(account.id))
            else:
                log.warning(
                    "payments_webhook_not_registered", gateway_account_id=str(account.id), reason="gateway"
                )
        return "connected"

    async def disconnect(
        self, principal: StaffPrincipal, account_id: uuid.UUID, expected_version: int
    ) -> GatewayAccountView:
        await self._entitlements.require(FEATURE)
        principal.access.authorize(Permission.PAYMENTS_GATEWAYS_MANAGE, HOSPITAL)
        ctx = current_tenant()
        async with UnitOfWork(self._router, ctx) as uow:
            await require_fresh_sign_in(
                uow, principal, self._step_up_max_age, "Please sign in again to disconnect the gateway."
            )
            row = await uow.session.scalar(
                select(PaymentGatewayAccount).where(PaymentGatewayAccount.id == account_id).with_for_update()
            )
            if row is None:
                raise NotFound("Gateway account not found.")
            if row.version != expected_version:
                raise PreconditionFailed("The gateway account changed meanwhile. Reload it and try again.")
            call = await self._runner.call_for(uow, row) if row.access_token_ct is not None else None
            await revoke_account(uow, row, self._audit, source="staff")
            view = await self._view(uow, row)
        # Committed: our copy of the tokens is gone whatever the gateway answers, or if it cannot be reached.
        if call is not None:
            revoked = await self._runner.attempt(
                ctx.tenant_id, account_id, "revoke", partial(self._runner.gateway.revoke, call)
            )
            if revoked:
                log.info("payments_gateway_revoked_at_provider", gateway_account_id=str(account_id))
            else:
                # The merchant can still remove our app in the gateway's dashboard; we no longer hold tokens.
                log.warning("payments_gateway_revoke_unconfirmed", gateway_account_id=str(account_id))
        return view

    async def refresh_due(self, uow: UnitOfWork, now: datetime) -> int:
        """The daily `gateway_tokens.refresh` run of one tenant: how many accounts were refreshed.

        Each account's rotated tokens commit in their own transaction right after the provider's answer: the
        provider has retired the old refresh token by then, so nothing later in the run may roll them back.
        Notices are mailed only once every account is written."""
        rows = list(
            await uow.session.scalars(
                select(PaymentGatewayAccount).where(
                    PaymentGatewayAccount.status == "active",
                    PaymentGatewayAccount.refresh_token_ct.is_not(None),
                    PaymentGatewayAccount.access_expires_at <= now + REFRESH_BEFORE,
                )
            )
        )
        refreshed = 0
        notices: list[PendingNotice] = []
        keys = await self._runner.crypto.keys(uow.context) if rows else None
        for row in rows:
            if keys is None or row.refresh_token_ct is None:
                continue
            token = SecretStr(keys.open_text(REFRESH_TOKEN, row.id, row.refresh_token_ct))
            try:
                tokens = await self._runner.run(
                    uow.context.tenant_id, row.id, "refresh", partial(self._runner.gateway.refresh, token)
                )
            except PaymentUnavailable:
                # The breaker is open, so no call was made; the tokens have 30 days left for the next runs.
                log.warning("payments_gateway_refresh_deferred", gateway_account_id=str(row.id))
                continue
            except GatewayCallFailed as error:
                if not error.rejected:
                    log.warning("payments_gateway_refresh_deferred", gateway_account_id=str(row.id))
                    continue
                # Its own transaction, so the finance managers are mailed only once the account is marked.
                async with uow.separate() as own:
                    same = (PaymentGatewayAccount.id == row.id, PaymentGatewayAccount.version == row.version)
                    marked = await own.session.execute(
                        update(PaymentGatewayAccount)
                        .where(*same)
                        .values(status="error", version=row.version + 1)
                        .returning(PaymentGatewayAccount.id)
                    )
                    if self._notice is not None and marked.first() is not None:
                        notices.append(await self._notice.refresh_failed(own.session, row.branch_id))
                # The alarm on this event pages SlotSense operations; bookings take the hospital's fallback.
                log.error("payments_gateway_refresh_failed", gateway_account_id=str(row.id))
                continue
            async with uow.separate() as own:
                changed = await own.session.execute(
                    update(PaymentGatewayAccount)
                    .where(PaymentGatewayAccount.id == row.id, PaymentGatewayAccount.version == row.version)
                    .values(
                        access_token_ct=keys.seal(
                            ACCESS_TOKEN, row.id, tokens.access_token.get_secret_value()
                        ).ciphertext,
                        refresh_token_ct=keys.seal(
                            REFRESH_TOKEN, row.id, tokens.refresh_token.get_secret_value()
                        ).ciphertext,
                        access_expires_at=tokens.access_expires_at,
                        refresh_expires_at=tokens.refresh_expires_at,
                        last_verified_at=now,
                        version=row.version + 1,
                    )
                    .returning(PaymentGatewayAccount.id)
                )
                stored = changed.first() is not None
            if stored:
                refreshed += 1
            else:  # changed meanwhile (a disconnect or reconnect); these were the provider's only copy
                log.error("payments_gateway_refresh_not_stored", gateway_account_id=str(row.id))
        if self._notice is not None:
            for notice in notices:
                await self._notice.send(notice)
        return refreshed

    async def retire_webhook_secrets(self, uow: UnitOfWork, now: datetime) -> int:
        """Part of the daily `gateway_tokens.refresh` run of one tenant: a disconnected account's webhook
        secret is cleared once nothing can still be paid or settled through it. How many were cleared."""
        since = now - WEBHOOK_RETRIES
        account = PaymentGatewayAccount
        live_link = exists().where(
            PaymentIntent.gateway_account_id == account.id, PaymentIntent.expires_at > since
        )
        open_refund = (
            exists()
            .where(Payment.gateway_account_id == account.id, Refund.payment_id == Payment.id)
            .where(or_(Refund.status.in_(UNSETTLED_REFUND), Refund.processed_at > since))
        )
        retired = list(
            await uow.session.scalars(
                update(account)
                .where(
                    account.status == "revoked",
                    account.webhook_secret_ct.is_not(None),
                    account.revoked_at <= since,
                    ~live_link,
                    ~open_refund,
                )
                .values(webhook_secret_ct=None, enc_key_version=None, version=account.version + 1)
                .returning(account.id)
            )
        )
        for account_id in retired:
            self._audit.write(
                uow.session,
                AuditEntry(
                    action="payments.webhook_secret_retired",
                    entity_type="payment_gateway_account",
                    entity_id=str(account_id),
                    args={"gateway_account_id": str(account_id)},
                ),
            )
            log.info("payments_webhook_secret_retired", gateway_account_id=str(account_id))
        return len(retired)

    async def _registration(
        self, uow: UnitOfWork, row: PaymentGatewayAccount
    ) -> Callable[[], Awaitable[str]] | None:
        """The call that registers the account's webhook, opened while the account is at hand; None when this
        process has no hooks address to register."""
        if self._hooks_base_url is None or row.webhook_secret_ct is None:
            log.warning(
                "payments_webhook_not_registered", gateway_account_id=str(row.id), reason="no_hooks_url"
            )
            return None
        keys = await self._runner.crypto.keys(uow.context)
        secret = SecretStr(keys.open_text(WEBHOOK_SECRET, row.id, row.webhook_secret_ct))
        call = await self._runner.call_for(uow, row)
        url = f"{self._hooks_base_url}/v1/payments/razorpay/{row.id}"
        return partial(self._runner.gateway.register_webhook, call, url, secret)

    async def _burn(self, ctx: TenantContext, principal: StaffPrincipal, state: str) -> str | None:
        """Use the state once, committed before the code is exchanged, so a second callback finds it used."""
        key = hashlib.sha256(state.encode()).hexdigest()
        async with UnitOfWork(self._router, ctx) as uow:
            try:
                replay = await claim(
                    uow.session, scope=STATE_SCOPE, key=key, actor=actor_of(principal), body={}
                )
            except IdempotencyConflict:
                return "reused"
            if replay is not None:
                return "reused"
            await complete(
                uow.session,
                scope=STATE_SCOPE,
                key=key,
                status=200,
                resource_type="oauth_state",
                resource_id=uuid.uuid7(),
            )
        return None

    async def _store(
        self, uow: UnitOfWork, principal: StaffPrincipal, tokens: GatewayTokens
    ) -> PaymentGatewayAccount:
        session = uow.session
        keys = await self._runner.crypto.keys(uow.context)
        provider = self._runner.gateway.provider
        row = await session.scalar(
            select(PaymentGatewayAccount)
            .where(
                PaymentGatewayAccount.provider == provider,
                PaymentGatewayAccount.merchant_account_id == tokens.merchant_account_id,
            )
            .with_for_update()
        )
        if row is None:
            row = PaymentGatewayAccount(
                id=uuid.uuid7(),
                provider=provider,
                merchant_account_id=tokens.merchant_account_id,
                created_by=principal.user_id,
            )
            session.add(row)
        else:
            row.version += 1
        _seal_tokens(row, keys, tokens)
        row.status = "active"
        row.revoked_at = None
        row.connected_by = principal.user_id
        row.updated_by = principal.user_id
        row.last_verified_at = row.connected_at = self._clock()
        await session.flush()
        return row

    async def _view(self, uow: UnitOfWork, row: PaymentGatewayAccount) -> GatewayAccountView:
        owner = await routed_tenant(uow.session, self._schema, row.provider, row.id)
        return GatewayAccountView(
            id=row.id,
            provider=row.provider,
            status=row.status,
            merchant_account_id=row.merchant_account_id,
            branch_id=row.branch_id,
            access_expires_at=row.access_expires_at,
            last_verified_at=row.last_verified_at,
            revoked_at=row.revoked_at,
            connected_at=row.created_at,
            incoming="active" if owner == uow.context.tenant_id else "awaiting_route_approval",
            capabilities=self._runner.gateway.capabilities(),
            version=row.version,
        )


def _seal_tokens(row: PaymentGatewayAccount, keys: TenantKeys, tokens: GatewayTokens) -> None:
    access = keys.seal(ACCESS_TOKEN, row.id, tokens.access_token.get_secret_value())
    row.access_token_ct = access.ciphertext
    row.refresh_token_ct = keys.seal(
        REFRESH_TOKEN, row.id, tokens.refresh_token.get_secret_value()
    ).ciphertext
    if row.webhook_secret_ct is None:
        # Registered as the account's webhook secret; a reconnection keeps the one already registered.
        row.webhook_secret_ct = keys.seal(WEBHOOK_SECRET, row.id, secrets.token_urlsafe(32)).ciphertext
    row.enc_key_version = access.key_version
    row.access_expires_at = tokens.access_expires_at
    row.refresh_expires_at = tokens.refresh_expires_at


async def revoke_account(
    uow: UnitOfWork,
    row: PaymentGatewayAccount,
    audit: AuditWriter,
    *,
    source: Literal["staff", "gateway"],
) -> None:
    """Stop using the account at once: tokens cleared, `revoked`, audited (E19-S01-AC5). The webhook secret
    and its key version stay until `retire_webhook_secrets`."""
    session: AsyncSession = uow.session
    if row.status == "revoked":
        return
    row.status = "revoked"
    row.revoked_at = await session.scalar(select(func.now()))
    row.access_token_ct = None
    row.refresh_token_ct = None
    row.version += 1
    await session.flush()
    audit.write(
        session,
        AuditEntry(
            action="payments.gateway_disconnect",
            entity_type="payment_gateway_account",
            entity_id=str(row.id),
            args={
                "source": source,
                "gateway_account_id": str(row.id),
            },
        ),
    )
    log.warning("payments_gateway_disconnected", gateway_account_id=str(row.id), source=source)
