"""The queue consumer base: no handler without a trustworthy tenant, and failures that end in the dead-letter
queue with their reason (P2-S03-AC4, P2-S03-T03; P4-S02-AC1, AC4, AC5, P4-S02-T03; backend LLD 6.3, 8.4,
8.7; CTL-17).

A message whose `tenant_id` attribute is absent, not a canonical tenant id, or different from the tenant in
its body never reaches its handler and never touches the database: it goes to the dead-letter queue with
reason `missing_tenant` and an alert-level log line that holds no body, attribute value or personal data.
The same holds for a stored envelope of another tenant. What handlers do against Postgres is in
tests/integration/test_consumer_tenancy.py; the order of one appointment's events is in
test_queue_ordering.py.
"""

import asyncio
import json
from collections.abc import AsyncIterator, Container
from pathlib import Path
from typing import Any
from uuid import UUID

import pytest
from sqlalchemy import event
from sqlalchemy.engine.interfaces import Dialect

from clinic.config import DbTarget
from clinic.db.models import OutboxEvent
from clinic.shared.db import POOLED_ROUTE, DbRouter, UnitOfWork
from clinic.shared.events import APPOINTMENT_BOOKED, EVENTS
from clinic.shared.local_object_store import LocalObjectStore
from clinic.shared.messaging.consumer import Handler, QueueConsumer, retry_ceiling_s
from clinic.shared.messaging.envelope import (
    EVENT_TYPE_ATTRIBUTE,
    MAX_STORED_ENVELOPE_BYTES,
    SCHEMA_VERSION_ATTRIBUTE,
    TENANT_ID_ATTRIBUTE,
    Envelope,
    outbox_message,
    parse_envelope,
    payload_key,
    pointer_message,
)
from clinic.shared.messaging.local_queue import LocalQueue
from clinic.shared.messaging.producer import QueueProducer
from clinic.shared.messaging.queue import (
    DEAD_LETTER_REASON_ATTRIBUTE,
    LAST_ERROR_CLASS_ATTRIBUTE,
    OutgoingMessage,
)
from clinic.shared.object_store import ObjectKey, ObjectStore
from clinic.shared.observability import configure_logging
from clinic.shared.tenancy import current_tenant

from .messaging_doubles import (
    TENANT_A,
    TENANT_B,
    FakeClock,
    large_payload,
    log_events,
    offline_sessions,
    outbox_row,
)
from .test_config import make_settings

QUEUE = "events"
PHONE = "+12025550150"  # synthetic (NANPA fictional range): must never reach a log line
VISIBILITY_S = 60.0


class ConnectAttemptedError(Exception):
    """Raised by the do_connect listener so no network connection is ever opened."""


@pytest.fixture
async def router() -> AsyncIterator[DbRouter]:
    settings = make_settings(db_ssl="disable")
    router = DbRouter.from_settings(settings, DbTarget.test(settings))
    yield router
    await router.dispose()


@pytest.fixture
def connects(router: DbRouter) -> list[dict[str, Any]]:
    """Every connection attempt; each is stopped before any network I/O."""
    attempts: list[dict[str, Any]] = []

    def capture(_dialect: Dialect, _record: object, _cargs: list[Any], cparams: dict[str, Any]) -> None:
        attempts.append(dict(cparams))
        raise ConnectAttemptedError

    event.listen(router.engine_for(POOLED_ROUTE).sync_engine, "do_connect", capture)
    return attempts


@pytest.fixture
def clock() -> FakeClock:
    return FakeClock()


@pytest.fixture
def queue(clock: FakeClock) -> LocalQueue:
    return LocalQueue(visibility_timeout_s=VISIBILITY_S, max_receives=2, clock=clock)


@pytest.fixture
def objects(tmp_path: Path) -> LocalObjectStore:
    return LocalObjectStore(tmp_path)


class RecordingHandler:
    def __init__(self) -> None:
        self.calls: list[Envelope] = []

    async def __call__(self, envelope: Envelope, uow: UnitOfWork) -> None:
        self.calls.append(envelope)


