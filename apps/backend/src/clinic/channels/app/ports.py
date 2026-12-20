"""What the channels context needs from each provider's adapter (backend LLD 10.1 "The adapter port").

The business code hands an adapter a `Delivery`: the recipient's address on the channel, the text a patient
reads and, where the provider stores approved templates, the template call. It gets back the provider's
message id, or `DeliveryFailed` with a normalised error class and whether a repeat could succeed (10.12).
No provider payload, error body or SDK type crosses this port.
"""

from dataclasses import dataclass, field
from typing import Protocol
from uuid import UUID


@dataclass(frozen=True, slots=True)
class TemplateCall:
    name: str
    locale: str
    params: tuple[str, ...] = field(default=(), repr=False)


@dataclass(frozen=True, slots=True)
class Action:
    label: str
    payload: str  # v1:<kind>:<value>, ids only (backend LLD 10.1)


@dataclass(frozen=True, slots=True)
class Delivery:
    message_id: UUID
    to: str = field(repr=False)
    text: str = field(repr=False)
    template: TemplateCall | None = None
    actions: tuple[tuple[Action, ...], ...] = ()


@dataclass(frozen=True, slots=True)
class SendingAccount:
    """A channel account with its decrypted credentials, for one send only."""

    id: UUID | None
    channel: str
    external_account_id: str
    credentials: str = field(repr=False)


class DeliveryFailed(Exception):  # noqa: N818  # the port's name in backend LLD 10.1
    """`error_class` is a short code (never provider text); `permanent` means a repeat cannot succeed and the
    next channel takes over; `opted_out` means the person blocked us on this channel."""

    def __init__(
        self, error_class: str, *, permanent: bool, provider_code: str | None = None, opted_out: bool = False
    ) -> None:
        super().__init__(f"{error_class} permanent={permanent} code={provider_code}")
        self.error_class = error_class
        self.permanent = permanent
        self.provider_code = provider_code
        self.opted_out = opted_out


class ChannelSender(Protocol):
    async def send(self, account: SendingAccount, delivery: Delivery) -> str:
        """One send; the provider's message id."""
        ...


class NotConnectedSender:
    """A channel whose provider is not chosen or not configured here (SMS until BE-22 picks one, email until
    SES is set up): every send fails permanently, so the next channel takes over."""

    async def send(self, account: SendingAccount, delivery: Delivery) -> str:
        raise DeliveryFailed("provider_not_connected", permanent=True)
