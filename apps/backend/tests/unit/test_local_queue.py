"""The local queue adapter behind the queue port (P2-S03-T03; backend LLD 8.4, 8.7).

It stands in for SQS while everything runs on one machine: at-least-once delivery, a visibility timeout, a
receive count, redrive to the dead-letter queue after the maximum receives, and dead letters that keep their
attributes and carry their reason.
"""

import asyncio

import pytest

from clinic.shared.messaging.local_queue import LocalQueue
from clinic.shared.messaging.queue import DEAD_LETTER_REASON_ATTRIBUTE, OutgoingMessage, QueuePort

QUEUE = "events"
VISIBILITY_S = 60.0


class FakeClock:
    def __init__(self) -> None:
        self.now = 1000.0

    def __call__(self) -> float:
        return self.now


@pytest.fixture
def clock() -> FakeClock:
    return FakeClock()


@pytest.fixture
def queue(clock: FakeClock) -> LocalQueue:
    return LocalQueue(visibility_timeout_s=VISIBILITY_S, max_receives=3, clock=clock)


def message(body: str = '{"n": 1}', **attributes: str) -> OutgoingMessage:
    return OutgoingMessage(body=body, attributes=attributes)


def test_the_local_queue_implements_the_port(queue: LocalQueue) -> None:
    port: QueuePort = queue
    assert port is queue


async def test_messages_are_delivered_in_send_order_with_their_attributes(queue: LocalQueue) -> None:
    first = await queue.send(QUEUE, message('{"n": 1}', tenant_id="t1"))
    second = await queue.send(QUEUE, message('{"n": 2}', tenant_id="t2"))
    received = await queue.receive(QUEUE, max_messages=10, wait_seconds=0)
    assert [(m.message_id, m.body, dict(m.attributes), m.receive_count) for m in received] == [
        (first, '{"n": 1}', {"tenant_id": "t1"}, 1),
        (second, '{"n": 2}', {"tenant_id": "t2"}, 1),
    ]
    assert first != second


async def test_a_received_message_is_hidden_until_its_visibility_timeout_ends(
    queue: LocalQueue, clock: FakeClock
) -> None:
    await queue.send(QUEUE, message())
    [first] = await queue.receive(QUEUE, max_messages=1, wait_seconds=0)
    clock.now += VISIBILITY_S - 1
    assert await queue.receive(QUEUE, max_messages=1, wait_seconds=0) == []
    clock.now += 1
    [again] = await queue.receive(QUEUE, max_messages=1, wait_seconds=0)
    assert again.message_id == first.message_id
    assert again.receive_count == 2
    assert again.receipt != first.receipt


async def test_delete_with_the_current_receipt_removes_the_message(
    queue: LocalQueue, clock: FakeClock
) -> None:
    await queue.send(QUEUE, message())
    [first] = await queue.receive(QUEUE, max_messages=1, wait_seconds=0)
    clock.now += VISIBILITY_S
    [second] = await queue.receive(QUEUE, max_messages=1, wait_seconds=0)
    await queue.delete(QUEUE, first.receipt)  # stale: the message was received again since
    clock.now += VISIBILITY_S
    [third] = await queue.receive(QUEUE, max_messages=1, wait_seconds=0)
    assert third.message_id == second.message_id
    await queue.delete(QUEUE, third.receipt)
    clock.now += VISIBILITY_S
    assert await queue.receive(QUEUE, max_messages=1, wait_seconds=0) == []


async def test_a_message_received_max_receives_times_is_redriven_to_the_dead_letter_queue(
    queue: LocalQueue, clock: FakeClock
) -> None:
    sent = await queue.send(
        QUEUE, message('{"poison": true}', tenant_id="t1", event_type="appointment.booked")
    )
    for count in (1, 2, 3):
        [received] = await queue.receive(QUEUE, max_messages=1, wait_seconds=0)
        assert received.receive_count == count
        clock.now += VISIBILITY_S
    assert await queue.receive(QUEUE, max_messages=1, wait_seconds=0) == []
    [dead] = queue.dead_letters(QUEUE)
    assert (dead.message_id, dead.body) == (sent, '{"poison": true}')
    assert dict(dead.attributes) == {
        "tenant_id": "t1",
        "event_type": "appointment.booked",
        DEAD_LETTER_REASON_ATTRIBUTE: "max_receives",
    }