def body(tenant_id: UUID | str = TENANT_A) -> str:
    return json.dumps(
        {
            "event_id": "0193f6c2-7b1e-7c4a-9d0e-2f5a1c3b8e47",
            "type": "appointment.booked",
            "version": 1,
            "tenant_id": str(tenant_id),
            "occurred_at": "2027-01-14T04:31:07.120000+00:00",
            "aggregate": {"type": "appointment", "id": "0193f6c2-7b1d-7aa0-8c11-5e2f3a4b6c7d"},
            "traceparent": None,
            "payload": {"appointment_id": "0193f6c2-7b1d-7aa0-8c11-5e2f3a4b6c7d", "note": PHONE},
        }
    )


def consumer(
    queue: LocalQueue, router: DbRouter, objects: ObjectStore, handler: RecordingHandler
) -> QueueConsumer:
    return QueueConsumer(
        name="tests.consumer", queue=QUEUE, port=queue, sessions=router, objects=objects, handler=handler
    )


@pytest.mark.parametrize(
    ("attributes", "problem"),
    [
        ({"event_type": "appointment.booked"}, "absent"),
        ({TENANT_ID_ATTRIBUTE: PHONE, "event_type": "appointment.booked"}, "invalid"),
        ({TENANT_ID_ATTRIBUTE: "", "event_type": "appointment.booked"}, "invalid"),
        ({TENANT_ID_ATTRIBUTE: str(TENANT_B), "event_type": "appointment.booked"}, "mismatch"),
    ],
)
async def test_a_message_without_a_trustworthy_tenant_is_dead_lettered_and_alerted_without_its_handler(
    queue: LocalQueue,
    router: DbRouter,
    connects: list[dict[str, Any]],
    objects: LocalObjectStore,
    clock: FakeClock,
    capsys: pytest.CaptureFixture[str],
    attributes: dict[str, str],
    problem: str,
) -> None:
    configure_logging("INFO")
    sent = await queue.send(QUEUE, OutgoingMessage(body=body(TENANT_A), attributes=attributes))
    handler = RecordingHandler()

    assert await consumer(queue, router, objects, handler).poll_once(max_messages=10, wait_seconds=0) == [
        "dead_lettered"
    ]

    assert handler.calls == []  # the handler is not called
    assert connects == []  # and the database is never reached
    [dead] = queue.dead_letters(QUEUE)
    assert dead.message_id == sent
    assert dead.attributes[DEAD_LETTER_REASON_ATTRIBUTE] == "missing_tenant"
    clock.now += VISIBILITY_S
    assert await queue.receive(QUEUE, max_messages=10, wait_seconds=0) == []  # removed from the source queue

    output = capsys.readouterr().out
    [alert] = [e for e in log_events(output) if e["event"] == "queue_message_missing_tenant"]
    assert alert["level"] == "critical"
    assert (alert["reason"], alert["problem"]) == ("missing_tenant", problem)
    assert (alert["consumer"], alert["queue"], alert["message_id"], alert["receive_count"]) == (
        "tests.consumer",
        QUEUE,
        sent,
        1,
    )
    assert "tenant_id" not in alert  # no tenant was trusted, so none is bound to the line
    assert PHONE.removeprefix("+") not in output
    assert str(TENANT_B) not in output


