"""A hospital's channel accounts: its Telegram bot and its WhatsApp numbers (E03-S08-T01, E03-S01-T03,
E03-S11-T04; backend LLD 7.3, 10.2, 10.3).

Telegram (E03-S08): the admin pastes the bot's token. `getMe` gives the bot id, the bot's routing key; the
webhook secret is derived from TELEGRAM_WEBHOOK_KEYS and never stored (LLD 10.3, as built in P4-S04), and
`setWebhook` points the bot at `/v1/telegram/{bot_id}` on the hooks host. The token is stored encrypted and
returned by no API. Disabling calls `deleteWebhook` and audits `channel.telegram.disabled` (AC5).

WhatsApp (E03-S01, steps 1-8 of LLD 10.2): the account is written in `setup` before Meta is called, so any
failure leaves it there and never half-connected (AC4); a number routed to another hospital is refused
without naming it (AC3); billing in another currency than INR keeps it in `setup` with
WHATSAPP_CURRENCY_NOT_INR (AC2). The business token is stored encrypted and returned by no API (AC1).
The Graph calls sit behind the `WhatsAppOnboarding` port; its Meta adapter is E03-S01-T02 and, until it is
built and certified, the port answers CHANNEL_NOT_CONFIGURED.

Incoming messages need a route in `platform.channel_routes`. Route changes are approved by two SlotSense
operators (P2-S03-AC6, CTL-30), so connecting writes no route: the page shows the account's incoming state
(`awaiting_route_approval` until operations approve it). Sending needs no route.

Another hospital's account id is 404 with `security.cross_tenant_denied` logged (E03-S01-AC5).
"""

import uuid
from collections.abc import Callable, Sequence
from dataclasses import dataclass
from datetime import datetime, timedelta
from typing import Any, Final, Literal, Protocol

import structlog
from pydantic import SecretStr
from sqlalchemy import case, func, select
from sqlalchemy.ext.asyncio import AsyncSession

from clinic.channels.app.routing import ChannelKind
from clinic.channels.domain.errors import (
    ChannelAccountExists,
    ChannelCredentialsInvalid,
    ChannelInUse,
    ChannelNotConfigured,
    WhatsappCurrencyNotInr,
    WhatsappNumberInUse,
)
from clinic.channels.infra.models import ChannelAccount, Conversation, Message
from clinic.channels.infra.routing import route_query
from clinic.channels.infra.telegram import TelegramBotApi, TelegramTokenRejected
from clinic.identity.app.access import HOSPITAL, Reach, StaffPrincipal
from clinic.identity.domain.permissions import Permission
from clinic.identity.infra.scoping import within
from clinic.services.availability import utc_now
from clinic.shared.api.idempotency import claim, complete
from clinic.shared.crypto import Crypto, Field
from clinic.shared.db.unit_of_work import SessionSource, UnitOfWork
from clinic.shared.errors import NotFound, PreconditionFailed, ProviderUnavailable, StepUpRequired
from clinic.shared.http import ProviderCallError
from clinic.shared.origin import Origin
from clinic.shared.ports import AuditEntry, AuditWriter
from clinic.shared.tenancy import current_tenant
from clinic.shared.webhooks.verify import derived_secret

log = structlog.get_logger(__name__)

CREDENTIALS: Final = Field("channel_accounts", "credentials_ct")
HEALTH_WINDOW: Final = timedelta(hours=1)
INR: Final = "INR"
BOT_REFUSED: Final = "Telegram did not accept this bot token. Copy it again from BotFather."

type RouteState = Literal["active", "awaiting_route_approval", "not_needed"]


@dataclass(frozen=True, slots=True)
class AccountView:
    id: uuid.UUID
    channel: str
    provider: str
    external_account_id: str
    display_number: str | None
    branch_id: uuid.UUID | None
    status: str
    incoming: RouteState
    quality_rating: str | None
    messaging_tier: str | None
    inr_billing_confirmed: bool
    sent_last_hour: int
    failed_last_hour: int
    version: int
    updated_at: datetime


@dataclass(frozen=True, slots=True)
class Connected:
    account: AccountView
    replayed: bool


@dataclass(frozen=True, slots=True)
class WhatsAppSignup:
    """What Embedded Signup returns to the browser (E03-S01-T04): ids and a one-time code."""

    waba_id: str
    phone_number_id: str
    code: SecretStr


