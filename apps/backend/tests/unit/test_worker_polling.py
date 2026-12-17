"""P4-S03-T01: the worker's poll loops, their behaviour in an outage and on SIGTERM (P4-S03-AC3; backend LLD
6.8, 8.4).

On SIGTERM the worker stops polling at once, lets a running handler finish inside the 30 s grace period and
gives the message of one that cannot back to its queue, then exits 0. While the database does not answer it
receives nothing, so an outage uses up no receives and dead-letters nothing. A queue that cannot be polled is
retried with backoff, logged once per change and reported on the health port.

The queue is `LocalQueue` behind its port, the consumers are the real `QueueConsumer` with real units of work
whose statements reach no database, and SIGTERM is raised against the real handlers (test_lifecycle.py).
"""

import asyncio
import signal
import time
from collections.abc import AsyncIterator, Callable
from contextlib import asynccontextmanager
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any, Final
from uuid import UUID, uuid7

import pytest

from clinic.entrypoints import polling
from clinic.entrypoints.lifecycle import GRACEFUL_SHUTDOWN_SECONDS
from clinic.entrypoints.polling import QueuePolls
from clinic.entrypoints.relaying import RelayLoop
from clinic.entrypoints.worker import serve
from clinic.shared.db import UnitOfWork
from clinic.shared.local_object_store import LocalObjectStore
from clinic.shared.messaging import backoff
from clinic.shared.messaging.consumer import Handler, QueueConsumer
from clinic.shared.messaging.envelope import Envelope, outbox_message
from clinic.shared.messaging.local_queue import LocalQueue
from clinic.shared.messaging.queue import DeadLetterReason, OutgoingMessage, ReceivedMessage

from .messaging_doubles import (
    TENANT_A,
    FakeClock,
    NothingDue,
    OfflineSession,
    log_events,
    offline_sessions,
    outbox_row,
)
from .test_lifecycle import free_port, http, json_logs, readiness_until, signal_guard, wait_until_serving

__all__ = ["json_logs", "signal_guard"]  # autouse fixtures: JSON logs, and no stray signal ends pytest

STANDARD: Final = "events"
FIFO: Final = "events-ordered"
PHONE: Final = "+12025550150"  # synthetic (NANPA fictional range): must never reach a log line


class PortSpy:
    """`LocalQueue` behind its port, with the calls recorded and failures a real queue can give."""

    def __init__(self, queue: LocalQueue) -> None:
        self.queue = queue
        self.receives = 0
        self.receiving = 0
        self.visibility: list[tuple[str, float]] = []
        self.fail_receive: Callable[[], BaseException | None] = lambda: None
        self.fail_delete: Callable[[], BaseException | None] = lambda: None
        self.fail_visibility: Callable[[], BaseException | None] = lambda: None
        self.after_receive: Callable[[], None] | None = None

    async def send(self, queue: str, message: OutgoingMessage) -> str:
        return await self.queue.send(queue, message)

    async def receive(self, queue: str, *, max_messages: int, wait_seconds: float) -> list[ReceivedMessage]:
        self.receives += 1
        if failure := self.fail_receive():
            raise failure
        self.receiving += 1
        try:
            messages = await self.queue.receive(queue, max_messages=max_messages, wait_seconds=wait_seconds)
        finally:
            self.receiving -= 1
        if messages and self.after_receive is not None:
            self.after_receive()
            await asyncio.sleep(0)  # the loop runs what that scheduled; the message is already taken
        return messages

    async def delete(self, queue: str, receipt: str) -> None:
        if failure := self.fail_delete():
            raise failure
        await self.queue.delete(queue, receipt)

    async def change_visibility(self, queue: str, receipt: str, seconds: float) -> None:
        if failure := self.fail_visibility():
            raise failure
        self.visibility.append((receipt, seconds))
        await self.queue.change_visibility(queue, receipt, seconds)

    async def dead_letter(
        self,
        queue: str,
        message: ReceivedMessage,
        *,
        reason: DeadLetterReason,
        error: type[BaseException] | None = None,
    ) -> None:
        await self.queue.dead_letter(queue, message, reason=reason, error=error)


