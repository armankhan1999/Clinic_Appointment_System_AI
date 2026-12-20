"""The gateway's channel webhooks without a database (P4-S04-T02: P4-S04-AC1, AC4; E03-S08-AC2, AC3).

What is stored per event, the Telegram secret and Meta's address check. Storage per tenant is in
tests/integration/test_gateway_hooks.py. Every number, id and secret here is made up.
"""

import hashlib
import hmac
import json
from collections.abc import AsyncIterator, Callable
from typing import Any

import httpx
import pytest
import structlog
from fastapi import FastAPI
from pydantic import SecretStr
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from clinic.channels.api.hooks import TELEGRAM_HEADER, GatewayHooks, telegram_secrets
from clinic.channels.app.routing import (
    ChannelKind,
    ChannelRoute,
    ChannelRoutes,
    InboundChannels,
    UnroutedWebhooks,
)
from clinic.channels.infra.webhooks import split_whatsapp, telegram_event
from clinic.entrypoints.gateway import create_gateway_app
from clinic.shared.webhooks.verify import WebhookVerifier, derived_secret, secret_matches

from .test_crypto import FakeKeyStore, crypto

APP_SECRET = "made-up-meta-app-secret-0123456789abcdef"
VERIFY_TOKEN = "made-up-verify-token-0123456789abcdef01"
KEY, OLD_KEY = (
    SecretStr("made-up-telegram-key-0123456789abcdef"),
    SecretStr("old-telegram-key-0123456789abcdef0"),
)
BOT = "7000000001"


def delivery(*changes: dict[str, Any]) -> bytes:
    return json.dumps(
        {"object": "whatsapp_business_account", "entry": [{"id": "1", "changes": list(changes)}]}
    ).encode()


def messages_change(number: str, **value: Any) -> dict[str, Any]:
    metadata = {"display_phone_number": "15550001111", "phone_number_id": number}
    return {"field": "messages", "value": {"messaging_product": "whatsapp", "metadata": metadata} | value}


# --- what is stored ---


def test_ac1_a_delivery_is_split_into_one_event_per_message_and_status_for_each_number() -> None:
    contacts = [{"wa_id": "919800000001", "profile": {"name": "A"}}, {"wa_id": "919800000002"}]
    body = delivery(
        messages_change(
            "111",
            contacts=contacts,
            messages=[{"id": "wamid.M1", "from": "919800000001", "type": "text", "text": {"body": "hi"}}],
            statuses=[{"id": "wamid.S1", "status": "delivered"}, {"id": "wamid.S1", "status": "read"}],
        ),
        messages_change("222", messages=[{"id": "wamid.M2", "from": "919800000003"}]),
    )

    events = split_whatsapp(body).events

    keys = [(each.external_key, each.event.provider_event_id, each.event.event_type) for each in events]
    assert keys == [
        ("111", "wamid.M1", "message"),
        ("111", "wamid.S1:delivered", "status"),
        ("111", "wamid.S1:read", "status"),
        ("222", "wamid.M2", "message"),
    ]
    first = json.loads(events[0].event.body)
    assert first["contacts"] == [contacts[0]]  # only the sender's entry
    assert first["message"]["text"]["body"] == "hi"
    assert first["metadata"]["phone_number_id"] == "111"


@pytest.mark.parametrize(
    "body",
    [
        b"not json",
        b"[]",
        json.dumps({"object": "page", "entry": []}).encode(),
        delivery({"field": "message_template_status_update", "value": {"event": "APPROVED"}}),
        delivery(messages_change("not-a-number", messages=[{"id": "wamid.X"}])),
        delivery(messages_change("111", messages=[{"id": "has space"}, {"from": "no id"}])),
        delivery(messages_change("111", statuses=[{"id": "wamid.S", "status": "Weird Status"}])),
    ],
    ids=[
        "not-json",
        "not-an-object",
        "other-object",
        "other-field",
        "bad-number-id",
        "bad-wamid",
        "bad-status",
    ],
)
def test_what_cannot_be_read_or_routed_is_not_stored(body: bytes) -> None:
    assert split_whatsapp(body).events == ()


def test_e03_s08_ac3_a_telegram_update_is_keyed_by_bot_and_update_id() -> None:
    event = telegram_event(BOT, json.dumps({"update_id": 42, "message": {"text": "hi"}}).encode())

    assert event is not None
    assert (event.provider, event.provider_event_id, event.event_type) == ("telegram", f"{BOT}:42", "message")


