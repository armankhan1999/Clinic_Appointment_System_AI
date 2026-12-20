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
For a status, the outbound message with that provider id moves forward only, `failed` being terminal; each
state's time is kept even when it arrives out of order, and `message.status_changed` is staged when the
status moves.

Logs carry ids only: never the contact, the name or the text (E03-S02-AC6).
"""

import json
import uuid
from collections.abc import Mapping
from datetime import timedelta
from typing import Final

import structlog
from opentelemetry import metrics
from sqlalchemy import select, update
from sqlalchemy.dialects.postgresql import insert

from clinic.channels.domain.messages import InboundMessage, StatusUpdate, moves_forward
from clinic.channels.infra.models import ChannelAccount, Conversation, Message
from clinic.channels.infra.parsing import telegram_event, whatsapp_event
from clinic.shared.crypto import BlindIndexDomain, Crypto, Field, TenantKeys
from clinic.shared.db.unit_of_work import UnitOfWork
from clinic.shared.events import MESSAGE_RECEIVED, MESSAGE_STATUS_CHANGED
from clinic.shared.observability import Counter
from clinic.shared.outbox import DomainEvent
from clinic.shared.webhooks.inbox import InboxItem, Outcome, Processor

log = structlog.get_logger(__name__)

CONTACT: Final = Field("conversations", "external_thread_key_ct")
BODY: Final = Field("messages", "body_ct")
BODY_DAYS: Final = 365
SERVICE_WINDOW: Final = timedelta(hours=24)
_DOMAINS: Final[Mapping[str, BlindIndexDomain]] = {"whatsapp": "wa_id", "telegram": "telegram_chat"}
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
        conversation_id = await self._conversation(uow, keys, account, message)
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

    async def _conversation(
        self, uow: UnitOfWork, keys: TenantKeys, account: ChannelAccount, message: InboundMessage
    ) -> uuid.UUID:
        domain = _DOMAINS[message.channel]
        candidates = keys.blind_index_candidates(domain, message.sender.value)
        found = await self._open_conversation(uow, account.id, candidates)
        if found is not None:
            return found
        conversation_id = uuid.uuid7()
        contact = keys.seal(CONTACT, conversation_id, message.sender.value)
        index = keys.blind_index(domain, message.sender.value)
        await uow.session.execute(
            insert(Conversation)
            .values(
                id=conversation_id,
                channel_account_id=account.id,
                channel=message.channel,
                branch_id=account.branch_id,
                external_thread_key_ct=contact.ciphertext,
                enc_key_version=contact.key_version,
                external_thread_key_bidx=index.value,
                bidx_key_version=index.key_version,
            )
            .on_conflict_do_nothing()
        )
        # A message from the same contact processed at the same time may have opened it first.
        found = await self._open_conversation(uow, account.id, candidates)
        if found is None:
            raise LookupError("the conversation could not be opened")
        return found

    @staticmethod
    async def _open_conversation(
        uow: UnitOfWork, account_id: uuid.UUID, candidates: tuple[bytes, ...]
    ) -> uuid.UUID | None:
        return await uow.session.scalar(
            select(Conversation.id)
            .where(
                Conversation.channel_account_id == account_id,
                Conversation.external_thread_key_bidx.in_(candidates),
                Conversation.status != "closed",
            )
            .with_for_update()
        )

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
    content = {"text": message.text, "action": message.action, "name": message.sender_name}
    return json.dumps({k: v for k, v in content.items() if v is not None}, ensure_ascii=False).encode()