class Database:
    """The readiness probe of a database that can go down and come back."""

    def __init__(self) -> None:
        self.up = True
        self.asked = 0

    async def __call__(self) -> bool:
        self.asked += 1
        if not self.up:
            raise ConnectionError(f"could not connect to 10.0.0.5 for {PHONE}")
        return True


class HandlerRun:
    """A handler that runs until it is released, and what became of each of its runs."""

    def __init__(self) -> None:
        self.started: list[UUID] = []
        self.finished: list[UUID] = []
        self.cancelled: list[UUID] = []
        self.running = 0
        self.most_at_once = 0
        self.changed = asyncio.Event()
        self.release = asyncio.Event()

    async def __call__(self, envelope: Envelope, uow: UnitOfWork) -> None:
        appointment = envelope.aggregate_id
        self.started.append(appointment)
        self.running += 1
        self.most_at_once = max(self.most_at_once, self.running)
        self.changed.set()
        try:
            await self.release.wait()
            self.finished.append(appointment)
        except asyncio.CancelledError:
            self.cancelled.append(appointment)
            raise
        finally:
            self.running -= 1
            self.changed.set()


@pytest.fixture
def local() -> LocalQueue:
    return LocalQueue()


@pytest.fixture
def port(local: LocalQueue) -> PortSpy:
    return PortSpy(local)


@pytest.fixture
def database() -> Database:
    return Database()


@pytest.fixture
def build(port: PortSpy, tmp_path: Path) -> Callable[[str, Handler], QueueConsumer]:
    def consumer(queue: str, handler: Handler) -> QueueConsumer:
        return QueueConsumer(
            name=f"tests.{queue.replace('-', '_')}",
            queue=queue,
            port=port,
            sessions=offline_sessions(),
            objects=LocalObjectStore(tmp_path),
            handler=handler,
        )

    return consumer


async def until(condition: Callable[[], bool], within: float = 5.0) -> None:
    deadline = time.monotonic() + within
    while not condition():
        if time.monotonic() > deadline:
            pytest.fail("the expected state was never reached")
        await asyncio.sleep(0.005)


class Running:
    def __init__(self, task: asyncio.Task[int], health_port: int) -> None:
        self.task = task
        self.port = health_port

    async def sigterm(self, within: float = 5.0) -> int:
        signal.raise_signal(signal.SIGTERM)
        return await asyncio.wait_for(self.task, within)


@asynccontextmanager
async def worker(polls: QueuePolls) -> AsyncIterator[Running]:
    """The worker as its process runs it: the health port, the poll loops and SIGTERM."""
    health_port = free_port()
    task = asyncio.create_task(serve(polls, RelayLoop(NothingDue()), port=health_port))
    try:
        await asyncio.sleep(0)  # the port is bound: Windows takes 2 s to refuse a connection to a closed one
        await wait_until_serving(health_port)
        yield Running(task, health_port)
    finally:
        if not task.done():
            task.cancel()
            await asyncio.wait({task})


async def publish(local: LocalQueue, queue: str, *appointments: UUID) -> None:
    for appointment in appointments:
        await local.send(queue, outbox_message(outbox_row(TENANT_A, appointment=appointment)))


async def visible(local: LocalQueue, queue: str) -> list[ReceivedMessage]:
    return await local.receive(queue, max_messages=1, wait_seconds=0)


# --- bounded concurrency ---


async def test_one_fifo_queue_is_polled_several_times_at_once_up_to_the_concurrency(
    build: Callable[[str, Handler], QueueConsumer], local: LocalQueue, port: PortSpy, database: Database
) -> None:
    """A FIFO queue gives one message per receive, so several groups need several receives at once."""
    run = HandlerRun()
    await publish(local, FIFO, *(uuid7() for _ in range(8)))
    polls = QueuePolls([build(FIFO, run)], concurrency=3, wait_seconds=20, database=database)
    async with worker(polls) as process:
        await until(lambda: run.running == 3)
        await asyncio.sleep(0.05)
        assert (run.most_at_once, port.receives) == (3, 3)  # nothing is received that could not start
        run.release.set()
        await until(lambda: len(run.finished) == 8)
        assert await process.sigterm() == 0
    assert run.most_at_once == 3


