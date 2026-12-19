"""Several handlers of one queue (P4-S01-T04; backend LLD 8.2, 8.4): each has its own copy of an event, so one
that fails neither repeats nor holds up another, and a FIFO queue still gives each its events in order.

The relay's sender, the producer, the in-memory queue and the consumers are the real ones; only the unit of
work reaches no database. The dedupe rows are in tests/integration/test_consumer_dedupe.py.
"""

from collections.abc import Callable
from pathlib import Path
from uuid import UUID, uuid7

import pytest

from clinic.shared import events
from clinic.shared.db import UnitOfWork
from clinic.shared.events import APPOINTMENT_BOOKED, EventSchema, registry
from clinic.shared.local_object_store import LocalObjectStore
from clinic.shared.messaging.consumer import Handler
from clinic.shared.messaging.envelope import Envelope, outbox_message
from clinic.shared.messaging.local_queue import LocalQueue
from clinic.shared.messaging.producer import QueueProducer
from clinic.shared.messaging.queue import OutgoingMessage
from clinic.shared.messaging.relay import EventSender
from clinic.shared.messaging.subscriptions import QueueHandlers, Subscription, subscriptions
from clinic.shared.observability import configure_logging

from .messaging_doubles import TENANT_A, FakeClock, log_events, offline_sessions, outbox_row

ORDERED = "events-ordered"
NOTED = EventSchema("appointment.noted", 1, "appointment", {"appointment_id": "id"}, ("events",))
NEWER = EventSchema(
    "appointment.booked",
    2,
    "appointment",
    {"appointment_id": "id"},
    (ORDERED,),
    fifo_key="appointment_id",
)


@pytest.fixture(autouse=True)
def json_logs() -> None:
    configure_logging("INFO")


@pytest.fixture
def clock() -> FakeClock:
    return FakeClock()


@pytest.fixture
def queue(clock: FakeClock) -> LocalQueue:
    return LocalQueue(clock=clock)


class Recorder:
    """Handles what it is given, except the events in `fails`."""

    def __init__(self) -> None:
        self.attempts: list[UUID] = []
        self.done: list[UUID] = []
        self.fails: set[UUID] = set()

    async def __call__(self, envelope: Envelope, uow: UnitOfWork) -> None:
        self.attempts.append(envelope.event_id)
        if envelope.event_id in self.fails:
            raise RuntimeError("provider down")
        self.done.append(envelope.event_id)


def booked(name: str, handler: Handler, *more: EventSchema) -> Subscription:
    return Subscription(name=name, queue=ORDERED, events=(APPOINTMENT_BOOKED, *more), handler=handler)


class Pipeline:
    """The relay's sender and the worker's reader of one queue, over the same handlers."""

    def __init__(
        self, queue: LocalQueue, clock: FakeClock, objects: LocalObjectStore, *handlers: Subscription
    ) -> None:
        self.clock = clock
        self.queue = queue
        self.sender = EventSender(QueueProducer(port=queue, objects=objects), handlers, clock=clock)
        self.reader = QueueHandlers(
            ORDERED, handlers, port=queue, sessions=offline_sessions(), objects=objects
        )

    async def publish(self, *appointments: UUID, version: int = 1) -> list[UUID]:
        rows = [outbox_row(appointment=appointment) for appointment in appointments]
        for row in rows:
            row.event_version, row.attempts = version, 0
            assert await self.sender.send(row, set())
        return [row.id for row in rows]

    async def drain(self) -> list[str]:
        """Every message that is receivable now, each once."""
        outcomes: list[str] = []
        while polled := await self.reader.poll_once():
            outcomes += polled
        return outcomes


@pytest.fixture
def pipeline(queue: LocalQueue, clock: FakeClock, tmp_path: Path) -> Callable[..., Pipeline]:
    return lambda *handlers: Pipeline(queue, clock, LocalObjectStore(tmp_path), *handlers)


async def test_a_handler_that_fails_neither_repeats_nor_holds_up_another_and_keeps_its_own_order(
    pipeline: Callable[..., Pipeline],
) -> None:
    broken, sound = Recorder(), Recorder()
    run = pipeline(booked("tests.broken", broken), booked("tests.sound", sound))
    appointment = uuid7()
    first, second, third = await run.publish(appointment, appointment, appointment)
    broken.fails = {first}
    assert sorted(await run.drain()) == ["failed", "handled", "handled", "handled"]
    assert sound.done == [first, second, third]
    assert broken.attempts == [first]  # its later events of the appointment wait for this one

    broken.fails = set()
    run.clock.now += 60
    assert await run.drain() == ["handled"] * 3
    assert broken.done == [first, second, third]
    assert sound.attempts == [first, second, third]


async def test_a_dead_letter_is_one_handlers_and_names_it(pipeline: Callable[..., Pipeline]) -> None:
    broken, sound = Recorder(), Recorder()
    run = pipeline(booked("tests.broken", broken), booked("tests.sound", sound))
    appointment = uuid7()
    first, second = await run.publish(appointment, appointment)
    broken.fails = {first}
    for _ in range(6):
        await run.drain()
        run.clock.now += 1000
    [dead] = run.queue.dead_letters(ORDERED)
    assert dead.attributes["handler"] == "tests.broken"
    assert (dead.attributes["dead_letter_reason"], dead.attributes["last_error_class"]) == (
        "max_receives",
        "RuntimeError",
    )
    assert broken.attempts == [first] * 5 + [second]
    assert sound.attempts == [first, second]