async def test_dead_letter_moves_the_message_with_its_reason_and_deletes_it(
    queue: LocalQueue, clock: FakeClock
) -> None:
    sent = await queue.send(QUEUE, message(event_type="appointment.booked"))
    [received] = await queue.receive(QUEUE, max_messages=1, wait_seconds=0)
    await queue.dead_letter(QUEUE, received, reason="missing_tenant")
    clock.now += VISIBILITY_S
    assert await queue.receive(QUEUE, max_messages=1, wait_seconds=0) == []
    [dead] = queue.dead_letters(QUEUE)
    assert dead.message_id == sent
    assert dict(dead.attributes) == {
        "event_type": "appointment.booked",
        DEAD_LETTER_REASON_ATTRIBUTE: "missing_tenant",
    }


async def test_queues_are_separate(queue: LocalQueue) -> None:
    await queue.send("events", message("a"))
    await queue.send("notifications", message("b"))
    assert [m.body for m in await queue.receive("notifications", max_messages=10, wait_seconds=0)] == ["b"]
    assert [m.body for m in await queue.receive("events", max_messages=10, wait_seconds=0)] == ["a"]
    assert queue.dead_letters("events") == []


async def test_receive_returns_at_most_max_messages(queue: LocalQueue) -> None:
    for n in range(5):
        await queue.send(QUEUE, message(str(n)))
    assert [m.body for m in await queue.receive(QUEUE, max_messages=2, wait_seconds=0)] == ["0", "1"]


async def test_a_sent_message_is_independent_of_the_senders_dict(queue: LocalQueue) -> None:
    attributes = {"tenant_id": "t1"}
    await queue.send(QUEUE, OutgoingMessage(body="x", attributes=attributes))
    attributes["tenant_id"] = "t2"
    [received] = await queue.receive(QUEUE, max_messages=1, wait_seconds=0)
    assert dict(received.attributes) == {"tenant_id": "t1"}


async def test_a_long_poll_returns_when_a_message_arrives() -> None:
    queue = LocalQueue()

    async def send_soon() -> None:
        await asyncio.sleep(0.05)
        await queue.send(QUEUE, message("late"))

    received, _ = await asyncio.wait_for(
        asyncio.gather(queue.receive(QUEUE, max_messages=1, wait_seconds=5), send_soon()), timeout=2
    )
    assert [m.body for m in received] == ["late"]


async def test_a_long_poll_on_an_empty_queue_ends_empty() -> None:
    assert await LocalQueue().receive(QUEUE, max_messages=1, wait_seconds=0.05) == []


@pytest.mark.parametrize("name", ["", "Events", "events_ordered", "-events", "events-", "a b"])
async def test_queue_names_follow_the_queue_table(queue: LocalQueue, name: str) -> None:
    with pytest.raises(ValueError, match="queue name"):
        await queue.send(name, message())


@pytest.mark.parametrize(("max_messages", "wait_seconds"), [(0, 0.0), (11, 0.0), (1, -1.0), (1, 21.0)])
async def test_receive_limits_match_sqs(queue: LocalQueue, max_messages: int, wait_seconds: float) -> None:
    with pytest.raises(ValueError, match=r"max_messages|wait_seconds"):
        await queue.receive(QUEUE, max_messages=max_messages, wait_seconds=wait_seconds)


def test_the_adapter_refuses_settings_sqs_would_refuse() -> None:
    with pytest.raises(ValueError, match="max_receives"):
        LocalQueue(max_receives=0)
    with pytest.raises(ValueError, match="visibility"):
        LocalQueue(visibility_timeout_s=-1)