async def test_a_standard_queue_is_received_one_message_per_free_loop(
    build: Callable[[str, Handler], QueueConsumer], local: LocalQueue, port: PortSpy, database: Database
) -> None:
    """The tenth message of a batch would wait for nine handlers while its visibility ran out."""
    run = HandlerRun()
    await publish(local, STANDARD, *(uuid7() for _ in range(5)))
    polls = QueuePolls([build(STANDARD, run)], concurrency=2, wait_seconds=20, database=database)
    async with worker(polls) as process:
        await until(lambda: run.running == 2)
        waiting = [await visible(local, STANDARD) for _ in range(3)]
        assert [len(messages) for messages in waiting] == [1, 1, 1]  # still on the queue for other workers
        run.release.set()
        assert await process.sigterm() == 0


async def test_the_concurrency_is_shared_among_the_queues_so_a_busy_one_never_stops_another(
    build: Callable[[str, Handler], QueueConsumer], local: LocalQueue, database: Database
) -> None:
    busy, quiet = HandlerRun(), HandlerRun()
    await publish(local, STANDARD, *(uuid7() for _ in range(10)))
    polls = QueuePolls(
        [build(STANDARD, busy), build(FIFO, quiet)], concurrency=5, wait_seconds=20, database=database
    )
    async with worker(polls) as process:
        await until(lambda: busy.running == 3)
        await publish(local, FIFO, *(uuid7() for _ in range(4)))
        await until(lambda: quiet.running == 2)
        await asyncio.sleep(0.05)
        assert (busy.most_at_once, quiet.most_at_once) == (3, 2)
        busy.release.set()
        quiet.release.set()
        assert await process.sigterm() == 0


def test_a_concurrency_below_the_number_of_queues_is_refused(
    build: Callable[[str, Handler], QueueConsumer], database: Database
) -> None:
    run = HandlerRun()
    with pytest.raises(ValueError, match="at least one"):
        QueuePolls([build(STANDARD, run), build(FIFO, run)], concurrency=1, wait_seconds=1, database=database)


# --- SIGTERM ---


async def test_an_idle_worker_stops_at_once_on_sigterm_and_leaves_the_queue_alone(
    build: Callable[[str, Handler], QueueConsumer],
    local: LocalQueue,
    port: PortSpy,
    database: Database,
    capsys: pytest.CaptureFixture[str],
) -> None:
    run = HandlerRun()
    polls = QueuePolls([build(STANDARD, run)], concurrency=4, wait_seconds=20, database=database)
    async with worker(polls) as process:
        await until(lambda: port.receiving == 4)
        started = time.monotonic()
        signal.raise_signal(signal.SIGTERM)
        await until(lambda: port.receiving == 0)  # not the 20 s of the long poll
        await publish(local, STANDARD, uuid7())
        assert await asyncio.wait_for(process.task, 5.0) == 0
        assert time.monotonic() - started < 2.0
    [message] = await visible(local, STANDARD)
    assert (run.started, message.receive_count, port.receives) == ([], 1, 4)
    events = [e["event"] for e in log_events(capsys.readouterr().out)]
    assert events[-1] == "process_stopped"
    assert "shutdown_incomplete" not in events


