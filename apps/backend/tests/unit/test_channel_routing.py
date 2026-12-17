"""The tenant of a channel message comes from the receiving channel identity (P2-S03-T02: P2-S03-AC1, AC2 and
the 60 s of AC6; backend LLD 6.3, 7.6; CTL-17, CTL-30).

The fake store stands in for Postgres at the port; everything else is the code under test. The SQL, its grants
and a routed inbox row: tests/integration/test_channel_routing.py.
"""

import asyncio
from collections import Counter as Tally
from collections.abc import Iterator
from typing import Any, get_args
from uuid import UUID

import httpx
import pytest
import structlog
from opentelemetry.context import Context
from opentelemetry.metrics import Counter
from opentelemetry.util.types import Attributes
from sqlalchemy import make_url
from sqlalchemy.exc import OperationalError
from sqlalchemy.ext.asyncio import async_sessionmaker

from clinic.channels.app import routing
from clinic.channels.app.routing import (
    CACHE_SECONDS,
    MAX_UNKNOWN_IDENTITIES,
    ChannelKind,
    ChannelRoute,
    ChannelRoutes,
    ChannelRoutingUnavailableError,
    InboundChannels,
    TenantStatus,
    UnroutedWebhooks,
)
from clinic.channels.infra.routing import record_statement, route_query
from clinic.entrypoints.gateway import create_gateway_app

TENANT_A = UUID("00000000-0000-7000-8000-00000000000a")
TENANT_B = UUID("00000000-0000-7000-8000-00000000000b")
BRANCH = UUID("00000000-0000-7000-8000-0000000000b1")
CLUSTER = UUID("00000000-0000-7000-8000-0000000000c1")
NUMBER_A, NUMBER_B, UNKNOWN = "1234567890", "1234567891", "5550001111"
ERROR_TEXT = "could not connect as clinic_gateway to 10.0.0.7 for 5550001111"


def route(tenant: UUID = TENANT_A, status: TenantStatus = "active") -> ChannelRoute:
    return ChannelRoute(tenant_id=tenant, branch_id=None, db_cluster_id=CLUSTER, tenant_status=status)


class FakeClock:
    def __init__(self) -> None:
        self.now = 5_000.0

    def __call__(self) -> float:
        return self.now

    def advance(self, seconds: float) -> None:
        self.now += seconds


class FakeStore:
    """Answers with what the database held when the query started; can be down or slow."""

    def __init__(self, held: dict[tuple[ChannelKind, str], ChannelRoute] | None = None) -> None:
        self.held = held or {}
        self.lookups: list[str] = []
        self.rows: list[tuple[str, str | None, str | None]] = []
        self.error: Exception | None = None
        self.gate: asyncio.Event | None = None
        self.asked = asyncio.Event()

    async def _answer(self) -> None:
        self.asked.set()
        error, gate = self.error, self.gate
        if gate is not None:
            await gate.wait()
        if error is not None:
            raise error

    async def find_route(self, kind: ChannelKind, external_key: str) -> ChannelRoute | None:
        self.lookups.append(external_key)
        found = self.held.get((kind, external_key))
        await self._answer()
        return found

    async def add_unrouted(self, kind: ChannelKind, external_key: str | None, event_type: str | None) -> None:
        await self._answer()
        self.rows.append((kind, external_key, event_type))


class UnroutedMessages(Counter):
    """The instrument the metrics SDK would give; keeps what was added."""

    def __init__(self) -> None:
        self.by_channel: Tally[object] = Tally()

    def add(self, amount: int | float, attributes: Attributes = None, context: Context | None = None) -> None:
        self.by_channel[(attributes or {}).get("channel")] += int(amount)


def database_down() -> OperationalError:
    return OperationalError("select 1", None, ConnectionRefusedError(ERROR_TEXT))


@pytest.fixture
def clock() -> FakeClock:
    return FakeClock()


@pytest.fixture
def store() -> FakeStore:
    return FakeStore({("whatsapp", NUMBER_A): route(), ("whatsapp", NUMBER_B): route(TENANT_B)})


@pytest.fixture
def routes(store: FakeStore, clock: FakeClock) -> ChannelRoutes:
    return ChannelRoutes(store, clock=clock)


@pytest.fixture
def counter() -> UnroutedMessages:
    return UnroutedMessages()