@dataclass(frozen=True, slots=True)
class OnboardedNumber:
    business_token: SecretStr
    billing_currency: str
    display_number: str | None


class WhatsAppOnboarding(Protocol):
    """Steps 3-7 of LLD 10.2 against Meta's Graph API, each within the 10 s budget (E03-S01-T02)."""

    async def onboard(self, signup: WhatsAppSignup) -> OnboardedNumber: ...


class NotConnectedOnboarding:
    async def onboard(self, signup: WhatsAppSignup) -> OnboardedNumber:
        raise ChannelNotConfigured(
            "WhatsApp onboarding is not available yet. SlotSense will tell you when it is ready."
        )


class RouteLookup(Protocol):
    async def tenant_of(self, session: AsyncSession, channel: str, external_key: str) -> uuid.UUID | None: ...


class SqlRouteLookup:
    """platform.resolve_channel_route (p001), which the app role may execute: active routes only."""

    def __init__(self, platform_schema: str) -> None:
        self._schema = platform_schema

    async def tenant_of(self, session: AsyncSession, channel: str, external_key: str) -> uuid.UUID | None:
        if channel not in ("whatsapp", "telegram", "sms"):
            return None
        kind: ChannelKind = (
            "whatsapp" if channel == "whatsapp" else "telegram" if channel == "telegram" else "sms"
        )
        found = (await session.execute(route_query(self._schema, kind, external_key))).first()
        return found.tenant_id if found is not None else None


