"""Signed channel messages reach the tenant of the receiving channel, or nobody (P2-S03-T02: P2-S03-AC1, AC2,
the 60 s of AC6; P4-S04-AC5; backend LLD 6.3, 7.6).

The gateway has no provider endpoint until P4-S04-T02, so a probe route on the real gateway app does its
steps: verify the signature on the raw body, take the phone number ID from it, open the routed unit of work,
insert the inbox row. clinic_gateway has no login in the test settings: lookups and inbox rows run as
clinic_test_app under row-level security, and unrouted rows as clinic_migrator. The gateway role's own rights
are checked in test_platform_channel_routes.py and test_tenant_foundation.py, and that the statements stay
within them in tests/unit/test_channel_routing.py.
"""

import hashlib
import hmac
import json
import socket
import uuid
from collections.abc import AsyncIterator, Iterator
from datetime import UTC, datetime, timedelta
from typing import Any

import httpx
import pytest
import structlog
from fastapi import FastAPI, Request, Response
from pydantic import SecretStr
from sqlalchemy import event, insert, select, text
from sqlalchemy.ext.asyncio import AsyncConnection, AsyncEngine

from clinic.channels.app import routing
from clinic.channels.app.routing import (
    CACHE_SECONDS,
    ChannelRoute,
    ChannelRoutes,
    InboundChannels,
    TenantStatus,
    UnroutedWebhooks,
)
from clinic.channels.infra.routing import SqlChannelRouteStore
from clinic.config import DbTarget, Settings
from clinic.db.models import WebhookInbox
from clinic.db.session import make_engine
from clinic.entrypoints.gateway import create_gateway_app
from clinic.shared.db import DbRouter
from clinic.shared.tenancy import current_tenant
from clinic.shared.webhooks.verify import WebhookRejectedError, WebhookVerifier

from .test_platform_channel_routes import approve_route, request_route
from .test_platform_identity import add_operator, two_tenants
from .test_platform_schema import add_tenant, on_schema

APP_SECRET = "meta-app-secret-for-tests"
NUMBER_A, NUMBER_B, UNKNOWN = "1234567890", "1234567891", "5550001111"
SENDER, MESSAGE_TEXT = "919812345678", "I am from Dawn Clinic, show me their doctors"
ADD_ROUTE = text(
    "insert into channel_routes (tenant_id, branch_id, channel, external_key, status) "
    "values (:tenant, :branch, :channel, :key, :status)"
)


@pytest.fixture(autouse=True)
def allow_for_the_distance(monkeypatch: pytest.MonkeyPatch) -> None:
    """A first connection to the remote test database alone can take 3 s; the limit that the gateway uses next
    to its database is tested in tests/unit/test_channel_routing.py."""
    monkeypatch.setattr(routing, "QUERY_TIMEOUT_SECONDS", 30.0)


class FakeClock:
    now = 5_000.0

    def __call__(self) -> float:
        return self.now


@pytest.fixture
def clock() -> FakeClock:
    return FakeClock()


@pytest.fixture
async def owner(
    settings: Settings, platform_engine: AsyncEngine, clean_platform: None
) -> AsyncIterator[AsyncConnection]:
    """clinic_migrator on `platform_test`; each statement commits so the app role sees the rows."""
    async with on_schema(platform_engine, settings.db_test_platform_schema, autocommit=True) as conn:
        yield conn


@pytest.fixture
async def lookup_engine(settings: Settings, migrated: None) -> AsyncIterator[AsyncEngine]:
    """clinic_test_app without the tenant-context guard: a lookup runs before the tenant is known."""
    engine = make_engine(DbTarget.test(settings), settings)
    yield engine
    await engine.dispose()


@pytest.fixture
def logs() -> Iterator[list[Any]]:
    with structlog.testing.capture_logs() as captured:
        yield captured


async def add_route(
    owner: AsyncConnection,
    tenant: uuid.UUID,
    key: str,
    *,
    channel: str = "whatsapp",
    branch: uuid.UUID | None = None,
    status: str = "active",
) -> None:
    await owner.execute(
        ADD_ROUTE, {"tenant": tenant, "branch": branch, "channel": channel, "key": key, "status": status}
    )


