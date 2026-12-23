"""What the payment webhook does before its signature verifies (security reviews of 23 Dec 2026): an unrouted
account answers the same 401 as a bad signature, only a verified delivery is recorded as unrouted, the
channels' route cache is never used, an unsigned flood cannot crowd out a signed delivery, and one source (an
IPv6 /64) is limited. Routed deliveries, which need the database, are in
tests/integration/payments/test_payment_webhook.py. Every id and secret here is made up."""

import hashlib
import hmac
import json
import uuid
from collections.abc import AsyncIterator, Callable
from typing import Any

import httpx
import pytest
from fastapi import FastAPI
from pydantic import SecretStr
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker
from starlette.requests import Request

from clinic.channels.api.hooks import GatewayHooks
from clinic.channels.app.routing import (
    MAX_UNKNOWN_IDENTITIES,
    ChannelKind,
    ChannelRoute,
    ChannelRoutes,
    InboundChannels,
    UnroutedWebhooks,
)
from clinic.entrypoints.gateway import create_gateway_app
from clinic.payments.api.webhooks import MAX_MISSES_PER_SOURCE_PER_MINUTE, PaymentHooks
from clinic.shared.webhooks.limits import SourceLimiter, source_of
from clinic.shared.webhooks.verify import WebhookVerifier

from ..test_crypto import FakeKeyStore, crypto

PLATFORM_SECRET = "made-up-razorpay-app-secret-0123456789abcd"
ACCOUNT = uuid.UUID("01940000-0000-7000-8000-00000000a001")


class Store:
    """A route store where nothing is routed; it keeps what it was asked."""

    def __init__(self) -> None:
        self.lookups: list[tuple[str, str]] = []
        self.unrouted: list[tuple[str, str | None, str | None]] = []

    async def find_route(self, kind: ChannelKind, external_key: str) -> ChannelRoute | None:
        self.lookups.append((kind, external_key))
        return None

    async def add_unrouted(self, kind: ChannelKind, external_key: str | None, event_type: str | None) -> None:
        self.unrouted.append((kind, external_key, event_type))


class Clock:
    def __init__(self) -> None:
        self.now = 1_000.0

    def __call__(self) -> float:
        return self.now


async def _ready() -> bool:
    return True


@pytest.fixture
def stores() -> tuple[Store, Store]:
    return Store(), Store()  # the channels', the payment route's


@pytest.fixture
def clock() -> Clock:
    return Clock()


def gateway(stores: tuple[Store, Store], clock: Clock, *, per_minute: int) -> FastAPI:
    channels, payments = stores
    unrouted = UnroutedWebhooks(payments)
    hooks = GatewayHooks(
        verifier=WebhookVerifier({"razorpay": (SecretStr(PLATFORM_SECRET),)}, max_body_bytes=4096),
        # Bound to no database: opening a tenant session here fails the test.
        channels=InboundChannels(ChannelRoutes(channels), unrouted, async_sessionmaker[AsyncSession]()),
        crypto=crypto(FakeKeyStore()),
        meta_verify_tokens=(),
        telegram_keys=(),
    )
    limiter = SourceLimiter(per_minute, clock=clock)
    routes, signed = ChannelRoutes(payments), ChannelRoutes(payments)
    return create_gateway_app(
        readiness=_ready, payments=PaymentHooks(hooks, routes, signed, unrouted, limiter)
    )


@pytest.fixture
def app(stores: tuple[Store, Store], clock: Clock) -> FastAPI:
    return gateway(stores, clock, per_minute=3)


def client(app: FastAPI, source: str = "203.0.113.7") -> httpx.AsyncClient:
    transport = httpx.ASGITransport(app=app, client=(source, 40_000))
    return httpx.AsyncClient(transport=transport, base_url="https://hooks.test")


@pytest.fixture
async def call(app: FastAPI) -> AsyncIterator[Callable[..., Any]]:
    async with client(app) as each:
        yield each.post


def delivery(event_id: str, secret: str = PLATFORM_SECRET) -> dict[str, Any]:
    body = json.dumps({"entity": "event", "account_id": "acc_test", "event": "payment_link.paid"}).encode()
    signature = hmac.new(secret.encode(), body, hashlib.sha256).hexdigest()
    return {"content": body, "headers": {"X-Razorpay-Signature": signature, "x-razorpay-event-id": event_id}}


