"""POST /v1/payments/razorpay/{gateway_account_id} on the hooks host (E19-S03-AC1 to AC3; security review of
23 Dec 2026): the tenant from the account's route only, the signature checked over the raw body with the
partner app's secret or the account's own, the signed body bound to that account, each event stored once, an
old revocation dropped, a disconnected account's events still taken. Every name, key and number is made up."""

import hashlib
import hmac
import json
import uuid
from datetime import UTC, datetime, timedelta

import pytest
from fastapi import FastAPI
from pydantic import SecretStr
from sqlalchemy import update
from sqlalchemy.ext.asyncio import AsyncConnection, AsyncEngine

from clinic.channels.api.hooks import GatewayHooks
from clinic.channels.app.routing import ChannelRoutes, InboundChannels, UnroutedWebhooks
from clinic.channels.infra.routing import SqlChannelRouteStore
from clinic.config import Settings
from clinic.entrypoints.gateway import create_gateway_app
from clinic.payments.api.webhooks import PaymentHooks
from clinic.payments.app.common import ACCESS_TOKEN, REFRESH_TOKEN, WEBHOOK_SECRET
from clinic.payments.infra.models import PaymentGatewayAccount
from clinic.shared.crypto import Crypto
from clinic.shared.db import DbRouter
from clinic.shared.db.unit_of_work import UnitOfWork
from clinic.shared.webhooks.verify import WebhookVerifier

from ..test_channel_routing import add_route
from ..test_gateway_hooks import allow_for_the_distance, crypto, ctx, owner, post, ready, rows
from ..test_platform_schema import add_cluster, add_tenant

PLATFORM_SECRET = "made-up-razorpay-app-secret-0123456789abcd"
SECRETS = {"a": "made-up-account-a-secret-0123456789abcdef", "b": "made-up-account-b-secret-0123456789abcdef"}
MERCHANTS = {"a": "acc_sunrise_test", "b": "acc_dawn_test"}
__all__ = ["allow_for_the_distance", "crypto", "owner"]  # fixtures used by name


@pytest.fixture
async def tenants(owner: AsyncConnection, test_engine: AsyncEngine, crypto: Crypto) -> dict[str, uuid.UUID]:
    cluster = await add_cluster(owner)
    found = {
        "a": await add_tenant(owner, cluster, "sunrise-hospitals", status="active"),
        "b": await add_tenant(owner, cluster, "dawn-clinic", status="active"),
    }
    for name in ("a", "b"):
        account = uuid.uuid7()
        found[f"account_{name}"] = account
        await add_route(owner, found[name], str(account), channel="razorpay")
        keys = await crypto.keys(ctx(found[name]))
        access = keys.seal(ACCESS_TOKEN, account, "local-access")
        async with UnitOfWork(DbRouter(test_engine), ctx(found[name])) as uow:
            uow.session.add(
                PaymentGatewayAccount(
                    id=account,
                    tenant_id=found[name],
                    provider="razorpay",
                    merchant_account_id=MERCHANTS[name],
                    access_token_ct=access.ciphertext,
                    refresh_token_ct=keys.seal(REFRESH_TOKEN, account, "local-refresh").ciphertext,
                    webhook_secret_ct=keys.seal(WEBHOOK_SECRET, account, SECRETS[name]).ciphertext,
                    enc_key_version=access.key_version,
                    status="active",
                    connected_at=datetime.now(UTC) - timedelta(days=1),
                )
            )
    return found


@pytest.fixture
def gateway(settings: Settings, test_engine: AsyncEngine, clean_db: None, crypto: Crypto) -> FastAPI:
    store = SqlChannelRouteStore(test_engine, settings.db_test_platform_schema)
    unrouted = UnroutedWebhooks(store)
    hooks = GatewayHooks(
        verifier=WebhookVerifier({"razorpay": (SecretStr(PLATFORM_SECRET),)}, max_body_bytes=100_000),
        channels=InboundChannels(ChannelRoutes(store), unrouted, DbRouter(test_engine)),
        crypto=crypto,
        meta_verify_tokens=(),
        telegram_keys=(),
    )
    return create_gateway_app(
        readiness=ready, payments=PaymentHooks(hooks, ChannelRoutes(store), ChannelRoutes(store), unrouted)
    )


def delivery(
    event_id: str, *, secret: str, account: str, event: str = "payment_link.paid", created_at: int = 1
) -> tuple[bytes, dict[str, str]]:
    body = json.dumps(
        {"entity": "event", "account_id": account, "event": event, "created_at": created_at, "payload": {}}
    ).encode()
    signature = hmac.new(secret.encode(), body, hashlib.sha256).hexdigest()
    return body, {"X-Razorpay-Signature": signature, "x-razorpay-event-id": event_id}


