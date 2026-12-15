"""P4-S04-T01 (P4-S04-AC4): webhook signatures are verified on the raw body before anything is stored.

Provider facts (fetched 15 Dec 2026):
- Meta: `X-Hub-Signature-256`, "preceded with sha256=", a SHA256 signature of the payload with the App
  Secret (developers.facebook.com/docs/graph-api/webhooks/getting-started); lowercase hex, as the sample
  code's `.digest("hex")` on the Messenger webhooks page shows
  (developers.facebook.com/docs/messenger-platform/webhooks).
- Razorpay: `X-Razorpay-Signature`, "HMAC with SHA256 algorithm; with your webhook secret set as the key" over
  the raw body (razorpay.com/docs/webhooks/validate-test/); hex, as razorpay-python's
  `utility.verify_signature` computes `hexdigest()` and compares it with `hmac.compare_digest`.
The known vector is RFC 4231 test case 2 (section 4.3), so the tests do not trust our own HMAC code.
"""

import hashlib
import hmac
import json
from collections.abc import AsyncIterator, Sequence

import httpx
import pytest
import uvicorn
from fastapi import FastAPI, Request, Response
from pydantic import SecretStr

from clinic.config import GatewaySettings, ProcessSettings
from clinic.entrypoints.startup import proxy_options
from clinic.observability import configure_logging
from clinic.shared.webhooks.verify import (
    PROVIDERS,
    SECURITY_EVENT,
    Rejection,
    WebhookRejectedError,
    WebhookVerifier,
)

RFC4231_KEY = "Jefe"
RFC4231_DATA = b"what do ya want for nothing?"
RFC4231_HMAC_SHA256 = "5bdcc146bf60754e6a042426089575c75a003f089d2739839dec58b964ec3843"
SOURCE_IP = "203.0.113.7"  # TEST-NET-3, RFC 5737
BODY = b'{"object":"whatsapp_business_account","entry":[{"id":"0","changes":[]}]}'


def secrets(*values: str) -> tuple[SecretStr, ...]:
    return tuple(SecretStr(value) for value in values)


def sign(secret: str, body: bytes) -> str:
    return hmac.new(secret.encode(), body, hashlib.sha256).hexdigest()


META = PROVIDERS["meta"]
RAZORPAY = PROVIDERS["razorpay"]


def test_the_registry_holds_the_documented_headers() -> None:
    assert (META.header, META.prefix) == ("X-Hub-Signature-256", "sha256=")
    assert (RAZORPAY.header, RAZORPAY.prefix) == ("X-Razorpay-Signature", "")


def test_rfc_4231_vector_verifies_for_both_providers() -> None:
    key = secrets(RFC4231_KEY)
    assert RAZORPAY.check(RFC4231_DATA, [RFC4231_HMAC_SHA256], key) is None
    assert META.check(RFC4231_DATA, [f"sha256={RFC4231_HMAC_SHA256}"], key) is None


K, D, H = RFC4231_KEY, RFC4231_DATA, RFC4231_HMAC_SHA256
FAILURES = {
    "one-byte-changed": ("razorpay", D[:-1] + b"!", [H], [K], Rejection.SIGNATURE_MISMATCH),
    "wrong-secret": ("razorpay", D, [H], ["Jeff"], Rejection.SIGNATURE_MISMATCH),
    "missing-header": ("razorpay", D, [], [K], Rejection.MISSING_SIGNATURE),
    "empty-header": ("razorpay", D, [""], [K], Rejection.MALFORMED_SIGNATURE),
    "razorpay-with-prefix": ("razorpay", D, [f"sha256={H}"], [K], Rejection.MALFORMED_SIGNATURE),
    "uppercase-hex": ("razorpay", D, [H.upper()], [K], Rejection.MALFORMED_SIGNATURE),
    "truncated": ("razorpay", D, [H[:-2]], [K], Rejection.MALFORMED_SIGNATURE),
    "non-ascii": ("razorpay", D, [H[:-1] + "\u00e9"], [K], Rejection.MALFORMED_SIGNATURE),
    "header-twice": ("razorpay", D, [H, H], [K], Rejection.MALFORMED_SIGNATURE),
    "no-secret-configured": ("razorpay", D, [H], [], Rejection.PROVIDER_NOT_CONFIGURED),
    "meta-without-prefix": ("meta", D, [H], [K], Rejection.MALFORMED_SIGNATURE),
    "meta-wrong-algorithm": ("meta", D, [f"sha1={H}"], [K], Rejection.MALFORMED_SIGNATURE),
    "meta-prefix-case": ("meta", D, [f"SHA256={H}"], [K], Rejection.MALFORMED_SIGNATURE),
    "meta-trailing-byte": ("meta", D + b" ", [f"sha256={H}"], [K], Rejection.SIGNATURE_MISMATCH),
}