@pytest.mark.parametrize("queue", [STANDARD, FIFO])
async def test_ac3_a_running_message_finishes_after_sigterm_and_nothing_new_is_taken(
    queue: str,
    build: Callable[[str, Handler], QueueConsumer],
    local: LocalQueue,
    port: PortSpy,
    database: Database,
) -> None:
    run = HandlerRun()
    first, second = uuid7(), uuid7()
    await publish(local, queue, first)
    polls = QueuePolls([build(queue, run)], concurrency=2, wait_seconds=20, database=database)
    async with worker(polls) as process:
        await until(lambda: run.running == 1 and port.receiving == 1)
        signal.raise_signal(signal.SIGTERM)
        draining = await readiness_until(process.port, lambda r: r.json()["status"] == "draining")
        assert draining.status_code == 503
        await publish(local, queue, second)
        await asyncio.sleep(0.05)
        assert not process.task.done()  # it waits for the handler
        run.release.set()
        assert await asyncio.wait_for(process.task, 5.0) == 0
    assert (run.started, run.finished, run.cancelled) == ([first], [first], [])
    [left] = await visible(local, queue)
    assert left.receive_count == 1  # the second message was never received
    assert await visible(local, queue) == []  # and the first one is deleted
    assert local.dead_letters(queue) == []


@pytest.mark.parametrize("queue", [STANDARD, FIFO])
async def test_ac3_a_message_that_cannot_finish_goes_back_to_its_queue_at_once(
    queue: str,
    build: Callable[[str, Handler], QueueConsumer],
    local: LocalQueue,
    database: Database,
    capsys: pytest.CaptureFixture[str],
) -> None:
    """Its handler is stopped and rolled back first, so the worker that gets it next never runs beside it."""
    order: list[str] = []
    appointment = uuid7()

    async def endless(envelope: Envelope, uow: UnitOfWork) -> None:
        order.append("started")
        try:
            await asyncio.Event().wait()
        finally:
            await asyncio.sleep(0.05)  # what is left to do before the transaction rolls back
            order.append("stopped")

    await publish(local, queue, appointment)
    polls = QueuePolls(
        [build(queue, endless)], concurrency=2, wait_seconds=20, database=database, finish_seconds=0.3
    )
    async with worker(polls) as process:
        await until(lambda: order == ["started"])
        signal.raise_signal(signal.SIGTERM)
        again = await local.receive(queue, max_messages=1, wait_seconds=5)  # another worker's long poll
        assert order == ["started", "stopped"]
        assert await asyncio.wait_for(process.task, 5.0) == 0
    assert [(m.receive_count, m.last_receive) for m in again] == [(2, False)]
    assert local.dead_letters(queue) == []
    events = log_events(capsys.readouterr().out)
    [returned] = [e for e in events if e["event"] == "queue_message_returned"]
    assert (returned["queue"], returned["message_id"], returned["receive_count"]) == (
        queue,
        again[0].message_id,
        1,
    )
    names = {e["event"] for e in events}
    assert not names & {"queue_message_failed", "queue_message_dead_lettered", "shutdown_incomplete"}


async def test_a_returned_fifo_message_is_still_the_first_of_its_group(
    build: Callable[[str, Handler], QueueConsumer], local: LocalQueue, database: Database
) -> None:
    appointment = uuid7()
    rows = [outbox_row(TENANT_A, appointment=appointment) for _ in range(2)]
    for row in rows:
        await local.send(FIFO, outbox_message(row))
    run = HandlerRun()
    polls = QueuePolls(
        [build(FIFO, run)], concurrency=3, wait_seconds=20, database=database, finish_seconds=0.1
    )
    async with worker(polls) as process:
        await until(lambda: run.running == 1)
        assert await process.sigterm() == 0
    [again] = await visible(local, FIFO)
    assert (str(rows[0].id) in again.body, again.receive_count) == (True, 2)
    assert await visible(local, FIFO) == []  # the second one waits behind it