@pytest.fixture
def unrouted(store: FakeStore, clock: FakeClock, counter: UnroutedMessages) -> UnroutedWebhooks:
    return UnroutedWebhooks(store, clock=clock, counter=counter)


@pytest.fixture
def logs() -> Iterator[list[Any]]:
    with structlog.testing.capture_logs() as captured:
        yield captured


def held(routes: ChannelRoutes) -> int:
    """How many identities the cache keeps in memory."""
    return len(routes._known) + len(routes._unknown) + len(routes._lookups)


def events(logs: list[Any], name: str) -> list[Any]:
    return [line for line in logs if line["event"] == name]


async def test_each_channel_identity_gives_its_own_tenant(routes: ChannelRoutes, store: FakeStore) -> None:
    """P2-S03-AC1: the key alone decides, per channel; the same key on another channel is not a route."""
    assert await routes.resolve_channel("whatsapp", NUMBER_A) == route(TENANT_A)
    assert await routes.resolve_channel("whatsapp", NUMBER_B) == route(TENANT_B)
    assert await routes.resolve_channel("telegram", NUMBER_A) is None
    assert await routes.resolve_channel("sms", NUMBER_A) is None
    assert store.lookups == [NUMBER_A, NUMBER_B, NUMBER_A, NUMBER_A]


async def test_a_route_is_reused_for_60_seconds_and_then_read_again(
    routes: ChannelRoutes, store: FakeStore, clock: FakeClock
) -> None:
    """P2-S03-AC6: a replaced or disabled route stops and a new one starts within 60 s, whoever was cached."""
    assert await routes.resolve_channel("whatsapp", NUMBER_A) == route(TENANT_A)
    assert await routes.resolve_channel("whatsapp", UNKNOWN) is None
    store.held = {("whatsapp", NUMBER_A): route(TENANT_B), ("whatsapp", UNKNOWN): route(TENANT_B)}
    clock.advance(CACHE_SECONDS - 0.1)
    assert await routes.resolve_channel("whatsapp", NUMBER_A) == route(TENANT_A)
    assert await routes.resolve_channel("whatsapp", UNKNOWN) is None
    assert store.lookups == [NUMBER_A, UNKNOWN]
    clock.advance(0.1)
    assert await routes.resolve_channel("whatsapp", NUMBER_A) == route(TENANT_B)
    assert await routes.resolve_channel("whatsapp", UNKNOWN) == route(TENANT_B)
    store.held = {}
    clock.advance(CACHE_SECONDS)
    assert await routes.resolve_channel("whatsapp", NUMBER_A) is None
    assert CACHE_SECONDS == 60.0


async def test_the_60_seconds_count_from_the_start_of_the_query(
    routes: ChannelRoutes, store: FakeStore, clock: FakeClock
) -> None:
    """A route changed while a slow query runs is not in its answer, so the answer is already that old."""
    store.gate = asyncio.Event()
    first = asyncio.create_task(routes.resolve_channel("whatsapp", NUMBER_A))
    await store.asked.wait()
    store.held = {}
    clock.advance(40)
    store.gate.set()
    assert await first == route(TENANT_A)
    clock.advance(20)
    assert await routes.resolve_channel("whatsapp", NUMBER_A) is None


async def test_messages_for_one_identity_share_one_query(routes: ChannelRoutes, store: FakeStore) -> None:
    store.gate = asyncio.Event()
    waiting = [asyncio.create_task(routes.resolve_channel("whatsapp", NUMBER_A)) for _ in range(5)]
    await asyncio.sleep(0)
    waiting[0].cancel()  # a provider that hangs up takes nothing from the others
    await asyncio.sleep(0)
    store.gate.set()
    answers = await asyncio.gather(*waiting, return_exceptions=True)
    assert isinstance(answers[0], asyncio.CancelledError)
    assert answers[1:] == [route()] * 4
    assert store.lookups == [NUMBER_A]


@pytest.mark.parametrize("status", get_args(TenantStatus.__value__))
async def test_only_a_closed_tenant_gets_nothing(
    status: TenantStatus, routes: ChannelRoutes, store: FakeStore
) -> None:
    """E05-S05-AC4: a suspended tenant still receives messages, because emergency replies and the hospital's
    number go on; the status travels with the route. A closed tenant's data is deleted, so nothing new is
    stored for it."""
    store.held = {("whatsapp", NUMBER_A): route(status=status)}
    found = await routes.resolve_channel("whatsapp", NUMBER_A)
    assert found == (None if status == "closed" else route(status=status))


