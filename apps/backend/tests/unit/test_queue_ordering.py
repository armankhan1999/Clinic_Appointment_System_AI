"""P4-S02-AC2: two events of one appointment are never processed out of order, different appointments run in
parallel (P4-S02-T03; backend LLD 8.3, 8.4).

The queue is `events-ordered`, whose message group is `tenant_id:appointment_id` and the handler. Several
workers poll it at once, as several worker tasks will.
"""

import asyncio
from collections import defaultdict
from pathlib import Path
from uuid import UUID, uuid7

import pytest

from clinic.shared.db import UnitOfWork
from clinic.shared.local_object_store import LocalObjectStore
from clinic.shared.messaging import consumer as consumer_module
from clinic.shared.messaging.consumer import Handler, QueueConsumer
from clinic.shared.messaging.envelope import Envelope
from clinic.shared.messaging.local_queue import LocalQueue
from clinic.shared.messaging.producer import QueueProducer
from clinic.shared.messaging.queue import LAST_ERROR_CLASS_ATTRIBUTE

from .messaging_doubles import TENANT_A, TENANT_B, FakeClock, offline_sessions, outbox_row

QUEUE = "events-ordered"


@pytest.fixture
def clock() -> FakeClock:
    return FakeClock()


@pytest.fixture
def queue(clock: FakeClock) -> LocalQueue:
    return LocalQueue(clock=clock)


@pytest.fixture
def objects(tmp_path: Path) -> LocalObjectStore:
    return LocalObjectStore(tmp_path)


def worker_for(queue: LocalQueue, objects: LocalObjectStore, handler: Handler) -> QueueConsumer:
    return QueueConsumer(
        name="tests.ordered",
        queue=QUEUE,
        port=queue,
        sessions=offline_sessions(),
        objects=objects,
        handler=handler,
    )


async def publish(
    queue: LocalQueue, objects: LocalObjectStore, appointment: UUID, count: int, tenant_id: UUID = TENANT_A
) -> list[UUID]:
    producer = QueueProducer(port=queue, objects=objects)
    rows = [outbox_row(tenant_id, appointment=appointment) for _ in range(count)]
    for row in rows:
        await producer.publish(QUEUE, row, "tests.ordered")
    return [row.id for row in rows]


async def test_ac2_one_appointments_events_run_in_order_through_failures_and_retries(
    queue: LocalQueue, objects: LocalObjectStore, clock: FakeClock
) -> None:
    """Four workers poll at once; the first event of each appointment fails twice, the third one once."""
    expected = {
        appointment: await publish(queue, objects, appointment, 4) for appointment in (uuid7(), uuid7())
    }
    failures = {
        event_id: n for events in expected.values() for event_id, n in ((events[0], 2), (events[2], 1))
    }
    running: dict[UUID, int] = defaultdict(int)
    overlaps: list[UUID] = []
    attempts: dict[UUID, list[UUID]] = defaultdict(list)
    done: dict[UUID, list[UUID]] = defaultdict(list)

    async def handler(envelope: Envelope, uow: UnitOfWork) -> None:
        appointment = envelope.aggregate_id
        running[appointment] += 1
        if running[appointment] > 1:
            overlaps.append(envelope.event_id)
        attempts[appointment].append(envelope.event_id)
        try:
            await asyncio.sleep(0)
            if failures.get(envelope.event_id, 0):
                failures[envelope.event_id] -= 1
                raise RuntimeError("provider down")
            done[appointment].append(envelope.event_id)
        finally:
            running[appointment] -= 1

    worker = worker_for(queue, objects, handler)
    outcomes: list[str] = []
    for _ in range(40):
        polls = await asyncio.gather(*(worker.poll_once() for _ in range(4)))
        outcomes += [outcome for poll in polls for outcome in poll]
        clock.now += 10

    assert overlaps == []
    assert dict(done) == expected
    for appointment, (first, second, third, fourth) in expected.items():
        assert attempts[appointment] == [first, first, first, second, third, third, fourth]
    assert outcomes.count("failed") == 6
    assert queue.dead_letters(QUEUE) == []