@pytest.mark.parametrize(
    "update", [b"{", b"[]", b'{"update_id": true}', b'{"update_id": -1}', b'{"message": {}}']
)
def test_a_telegram_update_without_a_usable_id_is_not_stored(update: bytes) -> None:
    assert telegram_event(BOT, update) is None


# --- secrets ---


def test_each_bot_has_its_own_64_character_secret_under_each_key() -> None:
    secret = derived_secret(KEY, f"telegram|{BOT}")

    assert len(secret) == 64
    assert set(secret) <= set("0123456789abcdef")
    assert secret != derived_secret(KEY, "telegram|7000000002")
    assert secret != derived_secret(OLD_KEY, f"telegram|{BOT}")
    assert telegram_secrets([KEY, OLD_KEY], BOT) == [secret, derived_secret(OLD_KEY, f"telegram|{BOT}")]
    assert telegram_secrets([SecretStr("")], BOT) == []


def test_secret_matches_any_configured_value_and_never_an_empty_one() -> None:
    assert secret_matches("b", ["a", "b"])
    assert not secret_matches("", [""])
    assert not secret_matches("c", ["a", "b"])


# --- the gateway's answers ---


class NoRoutes:
    """A route store where nothing is routed, so nothing reaches a tenant table."""

    def __init__(self) -> None:
        self.unrouted: list[tuple[str, str | None, str | None]] = []

    async def find_route(self, kind: ChannelKind, external_key: str) -> ChannelRoute | None:
        return None

    async def add_unrouted(self, kind: ChannelKind, external_key: str | None, event_type: str | None) -> None:
        self.unrouted.append((kind, external_key, event_type))


# Bound to no database: opening a tenant session here fails the test.
unused_sessions: async_sessionmaker[AsyncSession] = async_sessionmaker()


@pytest.fixture
def routes() -> NoRoutes:
    return NoRoutes()


@pytest.fixture
def app(routes: NoRoutes) -> FastAPI:
    async def ready() -> bool:
        return True

    hooks = GatewayHooks(
        verifier=WebhookVerifier({"meta": (SecretStr(APP_SECRET),)}, max_body_bytes=4096),
        channels=InboundChannels(ChannelRoutes(routes), UnroutedWebhooks(routes), unused_sessions),
        crypto=crypto(FakeKeyStore()),
        meta_verify_tokens=(SecretStr(VERIFY_TOKEN),),
        telegram_keys=(KEY, OLD_KEY),
    )
    return create_gateway_app(readiness=ready, hooks=hooks)


@pytest.fixture
async def call(app: FastAPI) -> AsyncIterator[Callable[..., Any]]:
    async with httpx.AsyncClient(
        transport=httpx.ASGITransport(app=app), base_url="https://hooks.test"
    ) as client:
        yield client.request


def signed(body: bytes, secret: str = APP_SECRET) -> dict[str, str]:
    return {"X-Hub-Signature-256": "sha256=" + hmac.new(secret.encode(), body, hashlib.sha256).hexdigest()}


async def test_meta_address_check_echoes_the_challenge_for_the_right_token(call: Callable[..., Any]) -> None:
    params = {"hub.mode": "subscribe", "hub.verify_token": VERIFY_TOKEN, "hub.challenge": "1158201444"}

    answer = await call("GET", "/v1/whatsapp", params=params)

    assert (answer.status_code, answer.text) == (200, "1158201444")
    assert answer.headers["content-type"].startswith("text/plain")


@pytest.mark.parametrize(
    ("params", "reason"),
    [
        ({"hub.mode": "subscribe", "hub.verify_token": "wrong", "hub.challenge": "1"}, "secret_mismatch"),
        ({"hub.mode": "subscribe", "hub.challenge": "1"}, "secret_mismatch"),
        (
            {"hub.mode": "unsubscribe", "hub.verify_token": VERIFY_TOKEN, "hub.challenge": "1"},
            "malformed_check",
        ),
        (
            {"hub.mode": "subscribe", "hub.verify_token": VERIFY_TOKEN, "hub.challenge": "<b>x</b>"},
            "malformed_check",
        ),
    ],
    ids=["wrong-token", "no-token", "wrong-mode", "challenge-not-a-number"],
)
async def test_meta_address_check_is_refused_and_logged_without_the_token(
    params: dict[str, str], reason: str, call: Callable[..., Any]
) -> None:
    with structlog.testing.capture_logs() as logs:
        answer = await call("GET", "/v1/whatsapp", params=params)

    assert (answer.status_code, answer.text) == (403, "")
    event = next(each for each in logs if each["event"] == "security.webhook_secret_invalid")
    assert (event["provider"], event["reason"]) == ("meta", reason)
    assert VERIFY_TOKEN not in repr(logs)


