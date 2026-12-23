"""Inbound messages and delivery statuses, from the webhook inbox into conversations (E03-S02-T03, E03-S08;
backend LLD 10.1).

The processors run in the worker, in the tenant's unit of work the inbox handler opened, for a row the
gateway routed to that tenant by the receiving account alone (P2-S03-AC1). For a message:
- the channel account is the tenant's account with that external id; without one the row is ignored;
- the conversation is the open one with this contact on that account, found by the contact's blind index
  under every live index key, or a new one, the contact stored encrypted (data LLD 5.6);
- the message is stored with its body encrypted, kept 365 days (data LLD retention: bodies 365 days after the
  conversation's last message), and `message.received` is staged for the assistant;
- a WhatsApp message opens the 24-hour customer service window from the time it was sent.
A template's status change (E03-S04-AC3) moves the template with that Meta id on the business account that
sent it (`templates.apply_status`). For a status, the outbound message with that provider id moves forward
only, `failed` being terminal; each state's time is kept even when it arrives out of order, and
`message.status_changed` is staged when the status moves.

Logs carry ids only: never the contact, the name or the text (E03-S02-AC6).
"""

import json
import uuid
from datetime import timedelta
from typing import Final

import structlog
from opentelemetry import metrics
from sqlalchemy import select, update
from sqlalchemy.dialects.postgresql import insert

from clinic.channels.app.conversations import BODY, open_conversation
from clinic.channels.app.templates import apply_status
from clinic.channels.domain.messages import InboundMessage, StatusUpdate, moves_forward
from clinic.channels.infra.models import ChannelAccount, Conversation, Message
from clinic.channels.infra.parsing import telegram_event, whatsapp_event
from clinic.channels.infra.whatsapp.templates import template_status_body
from clinic.shared.aadhaar import scrub_aadhaar
from clinic.shared.crypto import Crypto
from clinic.shared.db.unit_of_work import UnitOfWork
from clinic.shared.events import MESSAGE_RECEIVED, MESSAGE_STATUS_CHANGED
from clinic.shared.observability import Counter
from clinic.shared.outbox import DomainEvent
from clinic.shared.webhooks.inbox import InboxItem, Outcome, Processor

log = structlog.get_logger(__name__)

BODY_DAYS: Final = 365
SERVICE_WINDOW: Final = timedelta(hours=24)
_TIME_COLUMNS: Final = {"sent": "sent_at", "delivered": "delivered_at", "read": "read_at"}


