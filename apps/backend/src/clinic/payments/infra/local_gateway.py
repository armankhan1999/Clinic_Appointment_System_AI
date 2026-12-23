"""Gateways for a process without the Razorpay partner adapter (backend LLD 10.9).

`LocalGateway` is for development and tests only (settings refuse it in production): it answers like the
gateway does, from the request alone, and moves no money. Its links point at the reserved `.invalid` domain
(RFC 2606), so nothing a patient could open. A payment is made by posting a signed Razorpay-shaped webhook to
the gateway process (`scripts/simulate_payment.py`), so the confirmation runs the real verify, store and
state-machine path. Its webhooks are parsed like Razorpay's.

`NotConnectedGateway` is every other environment until the partner adapter is built (E19-S01-T01 is blocked on
the Technology Partner account): connecting says so, and every call fails without effect.
"""

import hashlib
import secrets
from collections.abc import Callable, Mapping, Sequence
from datetime import UTC, date, datetime, timedelta
from typing import Final
from urllib.parse import urlencode

from pydantic import SecretStr

from clinic.payments.app.ports import (
    GatewayCall,
    GatewayCallFailed,
    GatewayCapabilities,
    GatewayLink,
    GatewayQr,
    GatewayRefund,
    GatewayStatus,
    GatewayTokens,
    IntentRef,
    Provider,
    SettlementLine,
)
from clinic.payments.domain.errors import GatewayNotConnected
from clinic.payments.domain.state_machine import GatewayEvent
from clinic.payments.infra import razorpay_events

LOCAL_CODE_PREFIX: Final = "local-"
LOCAL_MERCHANT: Final = "acc_local"
_PAY_HOST: Final = "https://pay.local.invalid"
_TOKEN_DAYS: Final = 90  # Razorpay's access tokens last 90 days (backend LLD 10.9)
_REFRESH_DAYS: Final = 180


def _ref(prefix: str, *parts: object) -> str:
    digest = hashlib.sha256("|".join(str(part) for part in parts).encode()).hexdigest()[:14]
    return f"{prefix}_{digest}"


class LocalGateway:
    provider: Provider = "razorpay"

    def __init__(self, *, clock: Callable[[], datetime] = lambda: datetime.now(UTC)) -> None:
        self._clock = clock

    def capabilities(self) -> GatewayCapabilities:
        return GatewayCapabilities(payment_links=True, single_use_qr=True, settlement_report=False)

    def authorize_url(self, state: str, redirect_uri: str) -> str:
        """Straight back to our callback with a code, as the gateway does once the hospital approves."""
        code = LOCAL_CODE_PREFIX + secrets.token_urlsafe(18)
        return f"{redirect_uri}?{urlencode({'code': code, 'state': state})}"

    async def exchange_code(self, code: SecretStr, redirect_uri: str) -> GatewayTokens:
        if not code.get_secret_value().startswith(LOCAL_CODE_PREFIX):
            raise GatewayCallFailed("invalid_grant", rejected=True)
        return self._tokens()

    async def refresh(self, refresh_token: SecretStr) -> GatewayTokens:
        return self._tokens()

    async def revoke(self, call: GatewayCall) -> None:
        return None

    async def register_webhook(self, call: GatewayCall, url: str, secret: SecretStr) -> str:
        if not url.startswith("https://") or not secret.get_secret_value():
            raise GatewayCallFailed("invalid_webhook", rejected=True)
        return _ref("hook", call.gateway_account_id, url)

    async def create_link(
        self, call: GatewayCall, intent: IntentRef, *, expire_by: datetime, upi_only: bool
    ) -> GatewayLink:
        link = _ref("plink", call.gateway_account_id, intent.intent_id)
        return GatewayLink(link_ref=link, url=f"{_PAY_HOST}/{link}", expires_at=expire_by)

    async def cancel_link(self, call: GatewayCall, link_ref: str) -> None:
        return None

    async def create_upi_qr(self, call: GatewayCall, intent: IntentRef, *, close_by: datetime) -> GatewayQr:
        qr = _ref("qr", call.gateway_account_id, intent.intent_id)
        rupees = f"{intent.amount_paise // 100}.{intent.amount_paise % 100:02d}"
        payload = f"upi://pay?{urlencode({'pa': 'local@invalid', 'am': rupees, 'cu': 'INR', 'tr': qr})}"
        return GatewayQr(qr_ref=qr, image_payload=payload, closes_at=close_by)

    async def close_qr(self, call: GatewayCall, qr_ref: str) -> None:
        return None

    async def fetch_by_reference(self, call: GatewayCall, reference: str) -> GatewayStatus | None:
        return None  # keeps nothing: only a simulated webhook pays

    async def refund(
        self, call: GatewayCall, payment_ref: str, amount_paise: int, *, idempotency_key: str
    ) -> GatewayRefund:
        return GatewayRefund(_ref("rfnd", payment_ref, idempotency_key), "pending", amount_paise)

    async def fetch_refund(self, call: GatewayCall, refund_ref: str) -> GatewayRefund:
        raise GatewayCallFailed("not_found", rejected=True)

    async def settlements(self, call: GatewayCall, business_date: date) -> Sequence[SettlementLine]:
        raise GatewayCallFailed("not_supported", rejected=True)

    def parse_event(self, body: bytes, headers: Mapping[str, str]) -> GatewayEvent | None:
        return razorpay_events.parse_event(body, headers)

    def _tokens(self) -> GatewayTokens:
        now = self._clock()
        return GatewayTokens(
            access_token=SecretStr(secrets.token_urlsafe(24)),
            refresh_token=SecretStr(secrets.token_urlsafe(24)),
            access_expires_at=now + timedelta(days=_TOKEN_DAYS),
            refresh_expires_at=now + timedelta(days=_REFRESH_DAYS),
            merchant_account_id=LOCAL_MERCHANT,
            merchant_name="Local test merchant",
        )