async def test_ac2_different_appointments_run_at_the_same_time(
    queue: LocalQueue, objects: LocalObjectStore
) -> None:
    first, second = uuid7(), uuid7()
    await publish(queue, objects, first, 2)
    await publish(queue, objects, second, 1)
    both_running = asyncio.Barrier(2)
    started: list[UUID] = []

    async def meets_the_other(envelope: Envelope, uow: UnitOfWork) -> None:
        started.append(envelope.aggregate_id)
        await both_running.wait()  # passes only while the other appointment's handler is running too

    worker = worker_for(queue, objects, meets_the_other)
    polls = await asyncio.wait_for(asyncio.gather(worker.poll_once(), worker.poll_once()), timeout=5)
    assert list(polls) == [["handled"], ["handled"]]
    assert sorted(started) == sorted([first, second])


async def test_one_appointments_failure_does_not_hold_up_another(
    objects: LocalObjectStore, clock: FakeClock
) -> None:
    queue = LocalQueue(clock=clock)
    failing, healthy = uuid7(), uuid7()
    await publish(queue, objects, failing, 2)
    ids = await publish(queue, objects, healthy, 3)
    done: list[UUID] = []

    async def handler(envelope: Envelope, uow: UnitOfWork) -> None:
        if envelope.aggregate_id == failing:
            raise RuntimeError("provider down")
        done.append(envelope.event_id)

    worker = worker_for(queue, objects, handler)
    # The clock stands still, so the failed event is still waiting for its retry.
    outcomes = [outcome for _ in range(4) for outcome in await worker.poll_once()]
    assert outcomes == ["failed", "handled", "handled", "handled"]
    assert done == ids


async def test_the_same_appointment_id_in_two_tenants_is_two_groups(
    queue: LocalQueue, objects: LocalObjectStore
) -> None:
    appointment = uuid7()
    await publish(queue, objects, appointment, 1, TENANT_A)
    await publish(queue, objects, appointment, 1, TENANT_B)
    both_running = asyncio.Barrier(2)
    tenants: list[UUID] = []

    async def handler(envelope: Envelope, uow: UnitOfWork) -> None:
        tenants.append(uow.context.tenant_id)
        await both_running.wait()

    worker = worker_for(queue, objects, handler)
    await asyncio.wait_for(asyncio.gather(worker.poll_once(), worker.poll_once()), timeout=5)
    assert sorted(tenants) == [TENANT_A, TENANT_B]


async def test_the_event_behind_a_poison_one_waits_for_it_and_keeps_all_its_own_retries(
    queue: LocalQueue, objects: LocalObjectStore, clock: FakeClock
) -> None:
    poison, following = await publish(queue, objects, uuid7(), 2)
    attempts: list[UUID] = []

    async def handler(envelope: Envelope, uow: UnitOfWork) -> None:
        attempts.append(envelope.event_id)
        if envelope.event_id == poison or attempts.count(following) < 5:
            raise RuntimeError("provider down")

    worker = worker_for(queue, objects, handler)
    outcomes: list[str] = []
    for _ in range(10):
        outcomes += await worker.poll_once()
        clock.now += 900
    assert attempts == [poison] * 5 + [following] * 5
    assert outcomes == ["failed"] * 4 + ["dead_lettered"] + ["failed"] * 4 + ["handled"]


async def test_a_handler_slower_than_the_visibility_timeout_is_stopped_before_its_event_is_redelivered(
    objects: LocalObjectStore, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Otherwise a second worker could finish the event and start the next while the first still ran."""
    monkeypatch.setattr(consumer_module, "FIFO_MARGIN_S", 59.9)  # of the queue's 60 s: 0.1 s to handle it
    queue = LocalQueue(max_receives=1)
    await publish(queue, objects, uuid7(), 1)
    cancelled: list[UUID] = []

    async def too_slow(envelope: Envelope, uow: UnitOfWork) -> None:
        try:
            await asyncio.sleep(30)
        except asyncio.CancelledError:
            cancelled.append(envelope.event_id)
            raise

    worker = worker_for(queue, objects, too_slow)
    assert await asyncio.wait_for(worker.poll_once(), timeout=5) == ["dead_lettered"]
    assert len(cancelled) == 1
    [dead] = queue.dead_letters(QUEUE)
    assert dead.attributes[LAST_ERROR_CLASS_ATTRIBUTE] == "TimeoutError"