async def test_a_malformed_body_with_a_valid_tenant_is_retried_then_dead_lettered_on_its_last_receive(
    queue: LocalQueue,
    router: DbRouter,
    connects: list[dict[str, Any]],
    objects: LocalObjectStore,
    clock: FakeClock,
    capsys: pytest.CaptureFixture[str],
) -> None:
    configure_logging("INFO")
    attributes = {TENANT_ID_ATTRIBUTE: str(TENANT_A)}
    await queue.send(QUEUE, OutgoingMessage(body=f"not an envelope {PHONE}", attributes=attributes))
    handler = RecordingHandler()
    worker = consumer(queue, router, objects, handler)

    assert await worker.poll_once(max_messages=10, wait_seconds=0) == ["failed"]
    assert queue.dead_letters(QUEUE) == []  # poison: retried until the maximum receives (LLD 8.7)
    clock.now += VISIBILITY_S
    assert await worker.poll_once(max_messages=10, wait_seconds=0) == ["dead_lettered"]
    clock.now += VISIBILITY_S
    assert await worker.poll_once(max_messages=10, wait_seconds=0) == []
    [dead] = queue.dead_letters(QUEUE)
    assert dead.attributes[DEAD_LETTER_REASON_ATTRIBUTE] == "max_receives"
    assert dead.attributes[LAST_ERROR_CLASS_ATTRIBUTE] == "MalformedEnvelopeError"

    assert handler.calls == []
    assert connects == []
    output = capsys.readouterr().out
    failures = [e for e in log_events(output) if e["event"] == "queue_message_failed"]
    assert [(e["error_class"], e["receive_count"]) for e in failures] == [("malformed", 1), ("malformed", 2)]
    assert PHONE.removeprefix("+") not in output


def test_consumer_names_fit_the_dedupe_table_and_queue_names_the_queue_table(
    queue: LocalQueue, router: DbRouter, objects: LocalObjectStore
) -> None:
    def build(name: str, queue_name: str) -> QueueConsumer:
        return QueueConsumer(
            name=name,
            queue=queue_name,
            port=queue,
            sessions=router,
            objects=objects,
            handler=RecordingHandler(),
        )

    for name in ("", "Tests", "x" * 101, "has space"):
        with pytest.raises(ValueError, match="consumer name"):
            build(name, QUEUE)
    with pytest.raises(ValueError, match="queue name"):
        build("tests.consumer", "Events")


# --- handlers that run: the unit of work is real, its statements reach no database ---


def worker_for(
    queue: LocalQueue,
    objects: ObjectStore,
    handler: Handler,
    *,
    accepts: Container[tuple[str, int]] = EVENTS,
) -> QueueConsumer:
    return QueueConsumer(
        name="tests.consumer",
        queue=QUEUE,
        port=queue,
        sessions=offline_sessions(),
        objects=objects,
        handler=handler,
        accepts=accepts,
    )


async def drain(worker: QueueConsumer, clock: FakeClock) -> list[str]:
    """Poll until the queue gives nothing more, with every retry's wait over before the next poll."""
    outcomes: list[str] = []
    while polled := await worker.poll_once(max_messages=10, wait_seconds=0):
        outcomes += polled
        clock.now += 12 * 3600
    return outcomes


class SlotVanishedError(Exception):
    pass


async def test_ac1_a_message_that_fails_5_times_is_dead_lettered_with_tenant_type_and_last_error(
    objects: LocalObjectStore, clock: FakeClock, capsys: pytest.CaptureFixture[str]
) -> None:
    configure_logging("INFO")
    queue = LocalQueue(clock=clock)  # the queue table's settings: events, 5 receives
    row = outbox_row()
    sent = await queue.send(QUEUE, outbox_message(row))
    errors: list[Exception] = [TimeoutError(PHONE), KeyError(PHONE), OSError(PHONE), ValueError(PHONE)]
    attempts: list[UUID] = []

    async def failing(envelope: Envelope, uow: UnitOfWork) -> None:
        attempts.append(envelope.event_id)
        raise errors.pop(0) if errors else SlotVanishedError(f"slot of {PHONE} is gone")

    outcomes = await drain(worker_for(queue, objects, failing), clock)

    assert outcomes == ["failed"] * 4 + ["dead_lettered"]
    assert attempts == [row.id] * 5
    [dead] = queue.dead_letters(QUEUE)
    assert (dead.message_id, dead.body) == (sent, outbox_message(row).body)
    assert dict(dead.attributes) == {
        TENANT_ID_ATTRIBUTE: str(TENANT_A),
        EVENT_TYPE_ATTRIBUTE: "appointment.booked",
        SCHEMA_VERSION_ATTRIBUTE: "1",
        DEAD_LETTER_REASON_ATTRIBUTE: "max_receives",
        LAST_ERROR_CLASS_ATTRIBUTE: "SlotVanishedError",  # the class, never the text
    }
    output = capsys.readouterr().out
    [line] = [e for e in log_events(output) if e["event"] == "queue_message_dead_lettered"]
    assert (line["level"], line["reason"], line["last_error_class"], line["receive_count"]) == (
        "error",
        "max_receives",
        "SlotVanishedError",
        5,
    )
    assert line["tenant_id"] == str(TENANT_A)
    assert PHONE.removeprefix("+") not in output


