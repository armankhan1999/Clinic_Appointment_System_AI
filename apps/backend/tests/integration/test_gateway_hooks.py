"""The webhook inbox from the gateway's answer to the worker's processing (P4-S04-T02, T04, T05: P4-S04-AC1,
AC2, AC3, AC6; E03-S08-AC3; revision 0029), and on into conversations (E03-S02-T03: E03-S02-AC1, AC2,
AC5, AC6).

The gateway app is the real one with its real routes. As in test_channel_routing.py, clinic_gateway has no
login in the test settings, so lookups and inbox rows run as clinic_test_app under row-level security.
Tenant data keys come from a key store in memory until platform revision p008 lands (the double of
tests/unit/test_crypto.py).
Every number, id and message here is made up.
"""

import hashlib
import hmac
import json
import os
import uuid
from collections.abc import AsyncIterator
from datetime import UTC, datetime, timedelta
from typing import Any

import httpx
import pytest
import structlog
from fastapi import FastAPI
from pydantic import SecretStr
from sqlalchemy import Select, insert, select, update
from sqlalchemy.dialects.postgresql import insert as pg_insert
from sqlalchemy.exc import DBAPIError
from sqlalchemy.ext.asyncio import AsyncConnection, AsyncEngine

from clinic.channels.api.hooks import TELEGRAM_HEADER, GatewayHooks, telegram_secrets
from clinic.channels.app import routing
from clinic.channels.app.conversations import BODY
from clinic.channels.app.conversations import CONTACT as CONTACT_FIELD
from clinic.channels.app.inbound import InboundProcessor
from clinic.channels.app.routing import ChannelRoutes, InboundChannels, UnroutedWebhooks
from clinic.channels.infra.models import ChannelAccount, Conversation, Message
from clinic.channels.infra.routing import SqlChannelRouteStore
from clinic.config import Settings
from clinic.db.models import Organisation, OutboxEvent, WebhookInbox
from clinic.entrypoints.gateway import create_gateway_app
from clinic.shared.crypto import Crypto, LocalKeyWrapper
from clinic.shared.db import DbRouter
from clinic.shared.db.due_tenants import inbox_due_tenants, inbox_purge_tenants
from clinic.shared.db.unit_of_work import UnitOfWork
from clinic.shared.messaging.envelope import Envelope
from clinic.shared.tenancy import Actor, TenantContext, tenant_scope
from clinic.shared.webhooks.inbox import INBOX_PAYLOAD, InboxHandler, InboxItem, failure_counts
from clinic.shared.webhooks.pump import InboxPump
from clinic.shared.webhooks.verify import WebhookVerifier

from ..unit.test_crypto import FakeKeyStore
from .test_channel_routing import add_route
from .test_platform_schema import add_cluster, add_tenant, on_schema

APP_SECRET = "made-up-meta-app-secret-0123456789abcdef"
TELEGRAM_KEY = SecretStr("made-up-telegram-key-0123456789abcdef")
NUMBER_A, NUMBER_B, NUMBER_C = "1234567890", "1234567891", "1234567892"
BOT = "7000000001"


@pytest.fixture(autouse=True)
def allow_for_the_distance(monkeypatch: pytest.MonkeyPatch) -> None:
    """The test database is far away; the gateway's own limit is tested in unit/test_channel_routing.py."""
    monkeypatch.setattr(routing, "QUERY_TIMEOUT_SECONDS", 30.0)


@pytest.fixture
async def owner(
    settings: Settings, platform_engine: AsyncEngine, clean_platform: None
) -> AsyncIterator[AsyncConnection]:
    async with on_schema(platform_engine, settings.db_test_platform_schema, autocommit=True) as conn:
        yield conn


@pytest.fixture
def crypto() -> Crypto:
    return Crypto(FakeKeyStore(), LocalKeyWrapper(os.urandom(32)))