@pytest.mark.parametrize(
    ("scheme_name", "body", "headers", "configured", "reason"), FAILURES.values(), ids=FAILURES.keys()
)
def test_signature_failures_are_rejected_with_a_reason(
    scheme_name: str, body: bytes, headers: list[str], configured: list[str], reason: Rejection
) -> None:
    assert PROVIDERS[scheme_name].check(body, headers, secrets(*configured)) is reason


def test_an_empty_secret_is_never_used_as_a_key() -> None:
    """HMAC with an empty key is computable by anyone, so an empty value counts as no secret (review L3)."""
    assert RAZORPAY.check(BODY, [sign("", BODY)], secrets("")) is Rejection.PROVIDER_NOT_CONFIGURED
    assert RAZORPAY.check(BODY, [sign("", BODY)], secrets("", "")) is Rejection.PROVIDER_NOT_CONFIGURED
    assert RAZORPAY.check(BODY, [sign("", BODY)], secrets("", K)) is Rejection.SIGNATURE_MISMATCH
    assert RAZORPAY.check(BODY, [sign(K, BODY)], secrets("", K)) is None


def test_the_current_and_the_previous_secret_both_verify_during_rotation() -> None:
    rotating = secrets("new-secret", "old-secret")
    assert RAZORPAY.check(BODY, [sign("old-secret", BODY)], rotating) is None
    assert RAZORPAY.check(BODY, [sign("new-secret", BODY)], rotating) is None
    assert RAZORPAY.check(BODY, [sign("retired-secret", BODY)], rotating) is Rejection.SIGNATURE_MISMATCH


def gateway_like_app(verifier: WebhookVerifier, stored: list[tuple[str, bytes]]) -> FastAPI:
    """Composes the verifier as the gateway does (LLD 7.6): verify first, store only what verified."""
    app = FastAPI(openapi_url=None, docs_url=None, redoc_url=None)
    app.add_exception_handler(WebhookRejectedError, WebhookRejectedError.handler)

    @app.post("/v1/whatsapp")
    async def whatsapp(request: Request) -> Response:
        stored.append(("meta", await verifier.verified_body(request, "meta")))
        return Response(status_code=200)

    @app.post("/v1/payments/razorpay/{gateway_account_id}")
    async def razorpay(request: Request) -> Response:
        stored.append(("razorpay", await verifier.verified_body(request, "razorpay")))
        return Response(status_code=200)

    return app


def client(app: FastAPI) -> httpx.AsyncClient:
    transport = httpx.ASGITransport(app=app, client=(SOURCE_IP, 50000))
    return httpx.AsyncClient(transport=transport, base_url="http://hooks.test")


def log_events(output: str) -> list[dict[str, object]]:
    return [json.loads(line) for line in output.splitlines() if line.startswith("{")]


def verifier(max_body_bytes: int = 1024, *, meta: Sequence[str] = ("meta-secret",)) -> WebhookVerifier:
    return WebhookVerifier(
        secrets={"meta": secrets(*meta), "razorpay": secrets("rzp-secret")}, max_body_bytes=max_body_bytes
    )


async def test_a_valid_signature_hands_the_exact_raw_bytes_on() -> None:
    stored: list[tuple[str, bytes]] = []
    headers = {
        "X-Hub-Signature-256": f"sha256={sign('meta-secret', BODY)}",
        "Content-Type": "application/json",
    }
    async with client(gateway_like_app(verifier(), stored)) as c:
        response = await c.post("/v1/whatsapp", content=BODY, headers=headers)
    assert response.status_code == 200
    assert stored == [("meta", BODY)]


@pytest.mark.parametrize(
    ("headers", "reason"),
    [
        ({"X-Hub-Signature-256": f"sha256={sign('attacker-secret', BODY)}"}, "signature_mismatch"),
        ({}, "missing_signature"),
        ({"X-Hub-Signature-256": "sha256=not-hex"}, "malformed_signature"),
    ],
    ids=["wrong-signature", "missing-signature", "malformed-signature"],
)
async def test_an_invalid_or_missing_signature_answers_401_stores_nothing_and_logs_a_security_event(
    headers: dict[str, str], reason: str, capsys: pytest.CaptureFixture[str]
) -> None:
    configure_logging("INFO")
    stored: list[tuple[str, bytes]] = []
    async with client(gateway_like_app(verifier(), stored)) as c:
        response = await c.post("/v1/whatsapp", content=BODY, headers=headers)
    assert response.status_code == 401
    assert response.content == b""
    assert stored == []
    output = capsys.readouterr().out
    events = [event for event in log_events(output) if event["event"] == SECURITY_EVENT]
    assert events == [
        events[0] | {"event": SECURITY_EVENT, "provider": "meta", "source_ip": SOURCE_IP, "reason": reason}
    ]
    assert set(events[0]) <= {"event", "provider", "source_ip", "reason", "level", "timestamp", "request_id"}
    for secret_or_payload in ("meta-secret", "whatsapp_business_account", sign("attacker-secret", BODY)):
        assert secret_or_payload not in output


