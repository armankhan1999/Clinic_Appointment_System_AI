"""P4-S01-T03: what the outbox relay sends, in which order, and what a failure holds back (backend LLD 8.3).

The sender is the real one over `LocalQueue` behind its port; the rows are as the relay reads them. Reading,
locking and marking them in Postgres is tests/integration/test_outbox_relay.py.
"""

import asyncio
import itertools
from collections.abc import Callable, Sequence
from pathlib import Path
from uuid import UUID, uuid7

import pytest

from clinic.db.models import OutboxEvent
from clinic.shared import events
from clinic.shared.db import UnitOfWork
from clinic.shared.events import APPOINTMENT_BOOKED, EventSchema, registry
from clinic.shared.local_object_store import LocalObjectStore
from clinic.shared.messaging import backoff
from clinic.shared.messaging import relay as relay_module
from clinic.shared.messaging.envelope import Envelope, parse_envelope
from clinic.shared.messaging.local_queue import LocalQueue
from clinic.shared.messaging.producer import QueueProducer
from clinic.shared.messaging.queue import (
    MAX_MESSAGE_BYTES,
    DeadLetterReason,
    OutgoingMessage,
    ReceivedMessage,
)
from clinic.shared.messaging.relay import EventSender
from clinic.shared.messaging.subscriptions import Subscription, subscriptions
from clinic.shared.observability import configure_logging

from .messaging_doubles import TENANT_B, FakeClock, log_events, outbox_row

ORDERED = "events-ordered"
LONGEST_WAIT_S = relay_module.QUEUE_RETRY_S + backoff.RETRY_CAP_S
PHONE = "+12025550150"  # synthetic (NANPA fictional range): must never reach a log line
NOTED = EventSchema("appointment.noted", 1, "appointment", {"appointment_id": "id"}, ("events",))
BOTH = EventSchema(
    "appointment.moved",
    1,
    "appointment",
    {"appointment_id": "id"},
    ("events-ordered", "events"),
    fifo_key="appointment_id",
)


async def never_called(_envelope: Envelope, _uow: UnitOfWork) -> None:
    raise AssertionError


# One handler on each queue; several on one queue are in test_queue_subscriptions.py.
HANDLERS = subscriptions(
    Subscription("tests.ordered", ORDERED, (APPOINTMENT_BOOKED, BOTH), never_called),
    Subscription("tests.standard", "events", (NOTED, BOTH), never_called),
)


class Port:
    """`LocalQueue` behind its port, refusing the sends a test names."""

    def __init__(self) -> None:
        self.queue = LocalQueue()
        self.sent: list[tuple[str, UUID]] = []
        self.refuse: Callable[[str, UUID], BaseException | None] = lambda _queue, _event: None
        self.attempts: list[tuple[str, UUID]] = []

    async def send(self, queue: str, message: OutgoingMessage) -> str:
        event_id = parse_envelope(message.body).event_id
        self.attempts.append((queue, event_id))
        if failure := self.refuse(queue, event_id):
            raise failure
        self.sent.append((queue, event_id))
        return await self.queue.send(queue, message)

    async def receive(self, queue: str, *, max_messages: int, wait_seconds: float) -> list[ReceivedMessage]:
        return await self.queue.receive(queue, max_messages=max_messages, wait_seconds=wait_seconds)

    async def delete(self, queue: str, receipt: str) -> None:
        await self.queue.delete(queue, receipt)

    async def change_visibility(self, queue: str, receipt: str, seconds: float) -> None:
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


@pytest.fixture(autouse=True)
def registered(monkeypatch: pytest.MonkeyPatch) -> None:
    configure_logging("INFO")
    monkeypatch.setattr(events, "EVENTS", registry(APPOINTMENT_BOOKED, NOTED, BOTH))


@pytest.fixture
def clock() -> FakeClock:
    return FakeClock()


@pytest.fixture
def port() -> Port:
    return Port()


@pytest.fixture
def sender(port: Port, clock: FakeClock, tmp_path: Path) -> EventSender:
    producer = QueueProducer(port=port, objects=LocalObjectStore(tmp_path))
    return EventSender(producer, HANDLERS, clock=clock)


def row(appointment: UUID | None = None, *, event: EventSchema = APPOINTMENT_BOOKED) -> OutboxEvent:
    made = outbox_row(appointment=appointment)
    made.attempts = 0
    made.event_type = event.type
    if event.fifo_key is None:
        made.fifo_group = None
    return made