@pytest.fixture
async def tenants(owner: AsyncConnection) -> dict[str, uuid.UUID]:
    cluster = await add_cluster(owner)
    found = {
        "a": await add_tenant(owner, cluster, "sunrise-hospitals", status="active"),
        "b": await add_tenant(owner, cluster, "dawn-clinic", status="active"),
        "c": await add_tenant(owner, cluster, "dusk-clinic", status="suspended"),
    }
    await add_route(owner, found["a"], NUMBER_A)
    await add_route(owner, found["b"], NUMBER_B)
    await add_route(owner, found["c"], NUMBER_C)
    await add_route(owner, found["a"], BOT, channel="telegram")
    return found


@pytest.fixture
def gateway(settings: Settings, test_engine: AsyncEngine, clean_db: None, crypto: Crypto) -> FastAPI:
    store = SqlChannelRouteStore(test_engine, settings.db_test_platform_schema)
    hooks = GatewayHooks(
        verifier=WebhookVerifier({"meta": (SecretStr(APP_SECRET),)}, max_body_bytes=100_000),
        channels=InboundChannels(ChannelRoutes(store), UnroutedWebhooks(store), DbRouter(test_engine)),
        crypto=crypto,
        meta_verify_tokens=(),
        telegram_keys=(TELEGRAM_KEY,),
    )
    return create_gateway_app(readiness=ready, hooks=hooks)


def delivery(*numbers: str, status: bool = False) -> bytes:
    changes = []
    for number in numbers:
        value: dict[str, Any] = {
            "messaging_product": "whatsapp",
            "metadata": {"display_phone_number": "15550001111", "phone_number_id": number},
            "contacts": [{"wa_id": "919800000001", "profile": {"name": "Made Up"}}],
            "messages": [
                {"id": f"wamid.{number}", "from": "919800000001", "type": "text", "text": {"body": "hi"}}
            ],
        }
        if status:
            value["statuses"] = [
                {"id": f"wamid.out.{number}", "status": "delivered", "recipient_id": "919800000001"}
            ]
        changes.append({"field": "messages", "value": value})
    return json.dumps(
        {"object": "whatsapp_business_account", "entry": [{"id": "1", "changes": changes}]}
    ).encode()


async def post(app: FastAPI, path: str, body: bytes, headers: dict[str, str]) -> int:
    async with httpx.AsyncClient(
        transport=httpx.ASGITransport(app=app), base_url="https://hooks.test"
    ) as client:
        return (await client.post(path, content=body, headers=headers)).status_code


def signed(body: bytes) -> dict[str, str]:
    return {
        "X-Hub-Signature-256": "sha256=" + hmac.new(APP_SECRET.encode(), body, hashlib.sha256).hexdigest()
    }


def ctx(tenant: uuid.UUID) -> TenantContext:
    return TenantContext(
        tenant_id=tenant, actor=Actor("system", "inbox-test"), source="job", request_id="req-inbox"
    )


async def rows(engine: AsyncEngine, tenant: uuid.UUID) -> list[WebhookInbox]:
    async with UnitOfWork(DbRouter(engine), ctx(tenant)) as uow:
        found = await uow.session.scalars(select(WebhookInbox))
        return sorted(found, key=lambda row: row.provider_event_id)  # not by the database's collation


