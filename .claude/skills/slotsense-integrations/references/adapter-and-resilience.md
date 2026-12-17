# Adapter interfaces and resilience

The LLD section 10 defines the concrete adapters. These sketches show the shape every adapter follows;
names are illustrative.

## Interfaces (sketch)

```python
from collections.abc import Mapping
from typing import Protocol
from uuid import UUID


class ChannelAdapter(Protocol):
    """WhatsApp, Telegram, SMS, email, web chat: one transport-neutral message model (Phase 1 pattern)."""

    async def send(self, conn: "ChannelConnection", message: "OutboundMessage", *, idempotency_key: str) -> "SendResult": ...
    def verify(self, headers: Mapping[str, str], raw_body: bytes) -> bool: ...
    def parse(self, raw_body: bytes) -> list["InboundEvent"]: ...


class PaymentGateway(Protocol):
    async def create_payment_link(self, conn: "MerchantConnection", intent: "PaymentIntent", *, idempotency_key: str) -> "PaymentLink": ...
    async def fetch_payment(self, conn: "MerchantConnection", provider_payment_id: str) -> "PaymentStatus": ...
    async def refund(self, conn: "MerchantConnection", refund: "RefundRequest", *, idempotency_key: str) -> "RefundResult": ...
    def verify(self, headers: Mapping[str, str], raw_body: bytes, webhook_secret: bytes) -> bool: ...
    def parse(self, raw_body: bytes) -> "GatewayEvent": ...


class HisConnector(Protocol):
    async def find_slots(self, conn: "ConnectorConfig", query: "SlotQuery") -> list["ExternalSlot"]: ...
    async def hold_slot(self, conn: "ConnectorConfig", slot: "ExternalSlot", *, idempotency_key: str) -> "Hold": ...
    async def confirm(self, conn: "ConnectorConfig", hold: "Hold", patient_ref: UUID) -> "Confirmation": ...
    async def cancel(self, conn: "ConnectorConfig", booking_ref: str, *, idempotency_key: str) -> None: ...
```

Rules:

- Inputs and outputs are our own frozen dataclasses or Pydantic models. Provider JSON never leaves the
  adapter.
- `conn` carries the tenant's decrypted credentials for this call only; never cache decrypted secrets
  beyond the call or log them.
- Errors map to a small taxonomy: `RetryableProviderError` (timeout, 429, 5xx),
  `PermanentProviderError` (4xx validation), `AuthorizationRevokedError` (token revoked or expired beyond
  refresh), `OutcomeUnknownError` (timeout after sending). Services decide what to do with each.
- Pass an idempotency key to providers that support one, derived from our event or intent id, so a retry
  never creates a second payment link, message or booking.

## Resilience defaults (Proposed; tune per provider in the LLD)

| Setting | Default |
|---|---|
| Connect timeout | 2 s |
| Read timeout, and one whole attempt | 10 s (LLM and HIS calls per their own budgets, LLD 10.12) |
| Retries | up to 3 after the first attempt, full jitter over 1, 2 and 4 s, honour `Retry-After` up to 30 s; only idempotent calls |
| Circuit breaker | open when 50% of calls fail within 60 s; one probe every 30 s (P4-S05-T02, not built yet) |
| Per-tenant concurrency | cap per provider connection in the worker |

Breakers are keyed per provider and per tenant connection. An open breaker produces a catalogued error and
the story's fallback (chat: "we will reply shortly" plus a handoff ticket; staff: a clear message and a
retry later).

## Credentials lifecycle

- Connect: OAuth or embedded signup in the staff console (tenant admin role), state parameter for CSRF,
  tokens exchanged server-to-server, stored encrypted with the scopes and expiry.
- Refresh before expiry from the scheduler; alert the tenant admin before a refresh token expires.
- Revocation events (`account.app.authorization_revoked` for Razorpay) disable the connection, stop sends,
  notify the tenant admin and audit-log the change.
- Rotation of our platform secrets (Meta App Secret, webhook secrets) supports two valid secrets during the
  overlap.

## Outbound webhooks

For HIS systems and partners that subscribe to our events (ADR-220).

- Per-tenant subscription: HTTPS URL, event types, secret, status.
- Signature (Proposed scheme): header with a Unix timestamp and an HMAC-SHA256 over
  `timestamp + "." + raw_body` with the subscription secret; receivers reject old timestamps.
- Body: `event_id`, `type`, `version`, `occurred_at`, data with ids and only the fields the subscription is
  entitled to.
- Delivery from `worker`, with retries and backoff, a DLQ, a replay endpoint for the tenant admin, and a
  delivery log (status, latency, no bodies).
- SSRF protection (OWASP API7:2023 Server Side Request Forgery): HTTPS only, resolve the host and refuse
  private, loopback and link-local addresses and cloud metadata addresses, no redirects, egress through a
  controlled path.
