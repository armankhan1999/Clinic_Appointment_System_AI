"""The `notifications` consumers that hand queued messages to their channel's adapter (P4-S07-T01 to T03,
E03-S11-T02; backend LLD 10.1 "Outbound path", 8.4).

- `message.queued`: the message row is locked, so a repeated event finds it `sent` and stops; a notice held
  for quiet hours waits for `release_due`. The adapter's answer marks it `sent` with the provider's id. A
  temporary failure leaves the transaction and the queue retries with backoff; a permanent one marks it
  `failed` with a normalised error class and starts the fallback on the next channel at once (P4-S07-AC1).
- The number's circuit breaker open (E03-S11-AC3): an urgent notice goes to the next channel (SMS), any other
  waits a minute and is released again, never failed.
- A person who blocked the bot is recorded as opted out of that channel (E03-S06-AC6); a template Meta paused
  or disabled is marked at once (E03-S04-AC3: codes 132015 and 132016).
- `message.status_changed`: `failed` from a provider's status starts the same fallback; `delivered` and
  `read` are copied to the notice.
- `release_held` (job `notifications.release_held`, every minute): notices whose quiet hours ended, and any
  whose event was lost, are queued again.

The send runs inside the handler's transaction with a bounded call (shared.http policies of 10 s or less per
attempt), as Phase 1's notices do. Nothing here logs an address, a token or the text.
"""

import json
import uuid
from collections.abc import Callable, Mapping
from datetime import datetime, timedelta
from typing import Any, Final

import structlog
from sqlalchemy import or_, select, update
from sqlalchemy.dialects.postgresql import insert

from clinic.channels.app.conversations import BODY, CONTACT
from clinic.channels.app.outbound import Outbound
from clinic.channels.app.ports import (
    Action,
    ChannelSender,
    Delivery,
    DeliveryFailed,
    NotConnectedSender,
    SendingAccount,
    TemplateCall,
)
from clinic.channels.infra.models import ChannelAccount, ChannelOptOut, Conversation, Message, MessageTemplate
from clinic.db.models import Notification
from clinic.services.availability import utc_now
from clinic.shared.crypto import Crypto, Field, TenantKeys
from clinic.shared.db.unit_of_work import UnitOfWork
from clinic.shared.events import MESSAGE_QUEUED, MESSAGE_STATUS_CHANGED
from clinic.shared.messaging.envelope import Envelope
from clinic.shared.messaging.subscriptions import Subscription
from clinic.shared.outbox import DomainEvent

log = structlog.get_logger(__name__)

CREDENTIALS: Final = Field("channel_accounts", "credentials_ct")
BREAKER_WAIT: Final = timedelta(seconds=60)
LOST_AFTER: Final = timedelta(minutes=10)
RELEASE_LIMIT: Final = 500
PHASE1_KINDS: Final = ("clinic_cancelled", "doctor_leave")
_TEMPLATE_STATE: Final[Mapping[str, str]] = {"template_paused": "paused", "template_disabled": "disabled"}
_OPT_OUT_SOURCE: Final[Mapping[str, str]] = {"telegram": "bot_blocked"}