async def send_all(sender: EventSender, rows: Sequence[OutboxEvent]) -> list[UUID]:
    """One visit of the relay: the rows that were sent to every handler of their type."""
    held: set[str] = set()
    return [each.id for each in rows if await sender.send(each, held)]


async def test_rows_are_sent_in_order_to_every_handler_of_their_type(sender: EventSender, port: Port) -> None:
    rows = [row(), row(event=NOTED), row(event=BOTH)]
    assert await send_all(sender, rows) == [each.id for each in rows]
    assert port.sent == [
        (ORDERED, rows[0].id),
        ("events", rows[1].id),
        (ORDERED, rows[2].id),
        ("events", rows[2].id),
    ]
    assert [each.last_error for each in rows] == [None, None, None]


async def test_a_failed_row_holds_back_its_own_aggregate_and_group_and_nothing_else(
    sender: EventSender, port: Port
) -> None:
    """P4-S01-AC2: an aggregate's later events never overtake an earlier one that could not be sent."""
    mine, other = uuid7(), uuid7()
    failing = row(mine, event=NOTED)
    same_aggregate = row(mine)
    same_group = row(other)
    same_group.fifo_group = same_aggregate.fifo_group  # for example a payment of the same appointment
    unrelated = row()
    port.refuse = lambda _queue, event_id: RuntimeError(PHONE) if event_id == failing.id else None

    assert await send_all(sender, [failing, same_aggregate, same_group, unrelated]) == [unrelated.id]
    # The held rows were not tried at all, so they carry no failure of their own.
    assert port.attempts == [("events", failing.id), (ORDERED, unrelated.id)]
    assert (failing.attempts, failing.last_error) == (1, "RuntimeError")  # the class, never the text
    assert (same_aggregate.attempts, same_aggregate.last_error) == (0, None)


async def test_a_failed_row_is_retried_with_growing_pauses_and_then_frees_its_followers(
    sender: EventSender, port: Port, clock: FakeClock
) -> None:
    appointment = uuid7()
    rows = [row(appointment), row(appointment)]
    port.refuse = lambda _queue, _event: ConnectionError(PHONE)
    tried_at: list[float] = []
    start = clock.now
    while clock.now < start + 120:
        before = len(port.attempts)
        assert await send_all(sender, rows) == []
        if len(port.attempts) > before:
            tried_at.append(clock.now - start)
        clock.now += 0.5
    assert {event_id for _, event_id in port.attempts} == {rows[0].id}  # the second waits behind the first
    pauses = [later - earlier for earlier, later in itertools.pairwise(tried_at)]
    assert len(tried_at) <= 14  # not once per pass: a pass comes every second or sooner
    assert max(pauses) <= LONGEST_WAIT_S + 0.5
    assert pauses[-1] > 4 * pauses[0]
    assert rows[0].attempts == len(tried_at)

    port.refuse = lambda _queue, _event: None
    clock.now += LONGEST_WAIT_S
    assert await send_all(sender, rows) == [each.id for each in rows]


async def test_a_queue_that_is_down_is_tried_once_and_the_other_queues_go_on(
    sender: EventSender, port: Port, clock: FakeClock, capsys: pytest.CaptureFixture[str]
) -> None:
    """An outage costs one try, not one per waiting row: each could take SEND_TIMEOUT_S."""
    ordered, noted = [row() for _ in range(5)], [row(event=NOTED) for _ in range(5)]
    waiting = [each for pair in zip(ordered, noted, strict=True) for each in pair]
    port.refuse = lambda queue, _event: ConnectionError(PHONE) if queue == ORDERED else None
    assert await send_all(sender, waiting) == [each.id for each in noted]
    assert [queue for queue, _ in port.attempts].count(ORDERED) == 1

    clock.now += LONGEST_WAIT_S
    assert await send_all(sender, ordered) == []
    assert [queue for queue, _ in port.attempts].count(ORDERED) == 2

    port.refuse = lambda _queue, _event: None
    clock.now += LONGEST_WAIT_S
    assert await send_all(sender, ordered) == [each.id for each in ordered]
    output = capsys.readouterr().out
    lines = [(e["event"], e["level"], e["queue"]) for e in log_events(output)]
    assert lines == [
        ("outbox_queue_failing", "error", ORDERED),  # once for the outage, however often it was tried
        ("outbox_queue_recovered", "info", ORDERED),
    ]
    assert PHONE.removeprefix("+") not in output