async def test_a_message_is_hidden_from_other_workers_while_its_handler_finishes(
    build: Callable[[str, Handler], QueueConsumer], port: PortSpy, database: Database
) -> None:
    """Its visibility may be about to run out when SIGTERM comes; the extension covers the grace period."""
    local = port.queue = LocalQueue(visibility_timeout_s=0.3)
    run = HandlerRun()
    await publish(local, STANDARD, uuid7())
    polls = QueuePolls([build(STANDARD, run)], concurrency=1, wait_seconds=20, database=database)
    async with worker(polls) as process:
        await until(lambda: run.running == 1)
        signal.raise_signal(signal.SIGTERM)
        await until(lambda: len(port.visibility) == 1)
        await asyncio.sleep(0.4)
        assert await visible(local, STANDARD) == []
        run.release.set()
        assert await asyncio.wait_for(process.task, 5.0) == 0
    assert [seconds for _, seconds in port.visibility] == [GRACEFUL_SHUTDOWN_SECONDS]


async def test_handlers_get_25_of_the_30_seconds_and_the_rest_is_for_returning_messages() -> None:
    assert polling.FINISH_SECONDS == 25.0
    assert polling.FINISH_SECONDS + polling.RETURN_SECONDS == GRACEFUL_SHUTDOWN_SECONDS


async def test_a_message_received_as_the_shutdown_starts_goes_back_without_its_handler(
    build: Callable[[str, Handler], QueueConsumer], local: LocalQueue, port: PortSpy, database: Database
) -> None:
    run = HandlerRun()
    port.after_receive = lambda: signal.raise_signal(signal.SIGTERM)
    polls = QueuePolls([build(STANDARD, run)], concurrency=1, wait_seconds=20, database=database)
    async with worker(polls) as process:
        await publish(local, STANDARD, uuid7())
        assert await asyncio.wait_for(process.task, 5.0) == 0
    [again] = await visible(local, STANDARD)
    assert (run.started, again.receive_count) == ([], 2)


async def test_a_queue_that_is_down_at_shutdown_does_not_stop_a_clean_exit(
    build: Callable[[str, Handler], QueueConsumer],
    local: LocalQueue,
    port: PortSpy,
    database: Database,
    capsys: pytest.CaptureFixture[str],
) -> None:
    """The message comes back by itself when its visibility timeout ends."""
    run = HandlerRun()
    await publish(local, STANDARD, uuid7())
    polls = QueuePolls(
        [build(STANDARD, run)], concurrency=1, wait_seconds=20, database=database, finish_seconds=0.1
    )
    async with worker(polls) as process:
        await until(lambda: run.running == 1)
        port.fail_visibility = lambda: ConnectionError(f"queue unreachable for {PHONE}")
        assert await process.sigterm() == 0
    output = capsys.readouterr().out
    [failed] = [e for e in log_events(output) if e["event"] == "queue_message_not_returned"]
    assert (failed["queue"], failed["error"]) == (STANDARD, "ConnectionError")
    assert PHONE not in output


@pytest.mark.parametrize("down", ["queue", "database"])
async def test_a_worker_backing_off_or_waiting_for_the_database_stops_at_once(
    down: str, build: Callable[[str, Handler], QueueConsumer], port: PortSpy, database: Database
) -> None:
    port.fail_receive = lambda: ConnectionError() if down == "queue" else None
    database.up = down != "database"
    polls = QueuePolls([build(STANDARD, HandlerRun())], concurrency=2, wait_seconds=20, database=database)
    async with worker(polls) as process:
        await until(lambda: not polls.receiving)
        started = time.monotonic()
        assert await process.sigterm() == 0
        assert time.monotonic() - started < 2.0


# --- the queue is down ---