async def test_a_message_that_succeeds_on_its_last_receive_is_handled(
    queue: LocalQueue, objects: LocalObjectStore, clock: FakeClock
) -> None:
    await queue.send(QUEUE, outbox_message(outbox_row()))
    failures = [RuntimeError("once")]

    async def fails_once(envelope: Envelope, uow: UnitOfWork) -> None:
        if failures:
            raise failures.pop()

    assert await drain(worker_for(queue, objects, fails_once), clock) == ["failed", "handled"]
    assert queue.dead_letters(QUEUE) == []


async def test_cancelling_a_handler_is_not_a_failure_even_on_the_last_receive(
    objects: LocalObjectStore, clock: FakeClock
) -> None:
    queue = LocalQueue(visibility_timeout_s=VISIBILITY_S, max_receives=1, clock=clock)
    await queue.send(QUEUE, outbox_message(outbox_row()))
    started = asyncio.Event()

    async def hangs(envelope: Envelope, uow: UnitOfWork) -> None:
        started.set()
        await asyncio.Event().wait()

    poll = asyncio.create_task(worker_for(queue, objects, hangs).poll_once())
    await asyncio.wait_for(started.wait(), timeout=5)
    poll.cancel()
    with pytest.raises(asyncio.CancelledError):
        await poll
    assert queue.dead_letters(QUEUE) == []
    clock.now += VISIBILITY_S
    assert await queue.receive(QUEUE, max_messages=1, wait_seconds=0) == []  # redrive is the backstop
    [dead] = queue.dead_letters(QUEUE)
    assert dead.attributes[DEAD_LETTER_REASON_ATTRIBUTE] == "max_receives"
    assert LAST_ERROR_CLASS_ATTRIBUTE not in dead.attributes


# --- retries back off with full jitter over min(cap, 5 s x 2^(receives - 1)) (LLD 8.7) ---


def test_the_retry_ceiling_doubles_from_5_seconds_up_to_the_queues_cap() -> None:
    assert [retry_ceiling_s(n, 900.0) for n in (1, 2, 3, 4, 8, 9, 1000)] == [5, 10, 20, 40, 640, 900, 900]
    assert retry_ceiling_s(1_000_000, 43_200.0) == 43_200


async def test_failed_messages_come_back_spread_over_their_retry_ceiling(
    objects: LocalObjectStore, clock: FakeClock
) -> None:
    queue = LocalQueue(visibility_timeout_s=43_200, clock=clock)
    for _ in range(10):
        await queue.send(QUEUE, outbox_message(outbox_row()))

    async def failing(envelope: Envelope, uow: UnitOfWork) -> None:
        raise RuntimeError("provider down")

    assert await worker_for(queue, objects, failing).poll_once() == ["failed"] * 10
    back = [len(await queue.receive(QUEUE, max_messages=10, wait_seconds=0))]
    for _ in range(10):
        clock.now += 0.5
        back.append(len(await queue.receive(QUEUE, max_messages=10, wait_seconds=0)))
    assert sum(back) == 10  # all within the first ceiling, not after the 12-hour visibility timeout
    assert max(back) < 10  # and not all in the same half second


# --- P4-S02-AC4: an unknown schema version is dead-lettered at once, never guessed at ---


def unknown_version(**changes: object) -> OutgoingMessage:
    row = outbox_row()
    row.event_version = 2
    message = outbox_message(row)
    document = json.loads(message.body)
    document.update(changes)
    return OutgoingMessage(body=json.dumps(document), attributes=message.attributes)


