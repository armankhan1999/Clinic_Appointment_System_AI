"""P4-S01-AC4 (P4-S01-T04) against Postgres with forced row-level security, as the app role: a consumer does
the work of an event once, however often its message arrives.

The handlers leave a real row behind, an outbox row of their own, so "once" is counted in the database. The
queue is the local adapter; the relay that publishes twice is the real one (test_outbox_relay.py).
"""

import asyncio
from collections.abc import AsyncIterator, Callable
from datetime import UTC, datetime
from pathlib import Path
from uuid import UUID, uuid7

import pytest
from sqlalchemy import func, select

from clinic.config import DbTarget, Settings
from clinic.db.models import ConsumedEvent, OutboxEvent
from clinic.shared.db import DbRouter, UnitOfWork
from clinic.shared.events import APPOINTMENT_BOOKED
from clinic.shared.local_object_store import LocalObjectStore
from clinic.shared.messaging.consumer import Handler, QueueConsumer
from clinic.shared.messaging.envelope import Envelope, outbox_message
from clinic.shared.messaging.producer import QueueProducer
from clinic.shared.messaging.relay import OutboxRelay
from clinic.shared.messaging.subscriptions import QueueHandlers
from clinic.shared.observability import configure_logging
from clinic.shared.outbox import DomainEvent

from ..unit.messaging_doubles import FakeClock, log_events
from .test_outbox_relay import (
    QUEUE,
    TENANT_A,
    TENANT_B,
    Crash,
    Queue,
    commit,
    context,
    never,
    relayed_to,
    rows_of,
)

type Build = Callable[..., QueueConsumer]


@pytest.fixture(autouse=True)
def json_logs() -> None:
    configure_logging("INFO")


@pytest.fixture
async def router(settings: Settings, clean_db: None) -> AsyncIterator[DbRouter]:
    router = DbRouter.from_settings(settings, DbTarget.test(settings))
    yield router
    await router.dispose()


@pytest.fixture
def clock() -> FakeClock:
    return FakeClock()


@pytest.fixture
def queue(clock: FakeClock) -> Queue:
    return Queue(clock=clock)


@pytest.fixture
def build(router: DbRouter, queue: Queue, tmp_path: Path) -> Build:
    def consumer(handler: Handler, *, name: str = "tests.dedupe", reads: str = QUEUE) -> QueueConsumer:
        return QueueConsumer(
            name=name,
            queue=reads,
            port=queue,
            sessions=router,
            objects=LocalObjectStore(tmp_path),
            handler=handler,
        )

    return consumer


class Effect:
    """A handler whose effect is a row: a later event of a new appointment, in the message's own tenant."""

    def __init__(self) -> None:
        self.calls = 0
        self.fails: Exception | None = None

    async def __call__(self, envelope: Envelope, uow: UnitOfWork) -> None:
        self.calls += 1
        appointment = uuid7()
        uow.outbox.add(
            DomainEvent.of(
                APPOINTMENT_BOOKED,
                appointment,
                {
                    "appointment_id": appointment,
                    "patient_id": uuid7(),
                    "doctor_id": uuid7(),
                    "start": datetime(2030, 1, 8, 9, 30, tzinfo=UTC),
                    "source": "staff",
                },
            )
        )
        await uow.session.flush()
        if self.fails is not None:
            raise self.fails


async def effects_and_consumed(router: DbRouter, tenant_id: UUID, *events: UUID) -> tuple[int, list[str]]:
    """How many rows the handlers left, and who consumed the events."""
    async with UnitOfWork(router, context(tenant_id)) as uow:
        rows = await uow.session.scalar(
            select(func.count()).select_from(OutboxEvent).where(OutboxEvent.id.not_in(events))
        )
        consumers = await uow.session.scalars(
            select(ConsumedEvent.consumer)
            .where(ConsumedEvent.event_id.in_(events))
            .order_by(ConsumedEvent.consumer)
        )
        return rows or 0, list(consumers)