@pytest.mark.parametrize("error", [ConnectionError, TimeoutError])
async def test_a_queue_that_cannot_be_polled_is_retried_with_backoff_logged_once_and_reported(
    error: type[Exception],
    monkeypatch: pytest.MonkeyPatch,
    build: Callable[[str, Handler], QueueConsumer],
    local: LocalQueue,
    port: PortSpy,
    database: Database,
    capsys: pytest.CaptureFixture[str],
) -> None:
    monkeypatch.setattr(backoff, "RETRY_BASE_S", 0.02)
    run = HandlerRun()
    run.release.set()
    port.fail_receive = lambda: error(f"could not reach the queue for {PHONE}")
    polls = QueuePolls([build(STANDARD, run)], concurrency=2, wait_seconds=20, database=database)
    async with worker(polls) as process:
        await until(lambda: port.receives >= 4)
        async with http(process.port) as client:
            live, ready = await client.get("/healthz"), await client.get("/readyz")
        assert live.status_code == 200  # an outage is no reason to restart the container
        answer = ready.json()
        assert (ready.status_code, answer["status"]) == (503, "unavailable")
        assert answer["queues"] == {STANDARD: {"state": "failing", "last_successful_poll": None}}
        assert answer["outbox_relay"]["state"] == "publishing"  # the relay has its own state and goes on
        await asyncio.sleep(0.4)
        # 2 loops, waits of at least 10, 20, 40, 80, 160 and 320 ms: at most 7 receives each
        assert port.receives <= 14
        port.fail_receive = lambda: None
        await publish(local, STANDARD, uuid7())
        await until(lambda: len(run.finished) == 1)
        recovered = await readiness_until(process.port, lambda r: r.status_code == 200)
        assert recovered.json()["queues"][STANDARD]["state"] == "polling"
        assert await process.sigterm() == 0
    output = capsys.readouterr().out
    changes = [e for e in log_events(output) if e["event"].startswith("queue_poll_")]
    assert [(e["event"], e["level"], e["queue"]) for e in changes] == [
        ("queue_poll_failing", "error", STANDARD),
        ("queue_poll_recovered", "info", STANDARD),
    ]
    assert changes[0]["error"] == error.__name__
    assert PHONE not in output


def test_the_wait_after_failed_polls_doubles_up_to_30_seconds_and_is_never_short() -> None:
    for failures, ceiling in ((1, 1.0), (2, 2.0), (5, 16.0), (6, 30.0), (500, 30.0)):
        waits = [backoff.retry_delay(failures) for _ in range(200)]
        assert ceiling / 2 <= min(waits) < max(waits) <= ceiling


async def test_one_queue_that_fails_does_not_stop_the_others(
    build: Callable[[str, Handler], QueueConsumer],
    local: LocalQueue,
    database: Database,
    tmp_path: Path,
) -> None:
    broken = PortSpy(local)
    broken.fail_receive = lambda: ConnectionError()
    run = HandlerRun()
    run.release.set()
    failing = QueueConsumer(
        name="tests.broken",
        queue=FIFO,
        port=broken,
        sessions=offline_sessions(),
        objects=LocalObjectStore(tmp_path),
        handler=run,
    )
    polls = QueuePolls([failing, build(STANDARD, run)], concurrency=2, wait_seconds=20, database=database)
    async with worker(polls) as process:
        await publish(local, STANDARD, uuid7(), uuid7())
        await until(lambda: len(run.finished) == 2)
        report = (await readiness_until(process.port, lambda r: r.status_code == 503)).json()["queues"]
        assert {queue: state["state"] for queue, state in report.items()} == {
            FIFO: "failing",
            STANDARD: "polling",
        }
        assert await process.sigterm() == 0


async def test_a_message_that_cannot_be_deleted_is_a_failing_poll_not_the_end_of_the_worker(
    monkeypatch: pytest.MonkeyPatch,
    build: Callable[[str, Handler], QueueConsumer],
    local: LocalQueue,
    port: PortSpy,
    database: Database,
    capsys: pytest.CaptureFixture[str],
) -> None:
    monkeypatch.setattr(backoff, "RETRY_BASE_S", 0.01)
    run = HandlerRun()
    run.release.set()
    failures = [TimeoutError("read timed out"), ConnectionError("reset")]
    port.fail_delete = lambda: failures.pop() if failures else None
    await publish(local, STANDARD, uuid7(), uuid7(), uuid7())
    polls = QueuePolls([build(STANDARD, run)], concurrency=1, wait_seconds=20, database=database)
    async with worker(polls) as process:
        await until(lambda: len(run.finished) == 3)
        assert await process.sigterm() == 0
    changes = [
        e["event"] for e in log_events(capsys.readouterr().out) if e["event"].startswith("queue_poll_")
    ]
    assert changes == ["queue_poll_failing", "queue_poll_recovered"]