async def test_rows_that_their_queue_refuses_do_not_stop_the_queue(
    sender: EventSender, port: Port, clock: FakeClock
) -> None:
    """The failure alone cannot say whether the queue or the row is at fault, so the next row is tried."""
    refused, others = [row() for _ in range(5)], [row() for _ in range(20)]
    bad = {each.id for each in refused}
    port.refuse = lambda _queue, event_id: RuntimeError("invalid") if event_id in bad else None
    for each in refused:
        each.attempts = 20  # refused for a while already, so every pause is at its longest
    sent: list[UUID] = []
    for _ in range(60):
        waiting = [each for each in (*refused, *others) if each.id not in sent]
        sent += (await send_all(sender, waiting))[:1]  # new rows keep coming behind the refused ones
        clock.now += 1
    assert sent == [each.id for each in others]


async def test_a_send_that_never_answers_is_given_up(
    sender: EventSender, port: Port, monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    """The row is locked and a transaction is open meanwhile (idle_in_transaction_session_timeout: 30 s)."""

    class Silent(Port):
        async def send(self, queue: str, message: OutgoingMessage) -> str:
            await asyncio.Event().wait()
            raise AssertionError

    monkeypatch.setattr(relay_module, "SEND_TIMEOUT_S", 0.05)
    slow = EventSender(QueueProducer(port=Silent(), objects=LocalObjectStore(tmp_path)), HANDLERS)
    waiting = row()
    assert not await asyncio.wait_for(slow.send(waiting, set()), 2)
    assert waiting.last_error == "TimeoutError"


@pytest.mark.parametrize("problem", ["unregistered", "too_large"])
async def test_an_event_that_can_never_be_sent_is_reported_kept_and_passed_by(
    problem: str,
    sender: EventSender,
    port: Port,
    clock: FakeClock,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    """A row of a newer release, or one over the size limit, must neither vanish nor stop the others."""
    stuck, follower, other = row(uuid7()), row(), row()
    follower.aggregate_id, follower.fifo_group = stuck.aggregate_id, stuck.fifo_group
    if problem == "unregistered":
        stuck.event_version = 2
    else:
        monkeypatch.setattr("clinic.shared.messaging.producer.MAX_STORED_ENVELOPE_BYTES", 1024)
        stuck.payload = {"note": PHONE * (MAX_MESSAGE_BYTES // len(PHONE))}
    for _ in range(10):
        remaining = [each for each in (stuck, follower, other) if each.id != other.id or not port.sent]
        await send_all(sender, remaining)
        clock.now += 1
    assert port.sent == [(ORDERED, other.id)]  # at once: the queue itself is not at fault
    output = capsys.readouterr().out
    [line] = [e for e in log_events(output) if e["event"] == "outbox_event_unsendable"]  # once, not per pass
    assert (line["level"], line["event_id"], line["event_type"]) == ("error", str(stuck.id), stuck.event_type)
    assert stuck.last_error == line["error"]
    assert PHONE.removeprefix("+") not in output

    clock.now += relay_module.UNSENDABLE_RETRY_S
    await send_all(sender, [stuck])
    assert "outbox_event_unsendable" in capsys.readouterr().out  # and again while it stays


async def test_the_attempt_count_stops_at_what_its_column_holds(sender: EventSender, port: Port) -> None:
    """A smallint: one more would fail the transaction, and with it every later visit to the tenant."""
    stuck = row()
    stuck.attempts = 32_767
    port.refuse = lambda _queue, _event: ConnectionError()
    assert not await sender.send(stuck, set())
    assert stuck.attempts == 32_767


async def test_a_row_of_another_tenant_goes_out_under_that_tenant(sender: EventSender, port: Port) -> None:
    theirs = outbox_row(TENANT_B)
    theirs.attempts = 0
    assert await sender.send(theirs, set())
    [message] = await port.receive(ORDERED, max_messages=1, wait_seconds=0)
    assert message.attributes["tenant_id"] == str(TENANT_B)
    assert message.group_id == f"{theirs.fifo_group}:tests.ordered"