class NotConnectedGateway:
    provider: Provider = "razorpay"

    def capabilities(self) -> GatewayCapabilities:
        return GatewayCapabilities(payment_links=False)

    def authorize_url(self, state: str, redirect_uri: str) -> str:
        raise GatewayNotConnected(
            "Connecting a payment gateway is not available yet. SlotSense will tell you when it is ready."
        )

    async def exchange_code(self, code: SecretStr, redirect_uri: str) -> GatewayTokens:
        raise GatewayCallFailed("provider_not_connected", rejected=True)

    async def refresh(self, refresh_token: SecretStr) -> GatewayTokens:
        raise GatewayCallFailed("provider_not_connected", rejected=True)

    async def revoke(self, call: GatewayCall) -> None:
        raise GatewayCallFailed("provider_not_connected", rejected=True)

    async def register_webhook(self, call: GatewayCall, url: str, secret: SecretStr) -> str:
        raise GatewayCallFailed("provider_not_connected", rejected=True)

    async def create_link(
        self, call: GatewayCall, intent: IntentRef, *, expire_by: datetime, upi_only: bool
    ) -> GatewayLink:
        raise GatewayCallFailed("provider_not_connected", rejected=True)

    async def cancel_link(self, call: GatewayCall, link_ref: str) -> None:
        raise GatewayCallFailed("provider_not_connected", rejected=True)

    async def create_upi_qr(self, call: GatewayCall, intent: IntentRef, *, close_by: datetime) -> GatewayQr:
        raise GatewayCallFailed("provider_not_connected", rejected=True)

    async def close_qr(self, call: GatewayCall, qr_ref: str) -> None:
        raise GatewayCallFailed("provider_not_connected", rejected=True)

    async def fetch_by_reference(self, call: GatewayCall, reference: str) -> GatewayStatus | None:
        raise GatewayCallFailed("provider_not_connected", rejected=True)

    async def refund(
        self, call: GatewayCall, payment_ref: str, amount_paise: int, *, idempotency_key: str
    ) -> GatewayRefund:
        raise GatewayCallFailed("provider_not_connected", rejected=True)

    async def fetch_refund(self, call: GatewayCall, refund_ref: str) -> GatewayRefund:
        raise GatewayCallFailed("provider_not_connected", rejected=True)

    async def settlements(self, call: GatewayCall, business_date: date) -> Sequence[SettlementLine]:
        raise GatewayCallFailed("provider_not_connected", rejected=True)

    def parse_event(self, body: bytes, headers: Mapping[str, str]) -> GatewayEvent | None:
        return razorpay_events.parse_event(body, headers)