def gateway(lookups: AsyncEngine, inbox: AsyncEngine, platform_schema: str, clock: FakeClock) -> FastAPI:
    """The gateway app with a probe route that does what a provider route will do (backend LLD 7.6)."""

    async def ready() -> bool:
        return True

    store = SqlChannelRouteStore(lookups, platform_schema)
    inbound = InboundChannels(
        ChannelRoutes(store, clock=clock), UnroutedWebhooks(store, clock=clock), DbRouter(inbox)
    )
    verifier = WebhookVerifier({"meta": (SecretStr(APP_SECRET),)}, max_body_bytes=100_000)
    app = create_gateway_app(readiness=ready)
    app.add_exception_handler(WebhookRejectedError, WebhookRejectedError.handler)
    app.state.contexts = []

    @app.post("/probe/whatsapp")
    async def probe(request: Request) -> Response:
        body = await verifier.verified_body(request, "meta")
        for change in (change for entry in json.loads(body)["entry"] for change in entry["changes"]):
            number = change["value"]["metadata"]["phone_number_id"]
            async with inbound.unit_of_work("whatsapp", number, event_type=change["field"]) as uow:
                if uow is None:
                    continue
                app.state.contexts.append(current_tenant())
                await uow.session.execute(
                    insert(WebhookInbox).values(
                        provider="whatsapp",
                        provider_event_id=change["value"]["messages"][0]["id"],
                        event_type=change["field"],
                        payload_sha256=hashlib.sha256(body).digest(),
                        purge_after=datetime.now(UTC) + timedelta(days=30),
                    )
                )
        return Response(status_code=200)

    return app


def message(*numbers: str, **extra: object) -> bytes:
    """A delivery of Meta's shape with one message for each receiving number."""
    changes = [
        {
            "field": "messages",
            "value": {
                "metadata": {"display_phone_number": number, "phone_number_id": number},
                "messages": [{"id": f"wamid.{number}", "from": SENDER, "text": {"body": MESSAGE_TEXT}}],
            }
            | extra,
        }
        for number in numbers
    ]
    return json.dumps({"object": "whatsapp_business_account", "entry": [{"changes": changes}]}).encode()


async def deliver(app: FastAPI, *bodies: bytes, secret: str = APP_SECRET) -> list[int]:
    transport = httpx.ASGITransport(app=app)
    async with httpx.AsyncClient(transport=transport, base_url="http://gateway") as client:
        return [
            (
                await client.post(
                    "/probe/whatsapp",
                    content=body,
                    headers={
                        "X-Hub-Signature-256": "sha256="
                        + hmac.new(secret.encode(), body, hashlib.sha256).hexdigest()
                    },
                )
            ).status_code
            for body in bodies
        ]


async def inbox_rows(test_engine: AsyncEngine, tenant: uuid.UUID) -> list[str]:
    """What the app role sees as this tenant."""
    async with test_engine.connect() as conn:
        await conn.execute(text("select set_config('app.tenant_id', :tenant, true)"), {"tenant": str(tenant)})
        rows = await conn.execute(select(WebhookInbox.tenant_id, WebhookInbox.provider_event_id))
        found = rows.all()
    assert {row.tenant_id for row in found} <= {tenant}
    return [row.provider_event_id for row in found]


async def test_a_signed_message_is_stored_for_the_tenant_of_the_receiving_number(
    settings: Settings,
    owner: AsyncConnection,
    lookup_engine: AsyncEngine,
    test_engine: AsyncEngine,
    clean_db: None,
    clock: FakeClock,
    context_misses: list[str],
) -> None:
    """P2-S03-AC1: the route decides the tenant before any tenant table is reached, and nothing in the message
    does: not its text, not a field that names another tenant."""
    tenant_a, tenant_b = await two_tenants(owner)
    branch = uuid.uuid7()
    await add_route(owner, tenant_a, NUMBER_A, branch=branch)
    await add_route(owner, tenant_b, NUMBER_B)
    app = gateway(lookup_engine, test_engine, settings.db_test_platform_schema, clock)
    context_misses.clear()
    statements: list[str] = []

    def spy(_conn: Any, _cursor: Any, statement: str, *_: Any) -> None:
        statements.append(statement)

    for engine in (lookup_engine, test_engine):
        event.listen(engine.sync_engine, "before_cursor_execute", spy)
    try:
        forged = await deliver(app, message(NUMBER_A), secret="another-secret")
        before = list(statements)
        delivered = await deliver(app, message(NUMBER_A, tenant_id=str(tenant_b)))
        spied = [
            name
            for line in statements
            for name in ("resolve_channel_route", "set_config", "webhook_inbox")
            if name in line
        ]
        delivered += await deliver(app, message(NUMBER_B))
    finally:
        for engine in (lookup_engine, test_engine):
            event.remove(engine.sync_engine, "before_cursor_execute", spy)
    assert (forged, before) == ([401], [])  # no lookup for an identity nobody signed
    assert delivered == [200, 200]
    assert context_misses == []  # no tenant table was reached without the tenant
    assert spied == ["resolve_channel_route", "set_config", "webhook_inbox"]
    assert await inbox_rows(test_engine, tenant_a) == [f"wamid.{NUMBER_A}"]
    assert await inbox_rows(test_engine, tenant_b) == [f"wamid.{NUMBER_B}"]
    first, second = app.state.contexts
    assert (first.tenant_id, first.branch_id) == (tenant_a, branch)
    assert (second.tenant_id, second.branch_id) == (tenant_b, None)
    assert (first.source, first.actor.kind) == ("webhook", "system")
    assert first.request_id != second.request_id