@pytest.mark.parametrize(
    "message",
    [
        unknown_version(),
        unknown_version(payload=[{"patient": PHONE}]),  # a shape this release cannot read
        OutgoingMessage(body=f"<v2>{PHONE}</v2>", attributes=unknown_version().attributes),
    ],
    ids=["same shape", "new payload shape", "not even JSON"],
)
async def test_ac4_an_unknown_version_goes_to_the_dead_letter_queue_on_its_first_receive(
    queue: LocalQueue,
    router: DbRouter,
    connects: list[dict[str, Any]],
    objects: LocalObjectStore,
    capsys: pytest.CaptureFixture[str],
    message: OutgoingMessage,
) -> None:
    configure_logging("INFO")
    sent = await queue.send(QUEUE, message)
    handler = RecordingHandler()

    assert await consumer(queue, router, objects, handler).poll_once() == ["dead_lettered"]

    assert handler.calls == []
    assert connects == []
    [dead] = queue.dead_letters(QUEUE)
    assert dead.message_id == sent
    assert dict(dead.attributes) == {
        **message.attributes,
        DEAD_LETTER_REASON_ATTRIBUTE: "unsupported_version",
    }
    output = capsys.readouterr().out
    [line] = [e for e in log_events(output) if e["event"] == "queue_message_dead_lettered"]
    assert (line["level"], line["reason"], line["receive_count"]) == ("error", "unsupported_version", 1)
    assert PHONE.removeprefix("+") not in output


def with_attributes(**changes: str | None) -> OutgoingMessage:
    built = outbox_message(outbox_row())
    attributes = {**built.attributes, **changes}
    return OutgoingMessage(body=built.body, attributes={k: v for k, v in attributes.items() if v is not None})


@pytest.mark.parametrize(
    "message",
    [
        with_attributes(schema_version=None),
        with_attributes(schema_version="two"),
        with_attributes(schema_version="2"),  # the body says 1
        OutgoingMessage(body=unknown_version().body, attributes=outbox_message(outbox_row()).attributes),
        with_attributes(event_type="appointment.cancelled"),
        with_attributes(event_type=None),
        with_attributes(event_type="appointment.unheard_of"),
    ],
    ids=[
        "no version",
        "not a number",
        "newer than the body's",
        "older than the body's",
        "another known type than the body's",
        "no type",
        "unknown type",
    ],
)
async def test_a_message_whose_attributes_name_no_known_schema_is_unsupported(
    queue: LocalQueue, objects: LocalObjectStore, message: OutgoingMessage
) -> None:
    handler = RecordingHandler()
    await queue.send(QUEUE, message)
    worker = worker_for(queue, objects, handler, accepts={*EVENTS, ("appointment.cancelled", 1)})
    assert await worker.poll_once() == ["dead_lettered"]
    assert handler.calls == []
    [dead] = queue.dead_letters(QUEUE)
    assert dead.attributes[DEAD_LETTER_REASON_ATTRIBUTE] == "unsupported_version"


async def test_during_a_rollout_a_consumer_accepts_the_current_and_the_previous_version(
    queue: LocalQueue, objects: LocalObjectStore
) -> None:
    versions: list[int] = []

    async def record(envelope: Envelope, uow: UnitOfWork) -> None:
        versions.append(envelope.version)

    for version in (1, 2, 3):
        row = outbox_row()
        row.event_version = version
        await queue.send(QUEUE, outbox_message(row))
    both = {(APPOINTMENT_BOOKED.type, 1), (APPOINTMENT_BOOKED.type, 2)}
    worker = worker_for(queue, objects, record, accepts=both)
    assert await worker.poll_once() == ["handled", "handled", "dead_lettered"]
    assert versions == [1, 2]