async def test_ac4_an_event_republished_after_a_relay_crash_is_handled_once(
    router: DbRouter, queue: Queue, tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    """The relay dies after the queue took the event and before the row was marked."""
    [event_id] = await commit(router, TENANT_A, uuid7())
    effect = Effect()
    handlers = [relayed_to(effect, "tests.dedupe")]
    objects = LocalObjectStore(tmp_path)
    producer = QueueProducer(port=queue, objects=objects)

    def die() -> None:
        raise Crash

    queue.after_send = die
    with pytest.raises(Crash):
        await OutboxRelay(producer=producer, subscriptions=handlers, router=router).publish_due(
            stopping=never
        )
    queue.after_send = lambda: None
    assert (
        await OutboxRelay(producer=producer, subscriptions=handlers, router=router).publish_due(
            stopping=never
        )
        == 1
    )

    consumer = QueueHandlers(QUEUE, handlers, port=queue, sessions=router, objects=objects)
    outcomes = [await consumer.poll_once() for _ in range(3)]

    assert outcomes == [["handled"], ["duplicate"], []]  # the duplicate is acknowledged: it is gone
    assert queue.dead_letters(QUEUE) == []
    assert effect.calls == 1
    assert await effects_and_consumed(router, TENANT_A, event_id) == (1, ["tests.dedupe"])
    lines = [e for e in log_events(capsys.readouterr().out) if e["event"].startswith("queue_message_")]
    assert [(e["event"], e["level"], e["event_id"]) for e in lines] == [
        ("queue_message_handled", "info", str(event_id)),
        ("queue_message_duplicate", "info", str(event_id)),
    ]


async def test_of_two_handlers_of_an_event_only_the_one_that_failed_runs_again(
    router: DbRouter, queue: Queue, clock: FakeClock, tmp_path: Path
) -> None:
    """Each has its own message, unit of work and `consumed_events` row (backend LLD 8.4)."""
    [event_id] = await commit(router, TENANT_A, uuid7())
    broken, sound = Effect(), Effect()
    broken.fails = RuntimeError("provider down")
    handlers = [relayed_to(broken, "tests.broken"), relayed_to(sound, "tests.sound")]
    objects = LocalObjectStore(tmp_path)
    producer = QueueProducer(port=queue, objects=objects)
    relay = OutboxRelay(producer=producer, subscriptions=handlers, router=router)
    assert await relay.publish_due(stopping=never) == 1  # one event, two messages
    reader = QueueHandlers(QUEUE, handlers, port=queue, sessions=router, objects=objects)
    assert [await reader.poll_once() for _ in range(3)] == [["failed"], ["handled"], []]
    assert await effects_and_consumed(router, TENANT_A, event_id) == (1, ["tests.sound"])
    broken.fails = None
    clock.now += 60
    assert [await reader.poll_once() for _ in range(2)] == [["handled"], []]
    assert (broken.calls, sound.calls) == (2, 1)
    assert await effects_and_consumed(router, TENANT_A, event_id) == (2, ["tests.broken", "tests.sound"])


async def test_an_attempt_that_fails_is_not_remembered_so_the_retry_does_the_work(
    router: DbRouter, queue: Queue, build: Build, clock: FakeClock
) -> None:
    """The claim and the work commit together, or not at all."""
    [event_id] = await commit(router, TENANT_A, uuid7())
    await queue.send(QUEUE, outbox_message((await rows_of(router, TENANT_A))[event_id]))
    effect = Effect()
    effect.fails = RuntimeError("provider down")
    consumer = build(effect)
    assert await consumer.poll_once() == ["failed"]
    assert await effects_and_consumed(router, TENANT_A, event_id) == (0, [])
    effect.fails = None
    clock.now += 60
    assert await consumer.poll_once() == ["handled"]
    assert effect.calls == 2
    assert await effects_and_consumed(router, TENANT_A, event_id) == (1, ["tests.dedupe"])


async def test_two_workers_with_the_same_event_at_the_same_time_do_its_work_once(
    router: DbRouter, queue: Queue, build: Build
) -> None:
    """The second one's claim waits for the first one's commit, so it never runs beside it."""
    [event_id] = await commit(router, TENANT_A, uuid7())
    message = outbox_message((await rows_of(router, TENANT_A))[event_id])
    for _ in range(2):
        await queue.send("events", message)  # a standard queue may deliver both at once
    effect, first_is_running, go_on = Effect(), asyncio.Event(), asyncio.Event()

    async def slow(envelope: Envelope, uow: UnitOfWork) -> None:
        await effect(envelope, uow)
        first_is_running.set()
        await go_on.wait()

    consumer = build(slow, reads="events")
    first = asyncio.create_task(consumer.poll_once(max_messages=1))
    await asyncio.wait_for(first_is_running.wait(), 15)
    second = asyncio.create_task(consumer.poll_once(max_messages=1))
    await asyncio.sleep(2)
    assert not second.done()
    go_on.set()
    assert [await first, await second] == [["handled"], ["duplicate"]]
    assert effect.calls == 1
    assert await effects_and_consumed(router, TENANT_A, event_id) == (1, ["tests.dedupe"])


async def test_each_consumer_and_each_tenant_has_its_own_memory_of_what_it_did(
    router: DbRouter, queue: Queue, build: Build
) -> None:
    [mine], [theirs] = await commit(router, TENANT_A, uuid7()), await commit(router, TENANT_B, uuid7())
    rows = await rows_of(router, TENANT_A) | await rows_of(router, TENANT_B)
    effect = Effect()
    for name in ("tests.reminders", "tests.notices"):
        for event_id in (mine, theirs):
            await queue.send(QUEUE, outbox_message(rows[event_id]))
            assert await build(effect, name=name).poll_once() == ["handled"]
    assert effect.calls == 4
    both = ["tests.notices", "tests.reminders"]
    assert await effects_and_consumed(router, TENANT_A, mine, theirs) == (2, both)  # only its own rows
    assert await effects_and_consumed(router, TENANT_B, mine, theirs) == (2, both)