class Deliveries:
    def __init__(
        self,
        crypto: Crypto,
        outbound: Outbound,
        senders: Mapping[str, ChannelSender],
        *,
        clock: Callable[[], datetime] = utc_now,
    ) -> None:
        self._crypto = crypto
        self._outbound = outbound
        self._senders = dict(senders)
        self._clock = clock

    def subscriptions(self) -> tuple[Subscription, ...]:
        return (
            Subscription("channels.deliver", "notifications", (MESSAGE_QUEUED,), self.deliver),
            Subscription("channels.track_status", "notifications", (MESSAGE_STATUS_CHANGED,), self.track),
        )

    async def deliver(self, envelope: Envelope, uow: UnitOfWork) -> None:
        message_id = uuid.UUID(str(envelope.payload["message_id"]))
        session = uow.session
        message = await session.scalar(select(Message).where(Message.id == message_id).with_for_update())
        if message is None or message.status != "queued":
            return
        notice = await session.scalar(
            select(Notification).where(Notification.message_id == message_id).with_for_update()
        )
        now = self._clock()
        if notice is not None and notice.status == "pending" and (notice.not_before or now) > now:
            return  # held for quiet hours or a breaker; release_held sends it
        conversation = await session.get(Conversation, message.conversation_id)
        account = await session.get(ChannelAccount, conversation.channel_account_id) if conversation else None
        if conversation is None or account is None:
            raise LookupError("the message has no conversation or channel account")
        if notice is not None:
            refusal = await self._outbound.send_refusal(uow, notice, conversation.channel)
            if refusal is not None:
                await self._refused(uow, message, notice, refusal, now)
                return
        keys = await self._crypto.keys(uow.context)
        try:
            sending, delivery = _prepare(keys, message, conversation, account)
            sender = self._senders.get(conversation.channel) or NotConnectedSender()
            provider_id = await sender.send(sending, delivery)
        except DeliveryFailed as failed:
            if failed.error_class == "circuit_open" and notice is not None and notice.urgency != "urgent":
                notice.status, notice.not_before = "pending", now + BREAKER_WAIT
                notice.next_attempt_at = now + BREAKER_WAIT
                log.info("delivery_waits_for_breaker", message_id=str(message.id))
                return
            if not failed.permanent and (failed.error_class != "circuit_open" or notice is None):
                raise
            await self._failed(uow, message, notice, conversation, failed, now)
            return
        await session.execute(
            update(Message)
            .where(Message.id == message.id, Message.created_at == message.created_at)
            .values(status="sent", provider_message_id=provider_id[:255] or None, sent_at=now)
        )
        await session.execute(
            update(Conversation).where(Conversation.id == conversation.id).values(last_outbound_at=now)
        )
        if notice is not None:
            notice.status, notice.sent_at, notice.attempts = "sent", now, notice.attempts + 1
        log.info("message_sent", message_id=str(message.id), channel=conversation.channel)

    async def track(self, envelope: Envelope, uow: UnitOfWork) -> None:
        status = str(envelope.payload["status"])
        message_id = uuid.UUID(str(envelope.payload["message_id"]))
        if status in ("delivered", "read"):
            await uow.session.execute(
                update(Notification)
                .where(Notification.message_id == message_id, Notification.status.in_(("sent", "delivered")))
                .values(status=status)
            )
            return
        if status == "failed":
            await uow.session.execute(
                update(Notification)
                .where(Notification.message_id == message_id, Notification.status != "skipped")
                .values(status="failed", last_error="provider_failed")
            )
            await self._outbound.fall_back(uow, message_id)

    async def _refused(
        self, uow: UnitOfWork, message: Message, notice: Notification, reason: str, now: datetime
    ) -> None:
        """Nothing is sent: the message ends as failed with the reason, the notice as skipped. A notice whose
        holder lost the link to the person keeps no text: it was written for whoever may still act for them,
        so its body and variables are purged now, in place, as retention would (data LLD 5.1 RC-COMM). A
        skipped notice is never retried or fallen back, so nothing reads them again."""
        purged = {"body_ct": None, "body_purged_at": now} if reason == "link_ended" else {}
        await uow.session.execute(
            update(Message)
            .where(Message.id == message.id, Message.created_at == message.created_at)
            .values(status="failed", error_code=reason, **purged)
        )
        notice.status, notice.last_error = "skipped", reason
        if purged:
            notice.variables_ct = None
        log.info("notice_refused_at_send", message_id=str(message.id), reason=reason)

    async def _failed(
        self,
        uow: UnitOfWork,
        message: Message,
        notice: Notification | None,
        conversation: Conversation,
        failed: DeliveryFailed,
        now: datetime,
    ) -> None:
        session = uow.session
        await session.execute(
            update(Message)
            .where(Message.id == message.id, Message.created_at == message.created_at)
            .values(status="failed", error_code=failed.error_class)
        )
        if notice is not None:
            notice.status, notice.last_error, notice.attempts = (
                "failed",
                failed.error_class,
                notice.attempts + 1,
            )
        if failed.opted_out and conversation.account_holder_id is not None:
            await session.execute(
                insert(ChannelOptOut)
                .values(
                    account_holder_id=conversation.account_holder_id,
                    channel=conversation.channel,
                    source=_OPT_OUT_SOURCE.get(conversation.channel, "provider"),
                    opted_out_at=now,
                )
                .on_conflict_do_nothing()
            )
        state = _TEMPLATE_STATE.get(failed.error_class)
        if state is not None and message.template_id is not None:
            await session.execute(
                update(MessageTemplate)
                .where(MessageTemplate.id == message.template_id)
                .values(approval_status=state, last_synced_at=now)
            )
            log.warning("template_marked", template_id=str(message.template_id), state=state)
        log.warning(
            "message_failed",
            message_id=str(message.id),
            channel=conversation.channel,
            error_class=failed.error_class,
            provider_code=failed.provider_code,
        )
        if notice is not None:
            await self._outbound.fall_back(uow, message.id)


