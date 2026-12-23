"""POST /v1/payments/razorpay/{gateway_account_id} on the hooks host (E19-S03-AC1 to AC3): the signature over
the raw body first, the tenant from the account's route only, each event id stored once. Every name, key and
number is made up."""

import hashlib
import hmac
import json
import uuid

import pytest
from fastapi import FastAPI
from pydantic import SecretStr
from sqlalchemy.ext.asyncio import AsyncConnection, AsyncEngine

from clinic.channels.api.hooks import GatewayHooks
from clinic.channels.app.routing import ChannelRoutes, InboundChannels, UnroutedWebhooks
from clinic.channels.infra.routing import SqlChannelRouteStore
from clinic.config import Settings
from clinic.entrypoints.gateway import create_gateway_app
from clinic.shared.crypto import Crypto
from clinic.shared.db import DbRouter
from clinic.shared.webhooks.verify import WebhookVerifier

from ..test_channel_routing import add_route
from ..test_gateway_hooks import allow_for_the_distance, crypto, owner, post, ready, rows
from ..test_platform_schema import add_cluster, add_tenant

SECRET = "made-up-razorpay-webhook-secret-0123456789"
__all__ = ["allow_for_the_distance", "crypto", "owner"]  # fixtures used by name


@pytest.fixture
async def tenants(owner: AsyncConnection) -> dict[str, uuid.UUID]:
    cluster = await add_cluster(owner)
    found = {
        "a": await add_tenant(owner, cluster, "sunrise-hospitals", status="active"),
        "b": await add_tenant(owner, cluster, "dawn-clinic", status="active"),
        "account_a": uuid.uuid4(),
        "account_b": uuid.uuid4(),
    }
    await add_route(owner, found["a"], str(found["account_a"]), channel="razorpay")
    await add_route(owner, found["b"], str(found["account_b"]), channel="razorpay")
    return found


@pytest.fixture
def gateway(settings: Settings, test_engine: AsyncEngine, clean_db: None, crypto: Crypto) -> FastAPI:
    store = SqlChannelRouteStore(test_engine, settings.db_test_platform_schema)
    hooks = GatewayHooks(
        verifier=WebhookVerifier({"razorpay": (SecretStr(SECRET),)}, max_body_bytes=100_000),
        channels=InboundChannels(ChannelRoutes(store), UnroutedWebhooks(store), DbRouter(test_engine)),
        crypto=crypto,
        meta_verify_tokens=(),
        telegram_keys=(),
    )
    return create_gateway_app(readiness=ready, hooks=hooks)


def delivery(event_id: str, *, secret: str = SECRET) -> tuple[bytes, dict[str, str]]:
    body = json.dumps(
        {
            "event": "payment_link.paid",
            "created_at": 1,
            "payload": {"payment": {"entity": {"notes": {"t": "b"}}}},
        }
    ).encode()
    signature = hmac.new(secret.encode(), body, hashlib.sha256).hexdigest()
    return body, {"X-Razorpay-Signature": signature, "x-razorpay-event-id": event_id}


async def test_a_signed_event_is_stored_once_for_the_account_s_tenant_and_a_forged_one_never(
    gateway: FastAPI, tenants: dict[str, uuid.UUID], test_engine: AsyncEngine
) -> None:
    path = f"/v1/payments/razorpay/{tenants['account_a']}"
    body, headers = delivery("evt_1")

    assert await post(gateway, path, body, headers) == 200
    assert await post(gateway, path, body, headers) == 200  # Razorpay delivers at least once
    forged_body, forged = delivery("evt_2", secret="not-the-secret-000000000000000000")
    assert await post(gateway, path, forged_body, forged) == 401
    assert await post(gateway, path, body, {"x-razorpay-event-id": "evt_3"}) == 401  # no signature

    stored_a = await rows(test_engine, tenants["a"])
    assert [(row.provider, row.provider_event_id, row.event_type) for row in stored_a] == [
        ("razorpay", "evt_1", "payment_link.paid")
    ]
    assert await rows(test_engine, tenants["b"]) == []  # notes naming another tenant change nothing


async def test_a_bad_path_or_event_id_is_refused_and_stores_nothing(
    gateway: FastAPI, tenants: dict[str, uuid.UUID], test_engine: AsyncEngine
) -> None:
    """An account without a route is recorded as unrouted by the gateway role (channel routing tests);
    this engine runs as clinic_app, which may not write that table."""
    body, headers = delivery("evt_9")

    assert await post(gateway, "/v1/payments/razorpay/not-an-id", body, headers) == 404
    no_id = {"X-Razorpay-Signature": headers["X-Razorpay-Signature"]}
    assert await post(gateway, f"/v1/payments/razorpay/{tenants['account_a']}", body, no_id) == 400

    assert await rows(test_engine, tenants["a"]) == []