async def test_ac1_ac2_each_event_is_stored_once_for_its_own_tenant_and_encrypted_with_its_key(
    gateway: FastAPI, tenants: dict[str, uuid.UUID], test_engine: AsyncEngine, crypto: Crypto
) -> None:
    body = delivery(NUMBER_A, NUMBER_B, status=True)

    first = await post(gateway, "/v1/whatsapp", body, signed(body))
    again = await post(gateway, "/v1/whatsapp", body, signed(body))  # Meta's retry

    assert (first, again) == (200, 200)
    stored_a = await rows(test_engine, tenants["a"])
    stored_b = await rows(test_engine, tenants["b"])
    assert [row.provider_event_id for row in stored_a] == [
        f"wamid.{NUMBER_A}",
        f"wamid.out.{NUMBER_A}:delivered",
    ]
    assert [row.provider_event_id for row in stored_b] == [
        f"wamid.{NUMBER_B}",
        f"wamid.out.{NUMBER_B}:delivered",
    ]
    message = stored_a[0]
    assert message.status == "received"
    assert message.payload_ct is not None
    assert b"hi" not in message.payload_ct  # never stored in the clear
    keys_a = await crypto.keys(ctx(tenants["a"]))
    opened = json.loads(keys_a.open(INBOX_PAYLOAD, message.id, message.payload_ct))
    assert opened["message"]["text"]["body"] == "hi"
    assert (
        message.payload_sha256
        == hashlib.sha256(keys_a.open(INBOX_PAYLOAD, message.id, message.payload_ct)).digest()
    )


async def test_e03_s08_ac3_a_telegram_update_is_stored_once_by_bot_and_update_id(
    gateway: FastAPI, tenants: dict[str, uuid.UUID], test_engine: AsyncEngine
) -> None:
    body = json.dumps({"update_id": 42, "message": {"text": "hi"}}).encode()
    headers = {TELEGRAM_HEADER: telegram_secrets([TELEGRAM_KEY], BOT)[0], "Content-Type": "application/json"}

    answers = [await post(gateway, f"/v1/telegram/{BOT}", body, headers) for _ in range(2)]
    refused = await post(gateway, f"/v1/telegram/{BOT}", body, {TELEGRAM_HEADER: "wrong"})

    assert (answers, refused) == ([200, 200], 403)
    assert [(row.provider, row.provider_event_id) for row in await rows(test_engine, tenants["a"])] == [
        ("telegram", f"{BOT}:42")
    ]


async def test_0029_due_tenants_include_a_suspended_one_and_purge_tenants_need_ended_rows(
    gateway: FastAPI, tenants: dict[str, uuid.UUID], test_engine: AsyncEngine
) -> None:
    body = delivery(NUMBER_A, NUMBER_C)
    assert await post(gateway, "/v1/whatsapp", body, signed(body)) == 200

    due = await inbox_due_tenants(test_engine, behind=timedelta(0), limit=10)
    to_purge = await inbox_purge_tenants(
        test_engine, clear_after=timedelta(0), delete_after=timedelta(0), limit=10
    )

    assert set(due) == {tenants["a"], tenants["c"]}
    assert to_purge == []  # nothing has ended


async def test_0029_lookups_refuse_a_limit_outside_1_to_1000(
    test_engine: AsyncEngine, migrated: None
) -> None:
    with pytest.raises(DBAPIError, match="p_limit from 1 to 1000"):
        await inbox_due_tenants(test_engine, behind=timedelta(0), limit=1001)