async def test_an_outage_is_never_answered_as_no_route(
    routes: ChannelRoutes, store: FakeStore, clock: FakeClock, logs: list[Any]
) -> None:
    """P4-S04-AC5: the provider must send the message again, so a failed lookup raises, also for a route whose
    60 s are over; the next message asks again."""
    await routes.resolve_channel("whatsapp", NUMBER_A)
    clock.advance(CACHE_SECONDS)
    store.error = database_down()
    for number in (NUMBER_A, UNKNOWN):
        with pytest.raises(ChannelRoutingUnavailableError):
            await routes.resolve_channel("whatsapp", number)
    store.error = None
    assert await routes.resolve_channel("whatsapp", NUMBER_A) == route()
    assert await routes.resolve_channel("whatsapp", UNKNOWN) is None
    failures = events(logs, "channel_lookup_failed")
    assert [line["error"] for line in failures] == ["OperationalError"] * 2
    assert "10.0.0.7" not in str(logs)
    assert UNKNOWN not in str(logs)


async def test_a_failed_lookup_reaches_every_waiting_message(routes: ChannelRoutes, store: FakeStore) -> None:
    store.gate, store.error = asyncio.Event(), database_down()
    waiting = [asyncio.create_task(routes.resolve_channel("whatsapp", NUMBER_A)) for _ in range(3)]
    await asyncio.sleep(0)
    store.gate.set()
    answers = await asyncio.gather(*waiting, return_exceptions=True)
    assert [type(answer) for answer in answers] == [ChannelRoutingUnavailableError] * 3
    assert ERROR_TEXT not in str([(answer, getattr(answer, "__cause__", None)) for answer in answers])


async def test_a_query_that_hangs_gives_up_in_time_to_answer_the_provider(
    routes: ChannelRoutes, unrouted: UnroutedWebhooks, store: FakeStore, monkeypatch: pytest.MonkeyPatch
) -> None:
    assert routing.QUERY_TIMEOUT_SECONDS < 5  # Razorpay's limit, the shortest one (backend LLD 7.6)
    monkeypatch.setattr(routing, "QUERY_TIMEOUT_SECONDS", 0.01)
    store.gate = asyncio.Event()
    with pytest.raises(ChannelRoutingUnavailableError):
        async with asyncio.timeout(2):  # a lookup without a limit fails here instead of hanging the suite
            await routes.resolve_channel("whatsapp", NUMBER_A)
    with pytest.raises(ChannelRoutingUnavailableError):
        async with asyncio.timeout(2):
            await unrouted.record("whatsapp", UNKNOWN, "messages")
    store.gate = None
    assert await routes.resolve_channel("whatsapp", NUMBER_A) == route()


async def test_random_identities_cause_a_bounded_number_of_queries(
    routes: ChannelRoutes, store: FakeStore, clock: FakeClock, logs: list[Any]
) -> None:
    """A flood of unknown keys costs at most MAX_UNKNOWN_IDENTITIES queries per 60 s. A key over the limit is
    not looked up, so it is refused and sent again, never taken for unrouted. Known routes go on."""
    await routes.resolve_channel("whatsapp", NUMBER_A)
    clock.advance(CACHE_SECONDS - 1)
    refused = 0
    for number in range(3 * MAX_UNKNOWN_IDENTITIES):
        try:
            assert await routes.resolve_channel("whatsapp", f"9{number}") is None
        except ChannelRoutingUnavailableError:
            refused += 1
    assert refused == 2 * MAX_UNKNOWN_IDENTITIES
    assert len(store.lookups) == 1 + MAX_UNKNOWN_IDENTITIES
    assert len(events(logs, "channel_lookups_refused")) == 1
    clock.advance(1)
    assert await routes.resolve_channel("whatsapp", NUMBER_A) == route()  # its 60 s are over
    assert await routes.resolve_channel("whatsapp", "91") is None  # cached
    with pytest.raises(ChannelRoutingUnavailableError):
        await routes.resolve_channel("whatsapp", NUMBER_B)
    clock.advance(CACHE_SECONDS)
    assert await routes.resolve_channel("whatsapp", NUMBER_B) == route(TENANT_B)
    assert held(routes) == 2  # what the flood left behind is gone


