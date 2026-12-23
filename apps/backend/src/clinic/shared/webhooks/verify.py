"""Verify a provider's webhook signature on the exact raw body, before anything is parsed or stored.

Backend LLD 7.6 (ADR-209), backlog P4-S04-AC4. Each provider signs the raw body with HMAC-SHA256 and sends the
lowercase hex digest in a header:

- Meta: `X-Hub-Signature-256: sha256=<hex>`, keyed with the App Secret
  (developers.facebook.com/docs/graph-api/webhooks/getting-started, fetched 15 Dec 2026).
- Razorpay: `X-Razorpay-Signature: <hex>`, keyed with the webhook secret, not the API key secret
  (razorpay.com/docs/webhooks/validate-test/, fetched 15 Dec 2026).

The body is read with a size cap (413 above it). A missing, malformed or wrong signature answers 401 with an
empty body, nothing is stored, and the security event `security.webhook_signature_invalid` is logged with the
provider, the source address and the reason only: never the body, the header value or a secret. That one
event name is fixed by LLD 11.1; `reason` tells a configuration gap (`provider_not_configured`: no secret, or
only empty ones, which anyone could use as a key) from a forged or broken delivery (`missing_signature`,
`malformed_signature`, `signature_mismatch`). Every configured secret is compared, in constant time, so the
current and the previous secret both verify during a rotation.

The source address is the client address uvicorn reports: the TCP peer, or, when the peer is one of the
proxies in FORWARDED_ALLOW_IPS (`ProcessSettings.forwarded_allow_ips`, passed to uvicorn explicitly), the
rightmost `X-Forwarded-For` entry that is not itself trusted. It is only as trustworthy as that list: a
client cannot choose it unless the list trusts an address the client controls (`*` is refused outside
development). It is logged only when it parses as an IP address, otherwise as `invalid`.

Telegram signs nothing: it repeats the secret we registered with setWebhook in
`X-Telegram-Bot-Api-Secret-Token` (core.telegram.org/bots/api, fetched 12 Dec 2026). Each bot's secret is
derived, HMAC-SHA256 of the bot id under a platform key (`derived_secret`), so the gateway checks it in
constant time without reading the database. A missing or wrong one answers 403, stores nothing and logs
`security.webhook_secret_invalid` (E03-S08-AC2). Meta's one-off check of the webhook address
(`hub.verify_token`) is refused the same way.

Other providers (ABDM, LiveKit, HIS, SMS) add their schemes with their stories; their signing details are
Not verified in the backlog.
"""

from __future__ import annotations

import hashlib
import hmac
import ipaddress
import re
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from enum import StrEnum
from types import MappingProxyType

import structlog
from pydantic import SecretStr
from starlette.requests import Request
from starlette.responses import Response

log = structlog.get_logger(__name__)

SECURITY_EVENT = "security.webhook_signature_invalid"
SENDER_CHECK_EVENT = "security.webhook_secret_invalid"
_LOWER_HEX_SHA256 = re.compile(r"[0-9a-f]{64}")


def _usable(secrets: Sequence[SecretStr]) -> list[SecretStr]:
    """The configured secrets that can key an HMAC: an empty value is no secret, since anyone can use it."""
    return [secret for secret in secrets if secret.get_secret_value()]


class Rejection(StrEnum):
    MISSING_SIGNATURE = "missing_signature"
    MALFORMED_SIGNATURE = "malformed_signature"
    SIGNATURE_MISMATCH = "signature_mismatch"
    PROVIDER_NOT_CONFIGURED = "provider_not_configured"


@dataclass(frozen=True, slots=True)
class SignatureScheme:
    """One provider's header: an optional prefix, then the lowercase hex HMAC-SHA256 of the raw body."""

    provider: str
    header: str
    prefix: str = ""

    def received_signature(self, header_values: Sequence[str]) -> str | Rejection:
        """The hex digest the provider sent, or why the header cannot carry one (a repeat is refused)."""
        if not header_values:
            return Rejection.MISSING_SIGNATURE
        if len(header_values) != 1 or not header_values[0].startswith(self.prefix):
            return Rejection.MALFORMED_SIGNATURE
        received = header_values[0].removeprefix(self.prefix)
        if not _LOWER_HEX_SHA256.fullmatch(received):
            return Rejection.MALFORMED_SIGNATURE
        return received

    def check(
        self, body: bytes, header_values: Sequence[str], secrets: Sequence[SecretStr]
    ) -> Rejection | None:
        """None when one of `secrets` signed `body` as the header says; otherwise the reason it did not."""
        secrets = _usable(secrets)
        if not secrets:
            return Rejection.PROVIDER_NOT_CONFIGURED
        received = self.received_signature(header_values)
        if isinstance(received, Rejection):
            return received
        expected = [
            hmac.new(secret.get_secret_value().encode(), body, hashlib.sha256).hexdigest().encode("ascii")
            for secret in secrets
        ]
        # Every secret is compared, so the time taken does not tell which one matched.
        matches = [hmac.compare_digest(digest, received.encode("ascii")) for digest in expected]
        return None if any(matches) else Rejection.SIGNATURE_MISMATCH


PROVIDERS: Mapping[str, SignatureScheme] = MappingProxyType(
    {
        "meta": SignatureScheme("meta", "X-Hub-Signature-256", "sha256="),
        "razorpay": SignatureScheme("razorpay", "X-Razorpay-Signature"),
    }
)