class InboundProcessor:
    def __init__(self, crypto: Crypto, *, counter: Counter | None = None) -> None:
        self._crypto = crypto
        self._ignored = counter or metrics.get_meter(__name__).create_counter(
            "inbound_events_ignored", description="Inbox events no conversation took, by channel and reason"
        )

    def processors(self) -> dict[str, Processor]:
        """For `InboxHandler` on the inbox-messaging queue."""
        return {"whatsapp": self.whatsapp, "telegram": self.telegram}

    async def whatsapp(self, uow: UnitOfWork, item: InboxItem) -> Outcome:
        if item.event_type == "template_status":
            change = template_status_body(item.body)
            account = json.loads(item.body).get("business_account_id") if change is not None else None
            if change is None or not isinstance(account, str):
                return self._ignore("whatsapp", "unreadable")
            if not await apply_status(uow, account, change):
                return self._ignore("whatsapp", "unknown_template")
            return "processed"
        event = whatsapp_event(item.body)
        if isinstance(event, StatusUpdate):
            return await self._status(uow, event)
        if event is None:
            return self._ignore("whatsapp", "unreadable")
        return await self._message(uow, event)

    async def telegram(self, uow: UnitOfWork, item: InboxItem) -> Outcome:
        bot_id = item.provider_event_id.partition(":")[0]  # {bot_id}:{update_id}
        event = telegram_event(bot_id, item.body)
        if event is None:
            return self._ignore("telegram", "unreadable")
        return await self._message(uow, event)

    def _ignore(self, channel: str, reason: str) -> Outcome:
        self._ignored.add(1, {"channel": channel, "reason": reason})
        log.info("inbound_event_ignored", channel=channel, reason=reason)
        return "ignored"

    async def _message(self, uow: UnitOfWork, message: InboundMessage) -> Outcome:
        account = await uow.session.scalar(
            select(ChannelAccount).where(
                ChannelAccount.channel == message.channel,
                ChannelAccount.external_account_id == message.account_key,
                ChannelAccount.status.in_(("setup", "active", "suspended")),
            )
        )
        if account is None:
            return self._ignore(message.channel, "no_channel_account")
        keys = await self._crypto.keys(uow.context)
        conversation_id = await open_conversation(
            uow,
            keys,
            account_id=account.id,
            branch_id=account.branch_id,
            channel=message.channel,
            contact=message.sender.value,
        )
        message_id = uuid.uuid7()
        sealed = keys.seal(BODY, message_id, _body(message))
        await uow.session.execute(
            insert(Message).values(
                id=message_id,
                conversation_id=conversation_id,
                direction="inbound",
                sender_kind="patient",
                provider_message_id=message.provider_message_id[:255],
                kind=message.kind,
                body_ct=sealed.ciphertext,
                enc_key_version=sealed.key_version,
                status="received",
                body_purge_after=message.sent_at + timedelta(days=BODY_DAYS),
            )
        )
        window = message.sent_at + SERVICE_WINDOW if message.channel == "whatsapp" else None
        await uow.session.execute(
            update(Conversation)
            .where(Conversation.id == conversation_id)
            .values(
                last_inbound_at=message.sent_at,
                service_window_ends_at=window,
                status="open",
            )
        )
        uow.outbox.add(
            DomainEvent.of(
                MESSAGE_RECEIVED,
                conversation_id,
                {
                    "message_id": message_id,
                    "conversation_id": conversation_id,
                    "channel": message.channel,
                    "sent_at": message.sent_at,
                },
            )
        )
        log.info(
            "inbound_message_stored",
            channel=message.channel,
            message_id=str(message_id),
            conversation_id=str(conversation_id),
            kind=message.kind,
        )
        return "processed"

    async def _status(self, uow: UnitOfWork, status: StatusUpdate) -> Outcome:
        row = (
            await uow.session.execute(
                select(Message.id, Message.created_at, Message.conversation_id, Message.status)
                .where(
                    Message.provider_message_id == status.provider_message_id, Message.direction == "outbound"
                )
                .order_by(Message.created_at.desc())
                .limit(1)
                .with_for_update()
            )
        ).one_or_none()
        if row is None:
            return self._ignore(status.channel, "unknown_message")
        values: dict[str, object] = {}
        if (column := _TIME_COLUMNS.get(status.status)) is not None:
            values[column] = status.at
        moved = moves_forward(row.status, status.status)
        if moved:
            values["status"] = status.status
            if status.status == "failed":
                values["error_code"] = status.error_code
        if values:
            await uow.session.execute(
                update(Message)
                .where(Message.id == row.id, Message.created_at == row.created_at)
                .values(**values)
            )
        if not moved:
            return "ignored"
        uow.outbox.add(
            DomainEvent.of(
                MESSAGE_STATUS_CHANGED,
                row.id,
                {"message_id": row.id, "conversation_id": row.conversation_id, "status": status.status},
            )
        )
        log.info("message_status_changed", message_id=str(row.id), status=status.status)
        return "processed"


def _body(message: InboundMessage) -> bytes:
    """What is sealed and kept of a message: never an Aadhaar number (NFR-PRIV-7)."""
    text = scrub_aadhaar(message.text) if message.text is not None else None
    name = scrub_aadhaar(message.sender_name) if message.sender_name is not None else None
    content = {"text": text, "action": message.action, "name": name}
    return json.dumps({k: v for k, v in content.items() if v is not None}, ensure_ascii=False).encode()