async def test_the_tenant_is_checked_before_the_version(
    queue: LocalQueue, router: DbRouter, objects: LocalObjectStore
) -> None:
    built = unknown_version()
    attributes = {**built.attributes, TENANT_ID_ATTRIBUTE: str(TENANT_B)}
    await queue.send(QUEUE, OutgoingMessage(body=built.body, attributes=attributes))
    assert await consumer(queue, router, objects, RecordingHandler()).poll_once() == ["dead_lettered"]
    [dead] = queue.dead_letters(QUEUE)
    assert dead.attributes[DEAD_LETTER_REASON_ATTRIBUTE] == "missing_tenant"


# --- P4-S02-AC5: a stored envelope is fetched, checked and handled as an inline one ---


async def publish_large(queue: LocalQueue, objects: LocalObjectStore) -> OutboxEvent:
    row = outbox_row(payload=large_payload(300))
    await QueueProducer(port=queue, objects=objects).publish(QUEUE, row, "tests.consumer")
    return row


async def test_ac5_a_300_kb_event_reaches_its_handler_whole_and_under_its_tenant(
    queue: LocalQueue, objects: LocalObjectStore
) -> None:
    row = await publish_large(queue, objects)
    seen: list[tuple[UUID, Envelope]] = []

    async def record(envelope: Envelope, uow: UnitOfWork) -> None:
        assert current_tenant().tenant_id == uow.context.tenant_id
        seen.append((uow.context.tenant_id, envelope))

    assert await worker_for(queue, objects, record).poll_once() == ["handled"]
    assert seen == [(TENANT_A, parse_envelope(outbox_message(row).body))]
    # Another queue's copy of the event may still need the object; expiry removes it, not the consumer.
    assert await objects.get(payload_key(TENANT_A, row.id), max_bytes=MAX_STORED_ENVELOPE_BYTES)


async def test_a_missing_object_is_retried_and_handled_once_it_is_there(
    objects: LocalObjectStore, clock: FakeClock
) -> None:
    queue = LocalQueue(clock=clock)
    row = await publish_large(queue, objects)
    path = objects.path(payload_key(TENANT_A, row.id))
    kept = path.read_bytes()
    path.unlink()
    handler = RecordingHandler()
    worker = worker_for(queue, objects, handler)
    assert await worker.poll_once() == ["failed"]
    path.write_bytes(kept)
    clock.now += 5
    assert await worker.poll_once() == ["handled"]
    assert len(handler.calls) == 1


async def test_a_missing_object_ends_in_the_dead_letter_queue_with_its_own_reason(
    objects: LocalObjectStore, clock: FakeClock, capsys: pytest.CaptureFixture[str]
) -> None:
    configure_logging("INFO")
    queue = LocalQueue(clock=clock)
    row = await publish_large(queue, objects)
    objects.path(payload_key(TENANT_A, row.id)).unlink()
    handler = RecordingHandler()

    assert await drain(worker_for(queue, objects, handler), clock) == ["failed"] * 4 + ["dead_lettered"]

    assert handler.calls == []
    [dead] = queue.dead_letters(QUEUE)
    assert dead.attributes[DEAD_LETTER_REASON_ATTRIBUTE] == "payload_missing"
    assert dead.attributes[LAST_ERROR_CLASS_ATTRIBUTE] == "PayloadMissingError"
    assert dead.attributes[TENANT_ID_ATTRIBUTE] == str(TENANT_A)
    failures = [e for e in log_events(capsys.readouterr().out) if e["event"] == "queue_message_failed"]
    assert [e["error_class"] for e in failures] == ["payload_missing"] * 5


async def test_an_object_a_handler_itself_misses_is_the_handlers_failure(
    objects: LocalObjectStore, clock: FakeClock
) -> None:
    queue = LocalQueue(max_receives=1, clock=clock)
    await queue.send(QUEUE, outbox_message(outbox_row()))

    async def reads_a_document(envelope: Envelope, uow: UnitOfWork) -> None:
        await objects.get(ObjectKey(TENANT_A, "documents", envelope.event_id), max_bytes=10)

    assert await worker_for(queue, objects, reads_a_document).poll_once() == ["dead_lettered"]
    [dead] = queue.dead_letters(QUEUE)
    assert dead.attributes[DEAD_LETTER_REASON_ATTRIBUTE] == "max_receives"
    assert dead.attributes[LAST_ERROR_CLASS_ATTRIBUTE] == "ObjectNotFoundError"