# --- the database is down ---


class DatabaseDownError(OSError):
    pass


async def test_nothing_is_received_while_the_database_does_not_answer(
    monkeypatch: pytest.MonkeyPatch,
    build: Callable[[str, Handler], QueueConsumer],
    local: LocalQueue,
    port: PortSpy,
    database: Database,
    capsys: pytest.CaptureFixture[str],
) -> None:
    monkeypatch.setattr(polling, "DATABASE_RECHECK_S", 0.02)
    database.up = False
    run = HandlerRun()
    run.release.set()
    await publish(local, STANDARD, uuid7())
    polls = QueuePolls([build(STANDARD, run)], concurrency=3, wait_seconds=20, database=database)
    async with worker(polls) as process:
        await until(lambda: database.asked >= 4)
        ready = await readiness_until(process.port, lambda r: r.status_code == 503)
        assert ready.json()["queues"][STANDARD]["state"] == "paused"
        assert port.receives == 0
        database.up = True
        await until(lambda: len(run.finished) == 1)
        assert await process.sigterm() == 0
    output = capsys.readouterr().out
    changes = [e for e in log_events(output) if e["event"].startswith("worker_receiving_")]
    assert [(e["event"], e["level"]) for e in changes] == [
        ("worker_receiving_paused", "error"),
        ("worker_receiving_resumed", "info"),
    ]
    assert (changes[0]["reason"], changes[0]["error"]) == ("database_unreachable", "ConnectionError")
    assert PHONE not in output
    assert "10.0.0.5" not in output


async def test_an_outage_longer_than_every_retry_dead_letters_nothing(
    monkeypatch: pytest.MonkeyPatch,
    build: Callable[[str, Handler], QueueConsumer],
    port: PortSpy,
    database: Database,
) -> None:
    """Five receives span about 75 s. Each message in hand when the database goes loses one of them, no more,
    even though other loops are in the middle of a long poll at that moment."""
    monkeypatch.setattr(polling, "DATABASE_RECHECK_S", 0.02)
    clock = FakeClock()
    local = port.queue = LocalQueue(clock=clock)
    handled: list[UUID] = []

    async def handler(envelope: Envelope, uow: UnitOfWork) -> None:
        if not database.up:
            raise DatabaseDownError
        handled.append(envelope.aggregate_id)

    polls = QueuePolls([build(STANDARD, handler)], concurrency=4, wait_seconds=20, database=database)
    async with worker(polls) as process:
        await until(lambda: port.receiving == 4)
        database.up = False
        appointments = [uuid7(), uuid7()]
        await publish(local, STANDARD, *appointments)
        await until(lambda: port.receiving == 0)
        received = port.receives
        for _ in range(20):  # ten minutes of outage: every retry of every message becomes due
            clock.now += 30
            await asyncio.sleep(0.01)
        assert (port.receives, local.dead_letters(STANDARD)) == (received, [])
        assert received <= 4 + len(appointments)
        database.up = True
        await until(lambda: sorted(handled) == sorted(appointments))
        assert await process.sigterm() == 0
    assert local.dead_letters(STANDARD) == []


async def test_a_handler_that_fails_on_its_own_does_not_pause_the_worker(
    build: Callable[[str, Handler], QueueConsumer],
    local: LocalQueue,
    database: Database,
    capsys: pytest.CaptureFixture[str],
) -> None:
    """A slow provider raises TimeoutError, as an unreachable database does, so the database is asked."""
    calls: list[UUID] = []

    async def handler(envelope: Envelope, uow: UnitOfWork) -> None:
        calls.append(envelope.aggregate_id)
        if len(calls) == 1:
            raise TimeoutError

    polls = QueuePolls([build(STANDARD, handler)], concurrency=1, wait_seconds=20, database=database)
    async with worker(polls) as process:
        before = database.asked
        await publish(local, STANDARD, uuid7(), uuid7())
        await until(lambda: len(calls) >= 2)
        assert database.asked > before
        assert await process.sigterm() == 0
    assert "worker_receiving_paused" not in capsys.readouterr().out