class WebhookRejectedError(Exception):
    """A webhook refused before storage; answered with its status code and an empty body (LLD 7.6)."""

    def __init__(self, provider: str, status_code: int) -> None:
        super().__init__(f"{provider} webhook rejected with {status_code}")
        self.provider = provider
        self.status_code = status_code

    @staticmethod
    async def handler(_: Request, exc: Exception) -> Response:
        """Starlette exception handler: plain status codes, since providers only read the status."""
        if not isinstance(exc, WebhookRejectedError):
            raise exc
        return Response(status_code=exc.status_code)


class _BodyTooLargeError(Exception):
    pass


async def _read_capped(request: Request, max_bytes: int) -> bytes:
    declared = request.headers.get("content-length", "")
    # isdigit() alone accepts digits such as "\u00b2" that int() refuses; the stream count is the real cap.
    if declared.isascii() and declared.isdigit() and int(declared) > max_bytes:
        raise _BodyTooLargeError
    chunks: list[bytes] = []
    size = 0
    async for chunk in request.stream():
        size += len(chunk)
        if size > max_bytes:
            raise _BodyTooLargeError
        chunks.append(chunk)
    return b"".join(chunks)


def derived_secret(key: SecretStr, scope: str) -> str:
    """The webhook secret of one account (`scope`, such as `telegram|<bot id>`): 64 lowercase hex characters,
    which Telegram's 1-256 characters of A-Z, a-z, 0-9, _ and - allow."""
    message = f"slotsense:webhook-secret:v1|{scope}".encode()
    return hmac.new(key.get_secret_value().encode(), message, hashlib.sha256).hexdigest()


def secret_matches(sent: str, expected: Sequence[str]) -> bool:
    """Whether `sent` is one of `expected`, comparing every one in constant time."""
    matches = [hmac.compare_digest(sent.encode(), each.encode()) for each in expected if each]
    return any(matches)


@dataclass(frozen=True, slots=True)
class WebhookVerifier:
    """Secrets per provider (current first, previous during rotation) and the raw-body cap."""

    secrets: Mapping[str, Sequence[SecretStr]]
    max_body_bytes: int

    async def verified_body(self, request: Request, provider: str) -> bytes:
        """The raw body once its signature verifies; raises WebhookRejectedError (401 or 413) otherwise.

        Read the body only through this call: it consumes the request stream.
        """
        scheme = PROVIDERS[provider]
        secrets = _usable(self.secrets.get(provider, ()))
        header_values = request.headers.getlist(scheme.header)
        # Refuse an unusable header before reading a body that could never verify.
        early = Rejection.PROVIDER_NOT_CONFIGURED if not secrets else scheme.received_signature(header_values)
        if isinstance(early, Rejection):
            raise self._signature_invalid(request, provider, early)
        body = await self.capped_body(request, provider)
        reason = scheme.check(body, header_values, secrets)
        if reason is not None:
            raise self._signature_invalid(request, provider, reason)
        return body

    async def body_to_verify(self, request: Request, provider: str) -> bytes:
        """The raw body, for a provider whose secret belongs to the account the path names: the signature
        header's shape is checked first (401), then the body is read (413). Nothing may act on the body
        before `require_signature` passes."""
        early = PROVIDERS[provider].received_signature(request.headers.getlist(PROVIDERS[provider].header))
        if isinstance(early, Rejection):
            raise self._signature_invalid(request, provider, early)
        return await self.capped_body(request, provider)

    def require_signature(
        self, request: Request, provider: str, body: bytes, secrets: Sequence[SecretStr]
    ) -> None:
        """Raises WebhookRejectedError (401) unless one of the account's `secrets` signed `body`."""
        scheme = PROVIDERS[provider]
        reason = scheme.check(body, request.headers.getlist(scheme.header), secrets)
        if reason is not None:
            raise self._signature_invalid(request, provider, reason)

    async def body_with_secret(
        self, request: Request, provider: str, header: str, expected: Sequence[str]
    ) -> bytes:
        """The raw body once `header` holds one of the `expected` secrets; raises WebhookRejectedError, 403
        before the body is read, or 413."""
        values = request.headers.getlist(header)
        if not any(expected):
            reason = "provider_not_configured"
        elif not values:
            reason = "missing_secret"
        elif len(values) != 1 or not secret_matches(values[0], expected):
            reason = "secret_mismatch"
        else:
            return await self.capped_body(request, provider)
        log.warning(SENDER_CHECK_EVENT, provider=provider, source_ip=_source_ip(request), reason=reason)
        raise WebhookRejectedError(provider, 403)

    def refuse_secret(self, request: Request, provider: str, reason: str) -> WebhookRejectedError:
        """403 for a check that is not a header, such as Meta's verify token, logged as a wrong secret."""
        log.warning(SENDER_CHECK_EVENT, provider=provider, source_ip=_source_ip(request), reason=reason)
        return WebhookRejectedError(provider, 403)

    async def capped_body(self, request: Request, provider: str) -> bytes:
        try:
            return await _read_capped(request, self.max_body_bytes)
        except _BodyTooLargeError:
            log.warning(
                "webhook_body_too_large",
                provider=provider,
                source_ip=_source_ip(request),
                max_bytes=self.max_body_bytes,
            )
            raise WebhookRejectedError(provider, 413) from None

    @staticmethod
    def _signature_invalid(request: Request, provider: str, reason: Rejection) -> WebhookRejectedError:
        log.warning(SECURITY_EVENT, provider=provider, source_ip=_source_ip(request), reason=reason.value)
        return WebhookRejectedError(provider, 401)


def _source_ip(request: Request) -> str | None:
    """The client address as uvicorn resolved it, if it is an IP address; `invalid` otherwise."""
    if request.client is None:
        return None
    try:
        return str(ipaddress.ip_address(request.client.host))
    except ValueError:
        return "invalid"