async def test_ac6_the_pump_announces_once_and_the_handler_processes_retries_and_fails(
    gateway: FastAPI, tenants: dict[str, uuid.UUID], test_engine: AsyncEngine, crypto: Crypto
) -> None:
    body = delivery(NUMBER_A, NUMBER_B)
    assert await post(gateway, "/v1/whatsapp", body, signed(body)) == 200
    router = DbRouter(test_engine)
    pump = InboxPump(router)

    assert await pump.announce_due() == 2
    assert await pump.announce_due() == 0  # within the minute: not again
    async with UnitOfWork(router, ctx(tenants["a"])) as uow:
        events = list(
            await uow.session.scalars(select(OutboxEvent).where(OutboxEvent.event_type == "webhook.received"))
        )
    [announced] = events
    assert announced.payload["provider"] == "whatsapp"

    seen: list[InboxItem] = []

    async def works(_: UnitOfWork, item: InboxItem) -> Any:
        seen.append(item)
        return "processed"

    async def breaks(_: UnitOfWork, __: InboxItem) -> Any:
        raise RuntimeError("made-up processing failure")

    [row_a] = await rows(test_engine, tenants["a"])
    [row_b] = await rows(test_engine, tenants["b"])
    await handle(router, InboxHandler(crypto, {"whatsapp": works}), tenants["a"], row_a.id)
    await handle(router, InboxHandler(crypto, {"whatsapp": works}), tenants["a"], row_a.id)  # a repeat
    for _ in range(5):
        await handle(router, InboxHandler(crypto, {"whatsapp": breaks}), tenants["b"], row_b.id)

    assert len(seen) == 1
    assert json.loads(seen[0].body)["message"]["id"] == f"wamid.{NUMBER_A}"
    [done] = await rows(test_engine, tenants["a"])
    [failed] = await rows(test_engine, tenants["b"])
    assert (done.status, done.attempts) == ("processed", 0)
    assert (failed.status, failed.attempts, failed.last_error) == ("failed", 5, "RuntimeError")
    async with UnitOfWork(router, ctx(tenants["b"])) as uow:
        [counted] = await failure_counts(uow)
    assert (counted.provider, counted.failed) == ("whatsapp", 1)
    async with UnitOfWork(router, ctx(tenants["a"])) as uow:
        assert await failure_counts(uow) == []  # another tenant's failures are not counted here


async def test_rc_int_purge_clears_ended_payloads_and_keeps_rows_still_to_process(
    gateway: FastAPI, tenants: dict[str, uuid.UUID], test_engine: AsyncEngine
) -> None:
    body = delivery(NUMBER_A, NUMBER_B)
    assert await post(gateway, "/v1/whatsapp", body, signed(body)) == 200
    router = DbRouter(test_engine)
    past = datetime(2026, 1, 1, tzinfo=UTC)
    for tenant, status in ((tenants["a"], "processed"), (tenants["b"], "received")):
        async with UnitOfWork(router, ctx(tenant)) as uow:
            await uow.session.execute(update(WebhookInbox).values(status=status, purge_after=past))

    counts = await InboxPump(router).purge_due()

    assert counts.payloads_cleared == 1
    [cleared] = await rows(test_engine, tenants["a"])
    [kept] = await rows(test_engine, tenants["b"])
    assert (cleared.payload_ct, cleared.enc_key_version) == (None, None)
    assert kept.payload_ct is not None


async def handle(
    router: DbRouter,
    handler: InboxHandler,
    tenant: uuid.UUID,
    inbox_id: uuid.UUID,
    *,
    provider: str = "whatsapp",
) -> None:
    envelope = Envelope(
        event_id=uuid.uuid7(),
        type="webhook.received",
        version=1,
        tenant_id=tenant,
        occurred_at=datetime.now(UTC),
        aggregate_type="webhook_inbox",
        aggregate_id=inbox_id,
        traceparent=None,
        payload={"inbox_id": str(inbox_id), "provider": provider},
    )
    with tenant_scope(ctx(tenant)):
        async with UnitOfWork(router, ctx(tenant)) as uow:
            await handler(envelope, uow)


# --- E03-S02-T03 and E03-S08: from the inbox into conversations ---

CONTACT = "919800000042"
SENT = int(datetime(2026, 12, 20, 4, 30, tzinfo=UTC).timestamp())


def at(seconds_after: int) -> datetime:
    return datetime.fromtimestamp(SENT + seconds_after, UTC)


async def ready() -> bool:
    return True


class Counted:
    def __init__(self) -> None:
        self.adds: list[tuple[int, dict[str, str]]] = []

    def add(self, amount: int, attributes: dict[str, str]) -> None:
        self.adds.append((amount, attributes))