async def test_an_unrouted_account_answers_401_and_only_a_verified_delivery_is_recorded(
    call: Callable[..., Any], stores: tuple[Store, Store]
) -> None:
    channels, payments = stores
    path = f"/v1/payments/razorpay/{ACCOUNT}"

    forged = await call(path, **delivery("evt_1", secret="made-up-wrong-secret-0123456789abcdef"))
    assert (forged.status_code, forged.content) == (401, b"")
    assert payments.unrouted == []

    signed = await call(path, **delivery("evt_2"))
    assert (signed.status_code, signed.content) == (401, b"")  # the same answer: no route is no oracle
    assert payments.unrouted == [("razorpay", str(ACCOUNT), "payment_link.paid")]
    # The route's own caches, one for unsigned and one for signed deliveries; never the channels' one.
    assert payments.lookups == [("razorpay", str(ACCOUNT))] * 2
    assert channels.lookups == []


async def test_a_source_over_its_limit_is_refused_before_any_lookup(
    app: FastAPI, stores: tuple[Store, Store], clock: Clock
) -> None:
    _, payments = stores
    paths = [f"/v1/payments/razorpay/{uuid.uuid7()}" for _ in range(5)]

    async with client(app) as one, client(app, "198.51.100.9") as other:
        answers = [(await one.post(path, **delivery("evt_1"))).status_code for path in paths[:4]]
        assert answers == [401, 401, 401, 429]
        assert len(payments.lookups) == 3
        assert (await other.post(paths[4], **delivery("evt_1"))).status_code == 401  # another address

        clock.now += 60
        assert (await one.post(paths[3], **delivery("evt_1"))).status_code == 401  # a new minute


async def test_an_unsigned_flood_of_random_accounts_does_not_block_a_signed_delivery(
    stores: tuple[Store, Store], clock: Clock
) -> None:
    _, payments = stores
    app = gateway(stores, clock, per_minute=600)
    flood = MAX_UNKNOWN_IDENTITIES + 50  # more than a route cache's budget for unknown identities
    forged = delivery("evt_f", secret="made-up-wrong-secret-0123456789abcdef")

    async with client(app) as attacker, client(app, "198.51.100.9") as razorpay:
        answers = {(await attacker.post(f"/v1/payments/razorpay/{uuid.uuid7()}", **forged)).status_code}
        for _ in range(flood - 1):
            await attacker.post(f"/v1/payments/razorpay/{uuid.uuid7()}", **forged)
        assert answers == {401}
        assert len(payments.lookups) == MAX_MISSES_PER_SOURCE_PER_MINUTE  # the rest were refused unlooked

        for source in (razorpay, attacker):  # signed: looked up, so never refused for the flood
            account = uuid.uuid7()
            answer = await source.post(f"/v1/payments/razorpay/{account}", **delivery("evt_s"))
            assert answer.status_code == 401  # this store routes nothing
            assert payments.lookups[-1] == ("razorpay", str(account))
    assert len(payments.unrouted) == 2


def test_an_ipv6_sender_is_one_source_per_64_and_a_mapped_ipv4_its_address() -> None:
    def request(host: str) -> Request:
        return Request({"type": "http", "client": (host, 40_000), "headers": []})

    assert source_of(request("2001:db8:1:2::5")) == source_of(request("2001:db8:1:2:ffff::1"))
    assert source_of(request("2001:db8:1:2::5")) == "2001:db8:1:2::/64"
    assert source_of(request("2001:db8:1:3::5")) != source_of(request("2001:db8:1:2::5"))
    assert source_of(request("::ffff:203.0.113.7")) == "203.0.113.7"


def test_the_limiter_remembers_a_bounded_number_of_addresses() -> None:
    clock = Clock()
    limiter = SourceLimiter(1, max_sources=2, clock=clock)

    def request(host: str) -> Request:
        return Request({"type": "http", "client": (host, 40_000), "headers": []})

    assert limiter.admit(request("a"), "razorpay")
    assert not limiter.admit(request("a"), "razorpay")
    assert limiter.admit(request("b"), "razorpay")
    assert limiter.admit(request("c"), "razorpay")  # "a" is forgotten, the least recent
    assert limiter.admit(request("a"), "razorpay")