class ChannelAccounts:
    def __init__(
        self,
        sessions: SessionSource,
        crypto: Crypto,
        audit: AuditWriter,
        telegram: TelegramBotApi,
        routes: RouteLookup,
        *,
        webhook_keys: Sequence[SecretStr],
        hooks_base_url: str | None,
        onboarding: WhatsAppOnboarding | None = None,
        step_up_max_age: timedelta = timedelta(minutes=5),
        clock: Callable[[], datetime] = utc_now,
        security_log: Callable[..., Any] | None = None,
    ) -> None:
        self._sessions = sessions
        self._crypto = crypto
        self._audit = audit
        self._telegram = telegram
        self._routes = routes
        self._keys = [key for key in webhook_keys if key.get_secret_value()]
        self._hooks = hooks_base_url
        self._onboarding = onboarding or NotConnectedOnboarding()
        self._step_up_max_age = step_up_max_age
        self._clock = clock
        self._security_log = security_log or log.warning

    async def list(self, principal: StaffPrincipal) -> list[AccountView]:
        """The accounts of the caller's branches; a hospital-wide account only with hospital-wide reach."""
        reach = principal.access.authorize(Permission.CHANNELS_READ)
        async with UnitOfWork(self._sessions, current_tenant()) as uow:
            rows = (
                await uow.session.scalars(
                    select(ChannelAccount)
                    .where(
                        ChannelAccount.channel.in_(("whatsapp", "telegram", "sms", "email")),
                        within(reach, branch=ChannelAccount.branch_id, department=None),
                    )
                    .order_by(ChannelAccount.channel, ChannelAccount.created_at)
                )
            ).all()
            return [await self._view(uow, row) for row in rows]

    async def get(self, principal: StaffPrincipal, account_id: uuid.UUID, origin: Origin) -> AccountView:
        reach = principal.access.authorize(Permission.CHANNELS_READ)
        async with UnitOfWork(self._sessions, current_tenant()) as uow:
            row = await self._find(uow, principal, reach, account_id, origin, lock=False)
            return await self._view(uow, row)

    # --- Telegram ---

    async def enable_telegram(
        self,
        principal: StaffPrincipal,
        token: SecretStr,
        branch_id: uuid.UUID | None,
        origin: Origin,
        *,
        idempotency_key: str,
    ) -> Connected:
        principal.access.authorize(Permission.CHANNELS_MANAGE, HOSPITAL)
        if not self._keys or self._hooks is None:
            raise ChannelNotConfigured("Telegram is not available yet. SlotSense will tell you when it is.")
        secret_token = token.get_secret_value().strip()
        try:
            bot_id = await self._telegram.get_me(secret_token)
        except TelegramTokenRejected:
            raise ChannelCredentialsInvalid(BOT_REFUSED) from None
        except ProviderCallError:
            raise ProviderUnavailable("Telegram is not answering. Please try again in a minute.") from None
        actor = f"staff:{principal.user_id}"
        scope = f"{actor}:POST /channel-accounts/telegram"
        ctx = current_tenant()
        keys = await self._crypto.keys(ctx)
        async with UnitOfWork(self._sessions, ctx) as uow:
            replay = await claim(
                uow.session, scope=scope, key=idempotency_key, actor=actor, body={"bot": bot_id}
            )
            if replay is not None and replay.resource_id is not None:
                stored = await uow.session.get(ChannelAccount, replay.resource_id)
                if stored is None:
                    raise NotFound()
                return Connected(await self._view(uow, stored), replayed=True)
            owner = await self._routes.tenant_of(uow.session, "telegram", bot_id)
            if owner is not None and owner != ctx.tenant_id:
                self._security_log("channel_in_use", channel="telegram", actor=str(principal.user_id))
                raise ChannelInUse(
                    "This bot is connected to another organisation. Create a new bot for yours."
                )
            existing = await uow.session.scalar(
                select(ChannelAccount).where(
                    ChannelAccount.channel == "telegram", ChannelAccount.external_account_id == bot_id
                )
            )
            if existing is not None and existing.status != "disabled":
                raise ChannelAccountExists("This bot is already connected.")
        url = f"{self._hooks}/v1/telegram/{bot_id}"
        try:
            await self._telegram.set_webhook(
                secret_token, url, derived_secret(self._keys[0], f"telegram|{bot_id}")
            )
        except TelegramTokenRejected:
            raise ChannelCredentialsInvalid(BOT_REFUSED) from None
        except ProviderCallError:
            raise ProviderUnavailable("Telegram is not answering. Please try again in a minute.") from None
        async with UnitOfWork(self._sessions, ctx) as uow:
            await claim(uow.session, scope=scope, key=idempotency_key, actor=actor, body={"bot": bot_id})
            row = await uow.session.scalar(
                select(ChannelAccount)
                .where(ChannelAccount.channel == "telegram", ChannelAccount.external_account_id == bot_id)
                .with_for_update()
            )
            if row is None:
                row = ChannelAccount(
                    id=uuid.uuid7(), channel="telegram", provider="telegram", external_account_id=bot_id
                )
                uow.session.add(row)
            elif row.status != "disabled":
                raise ChannelAccountExists("This bot is already connected.")
            sealed = keys.seal(CREDENTIALS, row.id, secret_token)
            row.branch_id = branch_id
            row.credentials_ct, row.enc_key_version = sealed.ciphertext, sealed.key_version
            row.status = "active"
            await uow.session.flush()
            self._record(uow, principal, origin, "channel.telegram.enabled", row)
            await complete(
                uow.session,
                scope=scope,
                key=idempotency_key,
                status=201,
                resource_type="channel_account",
                resource_id=row.id,
            )
            await uow.session.refresh(row)
            view = await self._view(uow, row)
        log.info("telegram_enabled", account_id=str(view.id), bot_id=bot_id)
        return Connected(view, replayed=False)

    # --- WhatsApp ---

    async def connect_whatsapp(
        self, principal: StaffPrincipal, signup: WhatsAppSignup, origin: Origin, *, idempotency_key: str
    ) -> Connected:
        principal.access.authorize(Permission.CHANNELS_MANAGE, HOSPITAL)
        ctx = current_tenant()
        actor = f"staff:{principal.user_id}"
        scope = f"{actor}:POST /channel-accounts/whatsapp"
        body = {"waba_id": signup.waba_id, "phone_number_id": signup.phone_number_id}
        account_id: uuid.UUID | None = None
        in_use: WhatsappNumberInUse | None = None
        async with UnitOfWork(self._sessions, ctx) as uow:
            await self._require_fresh_sign_in(uow, principal)
            replay = await claim(uow.session, scope=scope, key=idempotency_key, actor=actor, body=body)
            if replay is not None and replay.resource_id is not None:
                stored = await uow.session.get(ChannelAccount, replay.resource_id)
                if stored is None:
                    raise NotFound()
                return Connected(await self._view(uow, stored), replayed=True)
            owner = await self._routes.tenant_of(uow.session, "whatsapp", signup.phone_number_id)
            if owner is not None and owner != ctx.tenant_id:
                self._security_log("channel_in_use", channel="whatsapp", actor=str(principal.user_id))
                self._audit.write(
                    uow.session,
                    AuditEntry(
                        action="channel.whatsapp.number_in_use",
                        entity_type="channel_account",
                        entity_id=signup.phone_number_id,
                        result="REFUSED",
                        ip=origin.ip,
                        user_agent=origin.user_agent,
                    ),
                )
                in_use = WhatsappNumberInUse("This number is connected to another organisation.")
            else:
                row = await uow.session.scalar(
                    select(ChannelAccount).where(
                        ChannelAccount.channel == "whatsapp",
                        ChannelAccount.external_account_id == signup.phone_number_id,
                    )
                )
                if row is not None and row.status == "active":
                    raise ChannelAccountExists("This number is already connected.")
                if row is None:
                    row = ChannelAccount(
                        id=uuid.uuid7(),
                        channel="whatsapp",
                        provider="meta_whatsapp_cloud",
                        external_account_id=signup.phone_number_id,
                        status="setup",
                    )
                    uow.session.add(row)
                row.business_account_id = signup.waba_id  # templates are submitted to it (revision 0033)
                account_id = row.id
        if in_use is not None or account_id is None:
            raise in_use or NotFound()  # after the refusal's audit row committed
        # Meta's steps run with no transaction open; a failure leaves the account in setup (AC4).
        try:
            onboarded = await self._onboarding.onboard(signup)
        except ProviderCallError:
            raise ProviderUnavailable(
                "Meta did not finish connecting the number. Please try again."
            ) from None
        keys = await self._crypto.keys(ctx)
        async with UnitOfWork(self._sessions, ctx) as uow:
            row = await uow.session.get(ChannelAccount, account_id, with_for_update=True)
            if row is None:
                raise NotFound()
            sealed = keys.seal(CREDENTIALS, row.id, onboarded.business_token.get_secret_value())
            row.credentials_ct, row.enc_key_version = sealed.ciphertext, sealed.key_version
            row.display_number = onboarded.display_number
            inr = onboarded.billing_currency.upper() == INR
            row.inr_billing_confirmed_at = self._clock() if inr else None
            row.status = "active" if inr else "setup"
            await uow.session.flush()
            self._record(uow, principal, origin, "channel.whatsapp.connected", row)
            if inr:
                await complete(
                    uow.session,
                    scope=scope,
                    key=idempotency_key,
                    status=201,
                    resource_type="channel_account",
                    resource_id=row.id,
                )
            await uow.session.refresh(row)
            view = await self._view(uow, row)
        if not inr:
            raise WhatsappCurrencyNotInr(
                "This WhatsApp account bills in another currency. Move its billing to INR in Meta Business "
                "Suite, then connect again.",
                account_id=str(view.id),
            )
        return Connected(view, replayed=False)

    # --- both ---

    async def set_status(
        self,
        principal: StaffPrincipal,
        account_id: uuid.UUID,
        status: Literal["active", "disabled"],
        origin: Origin,
        expected_version: int | None,
    ) -> AccountView:
        reach = principal.access.authorize(Permission.CHANNELS_MANAGE, HOSPITAL)
        ctx = current_tenant()
        keys = await self._crypto.keys(ctx)
        async with UnitOfWork(self._sessions, ctx) as uow:
            row = await self._find(uow, principal, reach, account_id, origin, lock=True)
            if expected_version is not None and row.version != expected_version:
                raise PreconditionFailed("Someone changed this account. Reload and try again.")
            if row.status == status:
                return await self._view(uow, row)
            if status == "active" and row.channel == "whatsapp" and row.inr_billing_confirmed_at is None:
                raise WhatsappCurrencyNotInr(
                    "Move this number's WhatsApp billing to INR before turning it on."
                )
            if status == "active" and row.credentials_ct is None:
                raise ChannelNotConfigured("Connect the account again: its credentials are missing.")
            token = keys.open_text(CREDENTIALS, row.id, row.credentials_ct) if row.credentials_ct else None
            external = row.external_account_id
            channel = row.channel
        if channel == "telegram" and token is not None:
            await self._telegram_switch(token, external, on=status == "active")
        async with UnitOfWork(self._sessions, ctx) as uow:
            row = await self._find(uow, principal, reach, account_id, origin, lock=True)
            row.status = status
            await uow.session.flush()
            action = f"channel.{row.channel}.{'enabled' if status == 'active' else 'disabled'}"
            self._record(uow, principal, origin, action, row)
            await uow.session.refresh(row)
            return await self._view(uow, row)

    async def _telegram_switch(self, token: str, bot_id: str, *, on: bool) -> None:
        try:
            if on:
                if not self._keys or self._hooks is None:
                    raise ChannelNotConfigured("Telegram is not available yet.")
                url = f"{self._hooks}/v1/telegram/{bot_id}"
                await self._telegram.set_webhook(
                    token, url, derived_secret(self._keys[0], f"telegram|{bot_id}")
                )
            else:
                await self._telegram.delete_webhook(token)
        except TelegramTokenRejected:
            if on:
                raise ChannelCredentialsInvalid(BOT_REFUSED) from None
            log.warning("telegram_token_rejected_on_disable", bot_id=bot_id)  # revoked: nothing to stop
        except ProviderCallError:
            raise ProviderUnavailable("Telegram is not answering. Please try again in a minute.") from None

    async def _find(
        self,
        uow: UnitOfWork,
        principal: StaffPrincipal,
        reach: Reach,
        account_id: uuid.UUID,
        origin: Origin,
        *,
        lock: bool,
    ) -> ChannelAccount:
        """Another tenant's account, or one outside the caller's branches, is not found (CTL-15, CTL-16)."""
        query = select(ChannelAccount).where(
            ChannelAccount.id == account_id, within(reach, branch=ChannelAccount.branch_id, department=None)
        )
        row = await uow.session.scalar(query.with_for_update() if lock else query)
        if row is None:
            self._security_log(
                "security.cross_tenant_denied",
                entity="channel_account",
                actor=str(principal.user_id),
                client_ip=origin.ip,
            )
            raise NotFound()
        return row

    async def _require_fresh_sign_in(self, uow: UnitOfWork, principal: StaffPrincipal) -> None:
        facts = principal.session
        proofs = [at for at in (facts.mfa_at, facts.reauth_at) if at] if facts else []
        now: datetime | None = await uow.session.scalar(select(func.now())) if proofs else None
        if not proofs or now is None or now - max(proofs) > self._step_up_max_age:
            raise StepUpRequired("Please sign in again to connect a WhatsApp number.")

    async def _view(self, uow: UnitOfWork, row: ChannelAccount) -> AccountView:
        since = self._clock() - HEALTH_WINDOW
        sent, failed = (
            await uow.session.execute(
                select(
                    func.count(),
                    func.coalesce(func.sum(case((Message.status == "failed", 1), else_=0)), 0),
                )
                .select_from(Message)
                .join(Conversation, Conversation.id == Message.conversation_id)
                .where(
                    Conversation.channel_account_id == row.id,
                    Message.direction == "outbound",
                    Message.created_at >= since,
                )
            )
        ).one()
        incoming: RouteState = "not_needed"
        if row.channel in ("whatsapp", "telegram"):
            owner = await self._routes.tenant_of(uow.session, row.channel, row.external_account_id)
            incoming = "active" if owner == uow.context.tenant_id else "awaiting_route_approval"
        return AccountView(
            id=row.id,
            channel=row.channel,
            provider=row.provider,
            external_account_id=row.external_account_id,
            display_number=row.display_number,
            branch_id=row.branch_id,
            status=row.status,
            incoming=incoming,
            quality_rating=row.quality_rating,
            messaging_tier=row.messaging_tier,
            inr_billing_confirmed=row.inr_billing_confirmed_at is not None,
            sent_last_hour=int(sent),
            failed_last_hour=int(failed),
            version=row.version,
            updated_at=row.updated_at,
        )

    def _record(
        self, uow: UnitOfWork, principal: StaffPrincipal, origin: Origin, action: str, row: ChannelAccount
    ) -> None:
        """The token appears only as its key version (E03-S01-AC6)."""
        self._audit.write(
            uow.session,
            AuditEntry(
                action=action,
                entity_type="channel_account",
                entity_id=str(row.id),
                branch_id=row.branch_id,
                after={"status": row.status, "key_version": row.enc_key_version},
                args={"channel": row.channel, "status": row.status, "key_version": row.enc_key_version},
                ip=origin.ip,
                user_agent=origin.user_agent,
            ),
        )