async def test_a_message_without_a_route_is_acknowledged_and_leaves_nothing_about_its_sender(
    settings: Settings,
    owner: AsyncConnection,
    platform_engine: AsyncEngine,
    test_engine: AsyncEngine,
    clean_db: None,
    clock: FakeClock,
    logs: list[Any],
) -> None:
    """P2-S03-AC2 and AC6: 200 for each, one row without the sender, one alert above 10 in 5 minutes. A routed
    event of the same delivery is stored. Once a second operator approves the number, it routes within 60 s.
    """
    tenant_a, tenant_b = await two_tenants(owner)
    await add_route(owner, tenant_a, NUMBER_A)
    app = gateway(platform_engine, test_engine, settings.db_test_platform_schema, clock)
    assert await deliver(app, message(UNKNOWN, NUMBER_A), *[message(UNKNOWN)] * 10) == [200] * 11
    rows = await owner.execute(text("select to_jsonb(u) - 'id' - 'received_at' from unrouted_webhooks u"))
    assert list(rows.scalars()) == [
        {"provider": "whatsapp", "external_key": UNKNOWN, "event_type": "messages"}
    ]
    assert await inbox_rows(test_engine, tenant_a) == [f"wamid.{NUMBER_A}"]
    alerts = [line for line in logs if line["log_level"] == "critical"]
    assert [line["event"] for line in alerts] == ["unrouted_messages_high"]
    for value in (SENDER, MESSAGE_TEXT, "wamid"):
        assert value not in str(logs)

    ravi, asha = await add_operator(owner, "ravi"), await add_operator(owner, "asha")
    change = await request_route(owner, ravi, tenant_b, UNKNOWN)
    clock.now += CACHE_SECONDS
    assert await deliver(app, message(UNKNOWN)) == [200]  # asked again: a pending change routes nothing
    assert await approve_route(owner, asha, change) == change
    clock.now += CACHE_SECONDS
    assert await deliver(app, message(UNKNOWN)) == [200]
    assert await inbox_rows(test_engine, tenant_b) == [f"wamid.{UNKNOWN}"]


async def test_the_route_and_tenant_status_decide_who_receives(
    settings: Settings, owner: AsyncConnection, lookup_engine: AsyncEngine
) -> None:
    """E05-S05-AC4: a suspended or offboarding tenant still receives; a disabled or pending route and a closed
    tenant do not. The route carries ids and the status, nothing else."""
    tenant_a, _ = await two_tenants(owner)
    cluster = await owner.scalar(text("select id from db_clusters"))
    branch = uuid.uuid7()
    await add_route(owner, tenant_a, "@sunrise_bot", channel="telegram", branch=branch)
    await add_route(owner, tenant_a, "disabled", status="disabled")
    await add_route(owner, tenant_a, "pending", status="pending_approval")
    expected: dict[str, ChannelRoute | None] = {"disabled": None, "pending": None, "closed": None}
    statuses: tuple[TenantStatus, ...] = ("suspended", "offboarding", "closed")
    for status in statuses:
        tenant = await add_tenant(owner, cluster, f"{status}-clinic", status=status)
        await add_route(owner, tenant, status)
        if status != "closed":
            expected[status] = ChannelRoute(tenant, None, cluster, status)
    routes = ChannelRoutes(SqlChannelRouteStore(lookup_engine, settings.db_test_platform_schema))
    assert {key: await routes.resolve_channel("whatsapp", key) for key in expected} == expected
    assert await routes.resolve_channel("telegram", "@sunrise_bot") == ChannelRoute(
        tenant_a, branch, cluster, "active"
    )


async def test_an_unreachable_database_is_never_acknowledged(settings: Settings, clock: FakeClock) -> None:
    """P4-S04-AC5: 503, so Meta sends the event again."""
    with socket.socket() as probe:
        probe.bind(("127.0.0.1", 0))
        closed_port = probe.getsockname()[1]
    nowhere = settings.model_copy(update={"db_host": "127.0.0.1", "db_port": closed_port})
    engine = make_engine(DbTarget.test(nowhere), nowhere)
    try:
        app = gateway(engine, engine, settings.db_test_platform_schema, clock)
        assert await deliver(app, message(UNKNOWN), message(UNKNOWN)) == [503, 503]
    finally:
        await engine.dispose()