async def test_razorpay_accepts_the_previous_secret_from_configuration_during_rotation() -> None:
    rzp_new, rzp_old = "razorpay-webhook-secret-new-0123456789", "razorpay-webhook-secret-old-0123456789"
    settings = GatewaySettings(
        _env_file=None,
        meta_app_secrets="meta-app-secret-made-up-0123456789",
        razorpay_webhook_secrets=f"{rzp_new},{rzp_old}",
        db_host="db.example.test",
        db_gateway_password="made-up-gateway-password",
    )
    configured = WebhookVerifier(
        secrets={"meta": settings.meta_app_secrets, "razorpay": settings.razorpay_webhook_secrets},
        max_body_bytes=settings.webhook_max_body_bytes,
    )
    body = b'{"event":"payment.captured"}'
    stored: list[tuple[str, bytes]] = []
    async with client(gateway_like_app(configured, stored)) as c:
        old = await c.post(
            "/v1/payments/razorpay/acc-1",
            content=body,
            headers={"X-Razorpay-Signature": sign(rzp_old, body)},
        )
        retired = await c.post(
            "/v1/payments/razorpay/acc-1",
            content=body,
            headers={"X-Razorpay-Signature": sign("rzp-gone", body)},
        )
    assert (old.status_code, retired.status_code) == (200, 401)
    assert stored == [("razorpay", body)]


async def test_a_provider_without_a_configured_secret_is_refused(capsys: pytest.CaptureFixture[str]) -> None:
    configure_logging("INFO")
    stored: list[tuple[str, bytes]] = []
    unconfigured = WebhookVerifier(secrets={"meta": secrets("meta-secret")}, max_body_bytes=1024)
    body = b"{}"
    async with client(gateway_like_app(unconfigured, stored)) as c:
        response = await c.post(
            "/v1/payments/razorpay/acc-1", content=body, headers={"X-Razorpay-Signature": sign("", body)}
        )
    assert (response.status_code, stored) == (401, [])
    [event] = [e for e in log_events(capsys.readouterr().out) if e["event"] == SECURITY_EVENT]
    assert (event["provider"], event["reason"]) == ("razorpay", "provider_not_configured")


async def test_a_provider_configured_with_only_an_empty_secret_is_refused_as_not_configured(
    capsys: pytest.CaptureFixture[str],
) -> None:
    configure_logging("INFO")
    stored: list[tuple[str, bytes]] = []
    empty = WebhookVerifier(
        secrets={"meta": secrets("meta-secret"), "razorpay": secrets("")}, max_body_bytes=1024
    )
    body = b"{}"
    async with client(gateway_like_app(empty, stored)) as c:
        response = await c.post(
            "/v1/payments/razorpay/acc-1", content=body, headers={"X-Razorpay-Signature": sign("", body)}
        )
    assert (response.status_code, stored) == (401, [])
    [event] = [e for e in log_events(capsys.readouterr().out) if e["event"] == SECURITY_EVENT]
    # One event name (LLD 11.1); the reason tells a configuration gap from a forged or broken signature.
    assert (event["provider"], event["reason"]) == ("razorpay", "provider_not_configured")


async def test_a_non_ascii_digit_content_length_is_ignored_and_the_body_still_capped() -> None:
    """str.isdigit() accepts "\u00b2", which int() refuses; the declared length is only a hint (review I2)."""
    body = b'{"object":"x"}'
    received = [{"type": "http.request", "body": body, "more_body": False}]

    async def receive() -> dict[str, object]:
        return received.pop(0)

    scope = {
        "type": "http",
        "method": "POST",
        "path": "/v1/whatsapp",
        "headers": [
            (b"content-length", "\u00b2".encode("latin-1")),
            (b"x-hub-signature-256", f"sha256={sign('meta-secret', body)}".encode("ascii")),
        ],
    }
    assert await verifier().verified_body(Request(scope, receive), "meta") == body


