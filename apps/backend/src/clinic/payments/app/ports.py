"""What the payments context needs from a gateway's adapter (backend LLD 10.9 "PaymentGateway").

No provider payload, error body or SDK type crosses this port. Tokens travel as `SecretStr` and are opened
only for the one call that needs them. A failed call raises `GatewayCallFailed` with a short code and whether
the outcome is unknown (a timeout), so the caller keeps the record Pending instead of guessing.
"""

from collections.abc import Mapping, Sequence
from dataclasses import dataclass, field
from datetime import date, datetime
from typing import Literal, Protocol
from uuid import UUID

from pydantic import SecretStr

from clinic.payments.domain.state_machine import GatewayEvent

type Provider = Literal["razorpay", "cashfree", "payu"]


@dataclass(frozen=True, slots=True)
class GatewayCapabilities:
    """What this gateway and the hospital's account can do. `single_use_qr` is false for a gateway that
    cannot make a single-use, fixed-amount QR (E19-S05 notes); `settlement_report` false means finance
    uploads the settlement file instead (E19-S08-T09)."""

    payment_links: bool = True
    single_use_qr: bool = False
    native_whatsapp_card: bool = False
    settlement_report: bool = False


@dataclass(frozen=True, slots=True)
class GatewayTokens:
    access_token: SecretStr
    refresh_token: SecretStr
    access_expires_at: datetime
    refresh_expires_at: datetime | None
    merchant_account_id: str
    merchant_name: str | None = field(default=None, repr=False)


@dataclass(frozen=True, slots=True)
class GatewayCall:
    """The account a call acts for: its tokens, opened for this call only."""

    gateway_account_id: UUID
    merchant_account_id: str
    access_token: SecretStr


@dataclass(frozen=True, slots=True)
class IntentRef:
    """What a gateway may know of an intent: our id (its reference), the amount and the purpose code."""

    intent_id: UUID
    amount_paise: int
    currency: str
    purpose: str


@dataclass(frozen=True, slots=True)
class GatewayLink:
    link_ref: str
    url: str = field(repr=False)
    expires_at: datetime


@dataclass(frozen=True, slots=True)
class GatewayQr:
    qr_ref: str
    image_payload: str = field(repr=False)  # the UPI intent string the QR encodes
    closes_at: datetime


@dataclass(frozen=True, slots=True)
class GatewayStatus:
    """What the gateway says of a reference now; `captured` carries the payment when there is one."""

    reference: str
    paid: bool
    provider_payment_id: str | None = None
    amount_paise: int | None = None
    currency: str | None = None
    method: str | None = None
    captured_at: datetime | None = None
    link_expired: bool = False
    link_ref: str | None = None  # the gateway's link for the reference, when it made one


type RefundState = Literal["pending", "processed", "failed"]


@dataclass(frozen=True, slots=True)
class GatewayRefund:
    provider_refund_id: str
    state: RefundState
    amount_paise: int


@dataclass(frozen=True, slots=True)
class SettlementLine:
    """One line of a day's gateway report: a payment, a refund or a settlement batch."""

    kind: Literal["payment", "refund", "settlement"]
    provider_ref: str
    amount_paise: int
    reference: str | None = None  # our intent id or refund id, when the gateway kept it
    payment_ref: str | None = None  # the payment a refund belongs to
    fees_paise: int = 0
    tax_paise: int = 0
    settled_on: date | None = None
    utr: str | None = None
    settlement_ref: str | None = None  # for a payment or refund: the batch it was settled in


class GatewayCallFailed(Exception):  # noqa: N818  # the port's name, as DeliveryFailed in channels
    """`code` is a short code (never provider text). `unknown` means the request may have taken effect (a
    timeout or a dropped connection): the caller keeps the record Pending and polls. `rejected` means the
    gateway refused the request itself as invalid."""

    def __init__(self, code: str, *, unknown: bool = False, rejected: bool = False) -> None:
        super().__init__(f"{code} unknown={unknown} rejected={rejected}")
        self.code = code
        self.unknown = unknown
        self.rejected = rejected


class PaymentGateway(Protocol):
    provider: Provider

    def capabilities(self) -> GatewayCapabilities: ...

    # connection (partner OAuth: we never hold the hospital's API key)
    def authorize_url(self, state: str, redirect_uri: str) -> str: ...

    async def exchange_code(self, code: SecretStr, redirect_uri: str) -> GatewayTokens: ...

    async def refresh(self, refresh_token: SecretStr) -> GatewayTokens: ...

    async def revoke(self, call: GatewayCall) -> None: ...

    async def register_webhook(self, call: GatewayCall, url: str, secret: SecretStr) -> str:
        """Have the gateway send the account's payment, link, QR and refund events to `url`, signed with
        `secret`; the gateway's id of that webhook. Until the partner adapter exists the partner app's own
        webhook, signed with RAZORPAY_WEBHOOK_SECRETS, is what delivers them."""
        ...

    # collecting
    async def create_link(
        self, call: GatewayCall, intent: IntentRef, *, expire_by: datetime, upi_only: bool
    ) -> GatewayLink: ...

    async def cancel_link(self, call: GatewayCall, link_ref: str) -> None: ...

    async def create_upi_qr(
        self, call: GatewayCall, intent: IntentRef, *, close_by: datetime
    ) -> GatewayQr: ...

    async def close_qr(self, call: GatewayCall, qr_ref: str) -> None: ...

    async def fetch_by_reference(self, call: GatewayCall, reference: str) -> GatewayStatus | None: ...

    # refunds and settlement
    async def refund(
        self, call: GatewayCall, payment_ref: str, amount_paise: int, *, idempotency_key: str
    ) -> GatewayRefund: ...

    async def fetch_refund(self, call: GatewayCall, refund_ref: str) -> GatewayRefund: ...

    async def settlements(self, call: GatewayCall, business_date: date) -> Sequence[SettlementLine]: ...

    # webhooks: the signature is verified in the gateway process before this is called
    def parse_event(self, body: bytes, headers: Mapping[str, str]) -> GatewayEvent | None: ...