async def test_ac4_an_unsigned_whatsapp_delivery_is_refused(
    call: Callable[..., Any], routes: NoRoutes
) -> None:
    body = delivery(messages_change("111", messages=[{"id": "wamid.M1"}]))

    answer = await call("POST", "/v1/whatsapp", content=body, headers=signed(body, "another-secret"))

    assert answer.status_code == 401
    assert routes.unrouted == []


async def test_a_signed_delivery_for_a_number_without_a_route_is_recorded_and_acknowledged(
    call: Callable[..., Any], routes: NoRoutes
) -> None:
    body = delivery(messages_change("111", messages=[{"id": "wamid.M1"}]))

    answer = await call("POST", "/v1/whatsapp", content=body, headers=signed(body))

    assert answer.status_code == 200
    assert routes.unrouted == [("whatsapp", "111", "message")]


@pytest.mark.parametrize(
    "headers",
    [{}, {TELEGRAM_HEADER: "wrong"}, {TELEGRAM_HEADER: derived_secret(KEY, "telegram|7000000002")}],
    ids=["missing", "wrong", "another-bots"],
)
async def test_e03_s08_ac2_a_telegram_update_without_its_bots_secret_is_refused_and_logged(
    headers: dict[str, str], call: Callable[..., Any], routes: NoRoutes
) -> None:
    with structlog.testing.capture_logs() as logs:
        answer = await call("POST", f"/v1/telegram/{BOT}", json={"update_id": 1}, headers=headers)

    assert answer.status_code == 403
    assert routes.unrouted == []
    assert [each["provider"] for each in logs if each["event"] == "security.webhook_secret_invalid"] == [
        "telegram"
    ]


async def test_a_telegram_path_that_is_not_a_bot_id_is_refused(call: Callable[..., Any]) -> None:
    answer = await call("POST", "/v1/telegram/../admin", json={"update_id": 1})
    assert answer.status_code in (403, 404)
    answer = await call("POST", "/v1/telegram/abc", json={"update_id": 1})
    assert answer.status_code == 403


@pytest.mark.parametrize("key", [KEY, OLD_KEY], ids=["current-key", "previous-key"])
async def test_a_telegram_update_with_its_secret_under_either_key_is_accepted(
    key: SecretStr, call: Callable[..., Any], routes: NoRoutes
) -> None:
    headers = {TELEGRAM_HEADER: derived_secret(key, f"telegram|{BOT}")}

    answer = await call("POST", f"/v1/telegram/{BOT}", json={"update_id": 7, "message": {}}, headers=headers)

    assert answer.status_code == 200
    assert routes.unrouted == [("telegram", BOT, "message")]


async def test_a_telegram_update_is_refused_when_no_key_is_configured(routes: NoRoutes) -> None:
    async def ready() -> bool:
        return True

    hooks = GatewayHooks(
        verifier=WebhookVerifier({}, max_body_bytes=4096),
        channels=InboundChannels(ChannelRoutes(routes), UnroutedWebhooks(routes), unused_sessions),
        crypto=crypto(FakeKeyStore()),
        meta_verify_tokens=(),
        telegram_keys=(),
    )
    app = create_gateway_app(readiness=ready, hooks=hooks)
    async with httpx.AsyncClient(
        transport=httpx.ASGITransport(app=app), base_url="https://hooks.test"
    ) as client:
        answer = await client.post(
            f"/v1/telegram/{BOT}", json={"update_id": 1}, headers={TELEGRAM_HEADER: ""}
        )
        check = await client.get("/v1/whatsapp", params={"hub.mode": "subscribe", "hub.challenge": "1"})

    assert (answer.status_code, check.status_code) == (403, 403)