async def test_a_body_over_the_cap_answers_413_and_is_never_verified_or_stored() -> None:
    stored: list[tuple[str, bytes]] = []
    body = b"x" * 1025
    headers = {"X-Hub-Signature-256": f"sha256={sign('meta-secret', body)}"}
    async with client(gateway_like_app(verifier(max_body_bytes=1024), stored)) as c:
        response = await c.post("/v1/whatsapp", content=body, headers=headers)
    assert (response.status_code, response.content, stored) == (413, b"", [])


async def test_a_streamed_body_without_content_length_is_capped_while_it_is_read() -> None:
    stored: list[tuple[str, bytes]] = []
    chunks = [b"x" * 600, b"x" * 600]

    async def stream() -> AsyncIterator[bytes]:
        for chunk in chunks:
            yield chunk

    headers = {"X-Hub-Signature-256": f"sha256={sign('meta-secret', b''.join(chunks))}"}
    async with client(gateway_like_app(verifier(max_body_bytes=1024), stored)) as c:
        response = await c.post("/v1/whatsapp", content=stream(), headers=headers)
    assert "content-length" not in {name.lower() for name in response.request.headers}
    assert (response.status_code, stored) == (413, [])


async def test_a_body_exactly_at_the_cap_is_accepted() -> None:
    stored: list[tuple[str, bytes]] = []
    body = b"x" * 1024
    headers = {"X-Hub-Signature-256": f"sha256={sign('meta-secret', body)}"}
    async with client(gateway_like_app(verifier(max_body_bytes=1024), stored)) as c:
        response = await c.post("/v1/whatsapp", content=body, headers=headers)
    assert (response.status_code, stored) == (200, [("meta", body)])


def served_by_uvicorn(app: FastAPI, settings: ProcessSettings, peer: str) -> httpx.ASGITransport:
    """The app wrapped as uvicorn.run wraps it with the process's proxy options (uvicorn.Config.load), called
    from the TCP peer `peer`."""
    config = uvicorn.Config(app, log_config=None, **proxy_options(settings))
    config.load()
    return httpx.ASGITransport(app=config.loaded_app, client=(peer, 50000))


@pytest.mark.parametrize(
    ("peer", "forwarded_for", "logged"),
    [
        ("203.0.113.7", "198.51.100.9", "203.0.113.7"),
        ("10.0.3.4", "198.51.100.9, 192.0.2.44", "192.0.2.44"),
        ("10.0.3.4", "not-an-address", "invalid"),
    ],
    ids=["untrusted-peer-sends-the-header", "client-prepends-to-the-proxy-chain", "not-an-ip-address"],
)
async def test_a_client_cannot_choose_the_logged_source_address_with_x_forwarded_for(
    peer: str,
    forwarded_for: str,
    logged: str,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    """Only the trusted load-balancer subnet (10.0.0.0/16 here) may name the client: uvicorn takes the
    rightmost X-Forwarded-For entry it does not trust, and the verifier logs it only if it is an address."""
    monkeypatch.setenv("FORWARDED_ALLOW_IPS", "10.0.0.0/16")
    settings = ProcessSettings(_env_file=None, env="production")
    configure_logging("INFO")
    transport = served_by_uvicorn(gateway_like_app(verifier(), []), settings, peer)
    headers = {"X-Forwarded-For": forwarded_for, "X-Hub-Signature-256": f"sha256={sign('attacker', BODY)}"}
    async with httpx.AsyncClient(transport=transport, base_url="http://hooks.test") as c:
        response = await c.post("/v1/whatsapp", content=BODY, headers=headers)
    assert response.status_code == 401
    [event] = [e for e in log_events(capsys.readouterr().out) if e["event"] == SECURITY_EVENT]
    assert event["source_ip"] == logged


async def test_trusting_every_address_would_let_the_client_choose_it(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    """Why ProcessSettings refuses FORWARDED_ALLOW_IPS=* outside development: uvicorn then logs the leftmost
    X-Forwarded-For entry, which the client wrote."""
    monkeypatch.setenv("FORWARDED_ALLOW_IPS", "*")
    settings = ProcessSettings(_env_file=None, env="development")
    configure_logging("INFO")
    transport = served_by_uvicorn(gateway_like_app(verifier(), []), settings, "203.0.113.7")
    headers = {"X-Forwarded-For": "198.51.100.9", "X-Hub-Signature-256": f"sha256={sign('attacker', BODY)}"}
    async with httpx.AsyncClient(transport=transport, base_url="http://hooks.test") as c:
        await c.post("/v1/whatsapp", content=BODY, headers=headers)
    [event] = [e for e in log_events(capsys.readouterr().out) if e["event"] == SECURITY_EVENT]
    assert event["source_ip"] == "198.51.100.9"