def whatsapp_text(number: str, wamid: str, text: str = "need a cardiology visit") -> bytes:
    message = {"from": CONTACT, "id": wamid, "timestamp": str(SENT), "type": "text", "text": {"body": text}}
    value = {
        "messaging_product": "whatsapp",
        "metadata": {"display_phone_number": "15550001111", "phone_number_id": number},
        "contacts": [{"wa_id": CONTACT, "profile": {"name": "Made Up"}}],
        "messages": [message],
    }
    return json.dumps(
        {
            "object": "whatsapp_business_account",
            "entry": [{"id": "1", "changes": [{"field": "messages", "value": value}]}],
        }
    ).encode()


def whatsapp_status(
    number: str, wamid: str, status: str, at: int, errors: list[dict[str, Any]] | None = None
) -> bytes:
    report: dict[str, Any] = {"id": wamid, "status": status, "timestamp": str(at), "recipient_id": CONTACT}
    if errors:
        report["errors"] = errors
    value = {"messaging_product": "whatsapp", "metadata": {"phone_number_id": number}, "statuses": [report]}
    return json.dumps(
        {
            "object": "whatsapp_business_account",
            "entry": [{"id": "1", "changes": [{"field": "messages", "value": value}]}],
        }
    ).encode()


async def add_account(engine: AsyncEngine, tenant: uuid.UUID, channel: str, external_id: str) -> uuid.UUID:
    account_id = uuid.uuid7()
    async with UnitOfWork(DbRouter(engine), ctx(tenant)) as uow:
        await uow.session.execute(
            pg_insert(Organisation)
            .values(
                tenant_id=tenant,
                legal_name="Made Up Hospital",
                display_name="Made Up Hospital",
                kind="hospital",
            )
            .on_conflict_do_nothing()
        )
        await uow.session.execute(
            insert(ChannelAccount).values(
                id=account_id, channel=channel, provider=f"made_up_{channel}", external_account_id=external_id
            )
        )
    return account_id


async def process_pending(router: DbRouter, crypto: Crypto, tenant: uuid.UUID) -> None:
    handler = InboxHandler(crypto, InboundProcessor(crypto).processors())
    async with UnitOfWork(router, ctx(tenant)) as uow:
        found = await uow.session.execute(
            select(WebhookInbox.id, WebhookInbox.provider)
            .where(WebhookInbox.status == "received")
            .order_by(WebhookInbox.received_at, WebhookInbox.provider_event_id)
        )
        pending_rows = list(found)
    for row in pending_rows:
        await handle(router, handler, tenant, row.id, provider=row.provider)


async def tenant_rows[T](engine: AsyncEngine, tenant: uuid.UUID, query: Select[T]) -> list[T]:
    async with UnitOfWork(DbRouter(engine), ctx(tenant)) as uow:
        return list(await uow.session.scalars(query))