async def test_a_stored_envelope_of_another_tenant_never_reaches_the_handler(
    queue: LocalQueue, objects: LocalObjectStore, capsys: pytest.CaptureFixture[str]
) -> None:
    configure_logging("INFO")
    row = await publish_large(queue, objects)
    foreign = outbox_row(TENANT_B, payload={"note": PHONE})
    foreign.id = row.id
    await objects.put(payload_key(TENANT_A, row.id), outbox_message(foreign).body.encode())
    handler = RecordingHandler()

    assert await worker_for(queue, objects, handler).poll_once() == ["dead_lettered"]

    assert handler.calls == []
    [dead] = queue.dead_letters(QUEUE)
    assert dead.attributes[DEAD_LETTER_REASON_ATTRIBUTE] == "missing_tenant"
    output = capsys.readouterr().out
    [alert] = [e for e in log_events(output) if e["event"] == "queue_message_missing_tenant"]
    assert (alert["level"], alert["problem"]) == ("critical", "mismatch")
    assert str(TENANT_B) not in output
    assert PHONE.removeprefix("+") not in output


class WatchedStore(LocalObjectStore):
    """The real store, noting what was asked of it."""

    def __init__(self, root: Path) -> None:
        super().__init__(root)
        self.reads: list[str] = []

    async def get(self, key: ObjectKey, *, max_bytes: int) -> bytes:
        self.reads.append(str(key))
        return await super().get(key, max_bytes=max_bytes)


async def test_a_pointer_into_another_tenants_prefix_is_never_fetched(
    queue: LocalQueue, tmp_path: Path
) -> None:
    objects = WatchedStore(tmp_path)
    foreign = outbox_row(TENANT_B)
    await objects.put(payload_key(TENANT_B, foreign.id), outbox_message(foreign).body.encode())
    ours = outbox_row()
    ours.id = foreign.id
    pointer = json.loads(pointer_message(ours).body)
    pointer["payload_object_key"] = str(payload_key(TENANT_B, foreign.id))
    attributes = pointer_message(ours).attributes
    await queue.send(QUEUE, OutgoingMessage(body=json.dumps(pointer), attributes=attributes))

    handler = RecordingHandler()
    assert await worker_for(queue, objects, handler).poll_once() == ["dead_lettered"]

    assert (handler.calls, objects.reads) == ([], [])
    [dead] = queue.dead_letters(QUEUE)
    assert dead.attributes[DEAD_LETTER_REASON_ATTRIBUTE] == "missing_tenant"


async def test_a_stored_object_over_the_limit_is_not_handled(
    objects: LocalObjectStore, clock: FakeClock
) -> None:
    queue = LocalQueue(max_receives=1, clock=clock)
    row = await publish_large(queue, objects)
    await objects.put(payload_key(TENANT_A, row.id), b"x" * (MAX_STORED_ENVELOPE_BYTES + 1))
    handler = RecordingHandler()
    assert await worker_for(queue, objects, handler).poll_once() == ["dead_lettered"]
    assert handler.calls == []
    [dead] = queue.dead_letters(QUEUE)
    assert dead.attributes[LAST_ERROR_CLASS_ATTRIBUTE] == "ObjectTooLargeError"


async def test_no_connection_is_opened_while_a_stored_envelope_is_fetched(
    queue: LocalQueue, objects: LocalObjectStore, router: DbRouter, connects: list[dict[str, Any]]
) -> None:
    """A slow or missing object must not hold a database connection."""
    row = await publish_large(queue, objects)
    objects.path(payload_key(TENANT_A, row.id)).unlink()
    assert await consumer(queue, router, objects, RecordingHandler()).poll_once() == ["failed"]
    assert connects == []