async def test_simultaneous_random_identities_stay_within_the_limit(
    routes: ChannelRoutes, store: FakeStore
) -> None:
    store.gate = asyncio.Event()
    waiting = [
        asyncio.create_task(routes.resolve_channel("sms", f"S{number}"))
        for number in range(2 * MAX_UNKNOWN_IDENTITIES)
    ]
    await asyncio.sleep(0)
    store.gate.set()
    answers = await asyncio.gather(*waiting, return_exceptions=True)
    assert len(store.lookups) == MAX_UNKNOWN_IDENTITIES
    assert Tally(type(answer) for answer in answers) == {
        type(None): MAX_UNKNOWN_IDENTITIES,
        ChannelRoutingUnavailableError: MAX_UNKNOWN_IDENTITIES,
    }


async def test_known_routes_are_bounded_too(
    store: FakeStore, clock: FakeClock, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(routing, "MAX_KNOWN_ROUTES", 2)
    store.held = {("whatsapp", str(number)): route() for number in range(4)}
    routes = ChannelRoutes(store, clock=clock)
    for number in ("0", "1", "0", "2", "0", "1"):
        assert await routes.resolve_channel("whatsapp", number) == route()
    assert store.lookups == ["0", "1", "2", "1"]  # the least recently used one went
    assert held(routes) == 2


@pytest.mark.parametrize("key", ["", "x" * 201, "12\x0034", "12\n34", "\ud800"])
async def test_a_key_no_route_can_have_is_not_looked_up(
    key: str, routes: ChannelRoutes, unrouted: UnroutedWebhooks, store: FakeStore
) -> None:
    """PostgreSQL cannot even store some of them, and an error would make the provider retry for days."""
    assert await routes.resolve_channel("whatsapp", key) is None
    await unrouted.record("whatsapp", key, "messages")
    assert store.lookups == []
    assert store.rows == [("whatsapp", None, "messages")]


async def test_an_unrouted_message_leaves_one_row_per_identity_and_is_counted_each_time(
    unrouted: UnroutedWebhooks, store: FakeStore, clock: FakeClock, counter: UnroutedMessages
) -> None:
    """P2-S03-AC2: only the channel, our own account's key and the event type are stored. A busy misrouted
    number adds one row per 60 s, not one per message; the metric counts every message."""
    for _ in range(3):
        await unrouted.record("whatsapp", UNKNOWN, "messages")
    await unrouted.record("sms", "SUNRIS", "delivery report for Asha")  # text is not an event type
    await unrouted.record("sms", "Dr Asha Rao", "dlr")  # nor is this an account of ours
    clock.advance(CACHE_SECONDS)
    await unrouted.record("whatsapp", UNKNOWN, "messages")
    assert store.rows == [
        ("whatsapp", UNKNOWN, "messages"),
        ("sms", "SUNRIS", None),
        ("sms", None, "dlr"),
        ("whatsapp", UNKNOWN, "messages"),
    ]
    assert counter.by_channel == {"whatsapp": 4, "sms": 2}


async def test_no_message_is_acknowledged_before_its_row_is_stored(
    unrouted: UnroutedWebhooks, store: FakeStore, counter: UnroutedMessages, logs: list[Any]
) -> None:
    """Messages that arrive during the insert wait for it. When it fails none is acknowledged or counted, so
    the provider sends them all again; one that hangs up takes nothing from the others."""

    def three_at_once() -> list[asyncio.Task[None]]:
        store.gate = asyncio.Event()
        return [asyncio.create_task(unrouted.record("whatsapp", UNKNOWN, "messages")) for _ in range(3)]

    store.error = database_down()
    waiting = three_at_once()
    await store.asked.wait()
    assert store.gate is not None
    store.gate.set()
    answers = await asyncio.gather(*waiting, return_exceptions=True)
    assert [type(answer) for answer in answers] == [ChannelRoutingUnavailableError] * 3
    assert (store.rows, counter.by_channel) == ([], {})
    assert len(events(logs, "unrouted_webhook_not_recorded")) == 1
    assert "10.0.0.7" not in str(logs)

    store.error = None
    store.asked.clear()
    waiting = three_at_once()
    await store.asked.wait()
    waiting[0].cancel()
    await asyncio.sleep(0)
    store.gate.set()
    answers = await asyncio.gather(*waiting, return_exceptions=True)
    assert isinstance(answers[0], asyncio.CancelledError)
    assert answers[1:] == [None, None]
    assert store.rows == [("whatsapp", UNKNOWN, "messages")]
    assert counter.by_channel == {"whatsapp": 2}


async def test_more_than_ten_unrouted_messages_in_five_minutes_alert_once(
    unrouted: UnroutedWebhooks, clock: FakeClock, logs: list[Any]
) -> None:
    """P2-S03-AC2. Operators alert on the critical line, which names no account key."""
    for _ in range(10):
        await unrouted.record("whatsapp", UNKNOWN, "messages")
        clock.advance(10)
    assert events(logs, "unrouted_messages_high") == []
    for _ in range(20):
        await unrouted.record("whatsapp", UNKNOWN, "messages")
    [alert] = events(logs, "unrouted_messages_high")
    assert alert == {
        "event": "unrouted_messages_high",
        "log_level": "critical",
        "channel": "whatsapp",
        "more_than": 10,
        "window_seconds": 300,
    }
    clock.advance(300)
    for _ in range(11):
        await unrouted.record("whatsapp", UNKNOWN, "messages")
    assert len(events(logs, "unrouted_messages_high")) == 2


async def test_ten_in_five_minutes_do_not_alert_however_long_it_goes_on(
    unrouted: UnroutedWebhooks, clock: FakeClock, logs: list[Any]
) -> None:
    for _ in range(50):
        await unrouted.record("whatsapp", UNKNOWN, "messages")
        clock.advance(30)
    assert events(logs, "unrouted_messages_high") == []


async def test_a_message_without_a_route_opens_no_unit_of_work(
    routes: ChannelRoutes, unrouted: UnroutedWebhooks, store: FakeStore
) -> None:
    """P2-S03-AC2: never guessed into a tenant. The factory below has no database to connect to."""
    inbound = InboundChannels(routes, unrouted, async_sessionmaker())
    async with inbound.unit_of_work("whatsapp", UNKNOWN, event_type="messages") as uow:
        assert uow is None
    assert store.rows == [("whatsapp", UNKNOWN, "messages")]


async def test_the_gateway_answers_503_when_it_cannot_route(
    routes: ChannelRoutes, unrouted: UnroutedWebhooks, store: FakeStore
) -> None:
    """P4-S04-AC5: not 200, so the provider sends the event again; the answer says nothing else."""

    async def ready() -> bool:
        return True

    app = create_gateway_app(readiness=ready)
    inbound = InboundChannels(routes, unrouted, async_sessionmaker())

    @app.post("/probe")
    async def probe() -> str:
        async with inbound.unit_of_work("whatsapp", UNKNOWN, event_type="messages") as uow:
            return str(uow)

    store.error = database_down()
    transport = httpx.ASGITransport(app=app)
    async with httpx.AsyncClient(transport=transport, base_url="http://gateway") as client:
        refused = await client.post("/probe")
        store.error = None
        answered = await client.post("/probe")
    assert (refused.status_code, refused.content) == (503, b"")
    assert answered.status_code == 200


def test_the_statements_stay_within_the_gateway_role_grants() -> None:
    """The text asyncpg sends. p004 grants the gateway INSERT on three columns and no SELECT, so there is no
    RETURNING; a route comes only from the lookup function, whose schema is the configured one."""
    dialect = make_url("postgresql+asyncpg://").get_dialect()()
    insert = str(record_statement("platform", "whatsapp", UNKNOWN, "messages").compile(dialect=dialect))
    assert insert.replace("::VARCHAR", "") == (
        "INSERT INTO platform.unrouted_webhooks (provider, external_key, event_type) VALUES ($1, $2, $3)"
    )
    query = " ".join(str(route_query("platform", "whatsapp", NUMBER_A).compile(dialect=dialect)).split())
    assert "FROM platform.resolve_channel_route(" in query
    assert NUMBER_A not in query + insert
    assert UNKNOWN not in query + insert