async def test_e03_s02_ac1_ac2_a_message_delivered_three_times_is_stored_and_announced_once_for_its_tenant(
    settings: Settings, tenants: dict[str, uuid.UUID], test_engine: AsyncEngine, crypto: Crypto
) -> None:
    counted = Counted()
    store = SqlChannelRouteStore(test_engine, settings.db_test_platform_schema)
    hooks = GatewayHooks(
        verifier=WebhookVerifier({"meta": (SecretStr(APP_SECRET),)}, max_body_bytes=100_000),
        channels=InboundChannels(ChannelRoutes(store), UnroutedWebhooks(store), DbRouter(test_engine)),
        crypto=crypto,
        meta_verify_tokens=(),
        telegram_keys=(),
        duplicates=counted,
    )
    app = create_gateway_app(readiness=ready, hooks=hooks)
    await add_account(test_engine, tenants["a"], "whatsapp", NUMBER_A)
    body = whatsapp_text(NUMBER_A, "wamid.IN1")
    router = DbRouter(test_engine)

    answers = [await post(app, "/v1/whatsapp", body, signed(body)) for _ in range(3)]
    await process_pending(router, crypto, tenants["a"])

    assert answers == [200, 200, 200]
    assert counted.adds == [(1, {"provider": "meta"})] * 2
    [message] = await tenant_rows(test_engine, tenants["a"], select(Message))
    [conversation] = await tenant_rows(test_engine, tenants["a"], select(Conversation))
    assert (message.direction, message.status, message.provider_message_id) == (
        "inbound",
        "received",
        "wamid.IN1",
    )
    assert message.conversation_id == conversation.id
    assert (conversation.channel, conversation.status) == ("whatsapp", "open")
    assert conversation.last_inbound_at == datetime.fromtimestamp(SENT, UTC)
    assert conversation.service_window_ends_at == datetime.fromtimestamp(SENT, UTC) + timedelta(hours=24)
    keys = await crypto.keys(ctx(tenants["a"]))
    assert message.body_ct is not None
    assert conversation.external_thread_key_ct is not None
    assert b"cardiology" not in message.body_ct
    assert json.loads(keys.open(BODY, message.id, message.body_ct))["text"] == "need a cardiology visit"
    assert keys.open_text(CONTACT_FIELD, conversation.id, conversation.external_thread_key_ct) == CONTACT
    received = await tenant_rows(
        test_engine, tenants["a"], select(OutboxEvent).where(OutboxEvent.event_type == "message.received")
    )
    assert [event.payload["message_id"] for event in received] == [str(message.id)]
    assert await tenant_rows(test_engine, tenants["b"], select(Message)) == []


async def test_e03_s02_the_same_contact_writing_again_continues_its_open_conversation(
    gateway: FastAPI, tenants: dict[str, uuid.UUID], test_engine: AsyncEngine, crypto: Crypto
) -> None:
    await add_account(test_engine, tenants["a"], "whatsapp", NUMBER_A)
    for wamid in ("wamid.F1", "wamid.F2"):
        body = whatsapp_text(NUMBER_A, wamid)
        assert await post(gateway, "/v1/whatsapp", body, signed(body)) == 200

    await process_pending(DbRouter(test_engine), crypto, tenants["a"])

    messages = await tenant_rows(
        test_engine, tenants["a"], select(Message).order_by(Message.provider_message_id)
    )
    assert [m.provider_message_id for m in messages] == ["wamid.F1", "wamid.F2"]
    assert len({m.conversation_id for m in messages}) == 1


async def test_e03_s02_a_message_for_a_number_the_tenant_has_no_account_for_is_ignored(
    gateway: FastAPI, tenants: dict[str, uuid.UUID], test_engine: AsyncEngine, crypto: Crypto
) -> None:
    body = whatsapp_text(NUMBER_A, "wamid.NOACC")
    assert await post(gateway, "/v1/whatsapp", body, signed(body)) == 200

    await process_pending(DbRouter(test_engine), crypto, tenants["a"])

    [row] = await rows(test_engine, tenants["a"])
    assert row.status == "ignored"
    assert await tenant_rows(test_engine, tenants["a"], select(Message)) == []