@pytest.mark.parametrize("secret", [PLATFORM_SECRET, SECRETS["a"]], ids=["partner_app", "account"])
async def test_an_event_signed_for_the_routed_account_is_stored_once_for_its_tenant(
    gateway: FastAPI, tenants: dict[str, uuid.UUID], test_engine: AsyncEngine, secret: str
) -> None:
    path = f"/v1/payments/razorpay/{tenants['account_a']}"
    body, headers = delivery("evt_1", secret=secret, account=MERCHANTS["a"])

    assert await post(gateway, path, body, headers) == 200
    assert await post(gateway, path, body, headers) == 200  # Razorpay delivers at least once

    stored = await rows(test_engine, tenants["a"])
    assert [(row.provider, row.provider_event_id, row.event_type) for row in stored] == [
        ("razorpay", "evt_1", "payment_link.paid")
    ]
    assert await rows(test_engine, tenants["b"]) == []


async def test_a_disconnected_account_still_takes_its_events(
    gateway: FastAPI, tenants: dict[str, uuid.UUID], test_engine: AsyncEngine
) -> None:
    """A patient may pay a link sent before the disconnect, and a refund may settle after it."""
    async with UnitOfWork(DbRouter(test_engine), ctx(tenants["a"])) as uow:
        await uow.session.execute(
            update(PaymentGatewayAccount)
            .where(PaymentGatewayAccount.id == tenants["account_a"])
            .values(status="revoked", access_token_ct=None, refresh_token_ct=None)
        )
    path = f"/v1/payments/razorpay/{tenants['account_a']}"
    body, headers = delivery("evt_late", secret=SECRETS["a"], account=MERCHANTS["a"])

    assert await post(gateway, path, body, headers) == 200
    assert [row.provider_event_id for row in await rows(test_engine, tenants["a"])] == ["evt_late"]


@pytest.mark.parametrize(
    ("secret", "account"),
    [
        (PLATFORM_SECRET, MERCHANTS["b"]),  # the partner app's secret over another hospital's account
        (SECRETS["b"], MERCHANTS["b"]),  # another hospital's account, sent to this path
        (SECRETS["a"], MERCHANTS["b"]),  # this account's secret over a body naming another account
        (SECRETS["a"], None),  # a body that names no account
    ],
)
async def test_a_body_not_signed_for_the_routed_account_is_refused_and_stores_nothing(
    gateway: FastAPI,
    tenants: dict[str, uuid.UUID],
    test_engine: AsyncEngine,
    secret: str,
    account: str | None,
) -> None:
    path = f"/v1/payments/razorpay/{tenants['account_a']}"
    body, headers = delivery("evt_2", secret=secret, account=account or "")
    if account is None:
        body = body.replace(b'"account_id": "", ', b"")
        headers["X-Razorpay-Signature"] = hmac.new(secret.encode(), body, hashlib.sha256).hexdigest()

    assert await post(gateway, path, body, headers) == 401
    assert await post(gateway, path, body, {"x-razorpay-event-id": "evt_3"}) == 401  # unsigned
    assert await rows(test_engine, tenants["a"]) == []


async def test_a_revocation_from_before_the_latest_connection_is_dropped(
    gateway: FastAPI, tenants: dict[str, uuid.UUID], test_engine: AsyncEngine
) -> None:
    path = f"/v1/payments/razorpay/{tenants['account_a']}"
    revoked = "account.app.authorization_revoked"
    old = int((datetime.now(UTC) - timedelta(days=2)).timestamp())
    body, headers = delivery(
        "evt_old", secret=SECRETS["a"], account=MERCHANTS["a"], event=revoked, created_at=old
    )

    assert await post(gateway, path, body, headers) == 200
    assert await rows(test_engine, tenants["a"]) == []


async def test_a_bad_path_or_event_id_is_refused_and_stores_nothing(
    gateway: FastAPI, tenants: dict[str, uuid.UUID], test_engine: AsyncEngine
) -> None:
    """An account without a route is recorded as unrouted by the gateway role (channel routing tests);
    this engine runs as clinic_app, which may not write that table."""
    body, headers = delivery("evt_9", secret=SECRETS["a"], account=MERCHANTS["a"])

    assert await post(gateway, "/v1/payments/razorpay/not-an-id", body, headers) == 404
    no_id = {"X-Razorpay-Signature": headers["X-Razorpay-Signature"]}
    assert await post(gateway, f"/v1/payments/razorpay/{tenants['account_a']}", body, no_id) == 400

    assert await rows(test_engine, tenants["a"]) == []
