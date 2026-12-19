"""The transport-neutral message model (backend LLD 10.1; E03-S02): what a channel adapter makes of a
provider's event, before any tenant table is touched.

`Address.value` is the contact's identity on the channel (a WhatsApp id, a Telegram chat id): personal data,
so no repr shows it, and it is stored only encrypted with a blind index.
"""

from dataclasses import dataclass, field
from datetime import datetime
from typing import Final, Literal

type ChannelName = Literal["whatsapp", "telegram", "sms", "email", "webchat", "voice"]
type InboundKind = Literal["text", "interactive", "media", "location"]
type DeliveryStatus = Literal["queued", "sent", "delivered", "read", "failed"]

# Forward-only order of delivery states (backend LLD 10.1); `failed` is terminal, after queued or sent only.
STATUS_ORDER: Final[dict[str, int]] = {"received": 0, "queued": 1, "sent": 2, "delivered": 3, "read": 4}
MAX_TEXT_CHARS: Final = 4096


@dataclass(frozen=True, slots=True)
class Address:
    channel: ChannelName
    value: str = field(repr=False)


@dataclass(frozen=True, slots=True, repr=False)
class InboundMessage:
    """A contact's message to one of our channel accounts (`account_key`: phone number id, bot id)."""

    channel: ChannelName
    account_key: str
    sender: Address
    provider_message_id: str
    sent_at: datetime
    kind: InboundKind
    text: str | None = None
    action: str | None = None  # the id of a tapped button or list row
    sender_name: str | None = None


@dataclass(frozen=True, slots=True)
class StatusUpdate:
    """A provider's delivery report for one of our outbound messages."""

    channel: ChannelName
    provider_message_id: str
    status: DeliveryStatus
    at: datetime
    error_code: str | None = None
    pricing_category: str | None = None
    billable: bool | None = None


def moves_forward(current: str, new: DeliveryStatus) -> bool:
    """Whether `new` may replace `current`: later states only, and `failed` only before delivery."""
    if current == "failed" or current == new:
        return False
    if new == "failed":
        return STATUS_ORDER.get(current, 0) <= STATUS_ORDER["sent"]
    return STATUS_ORDER[new] > STATUS_ORDER.get(current, 0)