async def test_e03_s02_ac5_statuses_out_of_order_end_forward_only_with_each_time_kept(
    gateway: FastAPI, tenants: dict[str, uuid.UUID], test_engine: AsyncEngine, crypto: Crypto
) -> None:
    await add_account(test_engine, tenants["a"], "whatsapp", NUMBER_A)
    body = whatsapp_text(NUMBER_A, "wamid.IN2")
    assert await post(gateway, "/v1/whatsapp", body, signed(body)) == 200
    router = DbRouter(test_engine)
    await process_pending(router, crypto, tenants["a"])
    [conversation] = await tenant_rows(test_engine, tenants["a"], select(Conversation))
    outbound = {"read": uuid.uuid7(), "failed": uuid.uuid7()}
    async with UnitOfWork(router, ctx(tenants["a"])) as uow:
        for name, message_id in outbound.items():
            await uow.session.execute(
                insert(Message).values(
                    id=message_id,
                    conversation_id=conversation.id,
                    direction="outbound",
                    sender_kind="agent",
                    kind="text",
                    purpose="conversation",
                    status="queued",
                    provider_message_id=f"wamid.OUT.{name}",
                    body_purge_after=datetime.now(UTC) + timedelta(days=365),
                )
            )
    reports = [
        whatsapp_status(NUMBER_A, "wamid.OUT.read", "read", SENT + 30),
        whatsapp_status(NUMBER_A, "wamid.OUT.read", "delivered", SENT + 20),
        whatsapp_status(NUMBER_A, "wamid.OUT.read", "sent", SENT + 10),
        whatsapp_status(NUMBER_A, "wamid.OUT.failed", "sent", SENT + 10),
        whatsapp_status(NUMBER_A, "wamid.OUT.failed", "failed", SENT + 15, [{"code": 131026, "title": "x"}]),
        whatsapp_status(NUMBER_A, "wamid.OUT.failed", "delivered", SENT + 40),  # after failed: too late
    ]
    for report in reports:
        assert await post(gateway, "/v1/whatsapp", report, signed(report)) == 200
        await process_pending(router, crypto, tenants["a"])

    read, failed = [
        (await tenant_rows(test_engine, tenants["a"], select(Message).where(Message.id == outbound[name])))[0]
        for name in ("read", "failed")
    ]
    assert (read.status, read.sent_at, read.delivered_at, read.read_at) == ("read", at(10), at(20), at(30))
    assert (failed.status, failed.error_code, failed.sent_at) == ("failed", "131026", at(10))
    changes = await tenant_rows(
        test_engine,
        tenants["a"],
        select(OutboxEvent)
        .where(OutboxEvent.event_type == "message.status_changed")
        .order_by(OutboxEvent.id),
    )
    assert [(e.payload["message_id"], e.payload["status"]) for e in changes] == [
        (str(outbound["read"]), "read"),
        (str(outbound["failed"]), "sent"),
        (str(outbound["failed"]), "failed"),
    ]


async def test_e03_s08_a_telegram_message_opens_a_conversation_on_the_bot_s_account(
    gateway: FastAPI, tenants: dict[str, uuid.UUID], test_engine: AsyncEngine, crypto: Crypto
) -> None:
    await add_account(test_engine, tenants["a"], "telegram", BOT)
    update_body = {
        "update_id": 77,
        "message": {"message_id": 3, "date": SENT, "chat": {"id": 4242, "type": "private"}, "text": "hello"},
    }
    body = json.dumps(update_body).encode()
    headers = {TELEGRAM_HEADER: telegram_secrets([TELEGRAM_KEY], BOT)[0]}
    assert await post(gateway, f"/v1/telegram/{BOT}", body, headers) == 200

    await process_pending(DbRouter(test_engine), crypto, tenants["a"])

    [message] = await tenant_rows(test_engine, tenants["a"], select(Message))
    [conversation] = await tenant_rows(test_engine, tenants["a"], select(Conversation))
    assert (message.provider_message_id, conversation.channel) == ("4242:3", "telegram")
    assert conversation.service_window_ends_at is None


async def test_e03_s02_ac6_processing_logs_hold_no_contact_name_or_text(
    gateway: FastAPI, tenants: dict[str, uuid.UUID], test_engine: AsyncEngine, crypto: Crypto
) -> None:
    await add_account(test_engine, tenants["a"], "whatsapp", NUMBER_A)
    body = whatsapp_text(NUMBER_A, "wamid.LOG", text="my phone is 9800000042")
    with structlog.testing.capture_logs() as captured:
        assert await post(gateway, "/v1/whatsapp", body, signed(body)) == 200
        await process_pending(DbRouter(test_engine), crypto, tenants["a"])

    assert {"webhook_stored", "inbound_message_stored"} <= {entry["event"] for entry in captured}
    logged = json.dumps(captured, default=str)
    for secret in (CONTACT, "9800000042", "Made Up", "my phone"):
        assert secret not in logged