async def test_a_duplicate_is_acknowledged_without_its_handler_and_is_no_sign_of_an_outage(
    monkeypatch: pytest.MonkeyPatch,
    build: Callable[[str, Handler], QueueConsumer],
    local: LocalQueue,
    database: Database,
    capsys: pytest.CaptureFixture[str],
) -> None:
    monkeypatch.setattr(OfflineSession, "seen_before", True)
    run = HandlerRun()
    polls = QueuePolls([build(FIFO, run)], concurrency=1, wait_seconds=20, database=database)
    seen: list[str] = []

    def duplicates() -> int:
        seen.append(capsys.readouterr().out)
        return "".join(seen).count("queue_message_duplicate")

    async with worker(polls) as process:
        await until(lambda: database.asked > 0)
        await publish(local, FIFO, uuid7(), uuid7())
        await until(lambda: duplicates() == 2)
        asked = database.asked
        await publish(local, FIFO, uuid7())
        await until(lambda: duplicates() == 3)
        assert database.asked == asked
        assert await process.sigterm() == 0
    assert run.started == []
    assert await visible(local, FIFO) == []


async def test_a_database_that_hangs_counts_as_down(
    monkeypatch: pytest.MonkeyPatch,
    build: Callable[[str, Handler], QueueConsumer],
    port: PortSpy,
    database: Database,
    capsys: pytest.CaptureFixture[str],
) -> None:
    monkeypatch.setattr("clinic.shared.health.READINESS_TIMEOUT_S", 0.05)

    async def hangs() -> bool:
        await asyncio.Event().wait()
        return True

    polls = QueuePolls([build(STANDARD, HandlerRun())], concurrency=2, wait_seconds=20, database=hangs)
    async with worker(polls) as process:
        await until(lambda: not polls.receiving)
        assert await process.sigterm() == 0
    assert port.receives == 0
    [paused] = [e for e in log_events(capsys.readouterr().out) if e["event"] == "worker_receiving_paused"]
    assert paused["error"] == "TimeoutError"


# --- the health report ---


async def test_the_health_port_reports_the_last_successful_poll_of_each_queue(
    build: Callable[[str, Handler], QueueConsumer], port: PortSpy, database: Database
) -> None:
    polls = QueuePolls(
        [build(STANDARD, HandlerRun()), build(FIFO, HandlerRun())],
        concurrency=2,
        wait_seconds=0.05,
        database=database,
    )
    assert polls.report() == {
        "queues": {queue: {"state": "starting", "last_successful_poll": None} for queue in (STANDARD, FIFO)}
    }
    async with worker(polls) as process:
        await until(lambda: port.receives >= 6)
        ready = await readiness_until(process.port, lambda r: r.status_code == 200)
        body: dict[str, Any] = ready.json()
        assert body["status"] == "ready"
        assert set(body["queues"]) == {STANDARD, FIFO}
        for queue in body["queues"].values():
            assert queue["state"] == "polling"
            age = datetime.now(UTC) - datetime.fromisoformat(queue["last_successful_poll"])
            assert timedelta(0) <= age < timedelta(seconds=2)
        assert await process.sigterm() == 0


async def test_an_idle_worker_is_not_ready_while_the_database_is_down_before_any_message_fails(
    build: Callable[[str, Handler], QueueConsumer], database: Database
) -> None:
    polls = QueuePolls([build(STANDARD, HandlerRun())], concurrency=1, wait_seconds=20, database=database)
    async with worker(polls) as process:
        await readiness_until(process.port, lambda r: r.status_code == 200)
        database.up = False
        down = await readiness_until(process.port, lambda r: r.status_code == 503)
        assert down.json()["status"] == "unavailable"
        assert polls.receiving
        assert await process.sigterm() == 0