async def test_an_event_goes_only_to_the_handlers_of_its_type(
    pipeline: Callable[..., Pipeline], monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(events, "EVENTS", registry(APPOINTMENT_BOOKED, NOTED))
    other = Recorder()
    run = pipeline(Subscription(name="tests.other", queue="events", events=(NOTED,), handler=other))
    await run.publish(uuid7())  # nobody asked for it: published, and nothing is queued
    assert await run.queue.receive(ORDERED, max_messages=1, wait_seconds=0) == []
    assert await run.queue.receive("events", max_messages=1, wait_seconds=0) == []


async def test_a_version_that_one_handler_does_not_read_is_dead_lettered_for_it_alone(
    pipeline: Callable[..., Pipeline], monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(events, "EVENTS", registry(APPOINTMENT_BOOKED, NEWER))
    behind, current = Recorder(), Recorder()
    run = pipeline(booked("tests.behind", behind), booked("tests.current", current, NEWER))
    [event_id] = await run.publish(uuid7(), version=2)
    assert sorted(await run.drain()) == ["dead_lettered", "handled"]
    assert (behind.attempts, current.done) == ([], [event_id])
    [dead] = run.queue.dead_letters(ORDERED)
    assert (dead.attributes["handler"], dead.attributes["dead_letter_reason"]) == (
        "tests.behind",
        "unsupported_version",
    )


async def test_a_message_for_a_handler_of_a_newer_release_is_kept_for_it(
    queue: LocalQueue, clock: FakeClock, pipeline: Callable[..., Pipeline]
) -> None:
    """During a rollout the old workers receive it too; it must not be lost, nor run by another handler."""
    old, new = Recorder(), Recorder()
    [event_id] = await pipeline(booked("tests.new", new)).publish(uuid7())
    older = pipeline(booked("tests.old", old))
    assert await older.drain() == ["failed"]
    clock.now += 60
    assert await pipeline(booked("tests.old", old), booked("tests.new", new)).drain() == ["handled"]
    assert (old.attempts, new.done) == ([], [event_id])


async def test_a_message_for_no_handler_is_dead_lettered_in_the_end(
    queue: LocalQueue, clock: FakeClock, pipeline: Callable[..., Pipeline], capsys: pytest.CaptureFixture[str]
) -> None:
    await queue.send(ORDERED, outbox_message(outbox_row()))  # not addressed at all
    run = pipeline(booked("tests.sound", Recorder()))
    for _ in range(5):
        await run.drain()
        clock.now += 1000
    [dead] = queue.dead_letters(ORDERED)
    assert dead.attributes["last_error_class"] == "UnknownHandlerError"
    failed = [e for e in log_events(capsys.readouterr().out) if e["event"] == "queue_message_failed"]
    assert {e["consumer"] for e in failed} == {"unknown-handler"}


async def test_a_message_without_a_tenant_is_refused_whoever_it_is_for(
    queue: LocalQueue, pipeline: Callable[..., Pipeline], capsys: pytest.CaptureFixture[str]
) -> None:
    """P2-S03-AC5 also for a message that names no handler either."""
    await queue.send(ORDERED, OutgoingMessage(body="{}", attributes={}, group_id="g"))
    assert await pipeline(booked("tests.sound", Recorder())).drain() == ["dead_lettered"]
    [dead] = queue.dead_letters(ORDERED)
    assert dead.attributes["dead_letter_reason"] == "missing_tenant"
    assert "queue_message_missing_tenant" in capsys.readouterr().out


def test_a_subscription_that_could_never_work_is_refused_at_import() -> None:
    handler = Recorder()
    with pytest.raises(ValueError, match="name must be"):
        booked("Tests Reminders", handler)
    with pytest.raises(ValueError, match="at least one event"):
        Subscription(name="tests.none", queue=ORDERED, events=(), handler=handler)
    with pytest.raises(ValueError, match="does not travel on events"):
        Subscription(name="tests.unordered", queue="events", events=(APPOINTMENT_BOOKED,), handler=handler)
    with pytest.raises(ValueError, match="same name"):
        subscriptions(booked("tests.twice", handler), booked("tests.twice", handler))


async def test_the_longest_name_still_fits_a_message_group(
    queue: LocalQueue, pipeline: Callable[..., Pipeline]
) -> None:
    """SQS allows 128 characters (MessageGroupId)."""
    with pytest.raises(ValueError, match="name must be"):
        booked("n" * 51, Recorder())
    appointment = uuid7()
    await pipeline(booked("n" * 50, Recorder())).publish(appointment)
    [message] = await queue.receive(ORDERED, max_messages=1, wait_seconds=0)
    assert message.group_id == f"{TENANT_A}:{appointment}:{'n' * 50}"
    assert len(message.group_id) <= 128


async def test_each_copy_has_its_own_deduplication_id(tmp_path: Path) -> None:
    """With the event's id alone, SQS would drop every copy after the first for five minutes."""

    sent: list[str | None] = []

    class Spy(LocalQueue):
        async def send(self, queue: str, message: OutgoingMessage) -> str:
            sent.append(message.deduplication_id)
            return await super().send(queue, message)

    handlers = (booked("tests.a", Recorder()), booked("tests.b", Recorder()))
    sender = EventSender(QueueProducer(port=Spy(), objects=LocalObjectStore(tmp_path)), handlers)
    row = outbox_row()
    assert await sender.send(row, set())
    assert sent == [f"{row.id}:tests.a", f"{row.id}:tests.b"]