async def release_held(uow: UnitOfWork, now: datetime) -> int:
    """Queue the notices whose wait ended, and any whose event was lost; once per row per run."""
    rows = (
        await uow.session.scalars(
            select(Notification)
            .where(
                Notification.message_id.is_not(None),
                Notification.kind.not_in(PHASE1_KINDS),
                or_(
                    (Notification.status == "pending") & (Notification.next_attempt_at <= now),
                    (Notification.status == "sending") & (Notification.next_attempt_at <= now - LOST_AFTER),
                ),
            )
            .order_by(Notification.next_attempt_at)
            .limit(RELEASE_LIMIT)
            .with_for_update(skip_locked=True)
        )
    ).all()
    for row in rows:
        if row.message_id is None:
            continue
        row.status, row.not_before, row.next_attempt_at = "sending", None, now
        payload = {"message_id": row.message_id, "channel": row.channel or "unknown"}
        uow.outbox.add(DomainEvent.of(MESSAGE_QUEUED, row.message_id, payload))
    return len(rows)


def _prepare(
    keys: TenantKeys, message: Message, conversation: Conversation, account: ChannelAccount
) -> tuple[SendingAccount, Delivery]:
    if account.status != "active" or account.credentials_ct is None:
        raise DeliveryFailed("account_inactive", permanent=True)
    if conversation.external_thread_key_ct is None or message.body_ct is None:
        raise DeliveryFailed("no_content", permanent=True)
    body: dict[str, Any] = json.loads(keys.open_text(BODY, message.id, message.body_ct))
    delivery = Delivery(
        message_id=message.id,
        to=keys.open_text(CONTACT, conversation.id, conversation.external_thread_key_ct),
        text=str(body.get("text") or ""),
        template=_template_call(conversation.channel, body),
        actions=_actions(body.get("actions")),
    )
    sending = SendingAccount(
        account.id,
        account.channel,
        account.external_account_id,
        keys.open_text(CREDENTIALS, account.id, account.credentials_ct),
    )
    return sending, delivery


def _template_call(channel: str, body: Mapping[str, Any]) -> TemplateCall | None:
    name, locale, params = body.get("template"), body.get("locale"), body.get("params")
    if channel != "whatsapp" or not isinstance(name, str) or not isinstance(locale, str):
        return None
    values = tuple(str(value) for value in params) if isinstance(params, list) else ()
    return TemplateCall(name, locale, values)


def _actions(value: object) -> tuple[tuple[Action, ...], ...]:
    if not isinstance(value, list):
        return ()
    rows: list[tuple[Action, ...]] = []
    for row in value:
        if isinstance(row, list):
            rows.append(
                tuple(
                    Action(str(item["label"]), str(item["payload"]))
                    for item in row
                    if isinstance(item, dict) and "label" in item and "payload" in item
                )
            )
    return tuple(row for row in rows if row)
