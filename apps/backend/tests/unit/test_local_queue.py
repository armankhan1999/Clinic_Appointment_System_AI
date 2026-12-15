"""The local queue adapter behind the queue port (P2-S03-T03, P4-S02-T03; backend LLD 8.4, 8.7).

It stands in for SQS while everything runs on one machine: at-least-once delivery, a visibility timeout, a
receive count, redrive to the dead-letter queue after the maximum receives, dead letters that keep their
attributes and carry their reason, message groups in order on FIFO queues, and the message size limit.
"""

import asyncio

import pytest

from clinic.shared.messaging.local_queue import LocalQueue
from clinic.shared.messaging.queue import (
    DEAD_LETTER_REASON_ATTRIBUTE,
    LAST_ERROR_CLASS_ATTRIBUTE,
    MAX_MESSAGE_BYTES,
    MessageTooLargeError,
    OutgoingMessage,
    QueuePort,
    ReceivedMessage,
)

QUEUE = "events"
ORDERED = "events-ordered"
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


# --- what a consumer needs to know about a receive: is it the last one, and when to try again ---


async def test_each_receive_says_whether_it_is_the_last_allowed_one(
    queue: LocalQueue, clock: FakeClock
) -> None:
    await queue.send(QUEUE, message())
    last = []
    for _ in range(3):
        [received] = await queue.receive(QUEUE, max_messages=1, wait_seconds=0)
        last.append(received.last_receive)
        clock.now += VISIBILITY_S
    assert last == [False, False, True]


@pytest.mark.parametrize(("name", "receives"), [("events", 5), ("agent-turns", 2), ("outbound-webhooks", 12)])
async def test_receives_follow_the_queue_table_unless_overridden(name: str, receives: int) -> None:
    queue = LocalQueue(visibility_timeout_s=0)
    await queue.send(name, OutgoingMessage(body="x", attributes={}, group_id="g"))
    last = [
        received.last_receive
        for _ in range(receives)
        for received in await queue.receive(name, max_messages=1, wait_seconds=0)
    ]
    assert last == [False] * (receives - 1) + [True]
    assert await queue.receive(name, max_messages=1, wait_seconds=0) == []
    assert len(queue.dead_letters(name)) == 1


async def test_change_visibility_sets_when_the_message_comes_back(
    queue: LocalQueue, clock: FakeClock
) -> None:
    await queue.send(QUEUE, message())
    [first] = await queue.receive(QUEUE, max_messages=1, wait_seconds=0)
    await queue.change_visibility(QUEUE, first.receipt, 5.0)
    clock.now += 4.9
    assert await queue.receive(QUEUE, max_messages=1, wait_seconds=0) == []
    clock.now += 0.1
    [second] = await queue.receive(QUEUE, max_messages=1, wait_seconds=0)
    await queue.change_visibility(QUEUE, first.receipt, 0)  # stale: received again since
    assert await queue.receive(QUEUE, max_messages=1, wait_seconds=0) == []
    assert second.receive_count == 2


@pytest.mark.parametrize("seconds", [-1.0, 43_200.1])
async def test_change_visibility_takes_0_to_12_hours_as_sqs_does(queue: LocalQueue, seconds: float) -> None:
    await queue.send(QUEUE, message())
    [received] = await queue.receive(QUEUE, max_messages=1, wait_seconds=0)
    with pytest.raises(ValueError, match="visibility"):
        await queue.change_visibility(QUEUE, received.receipt, seconds)


# --- dead letters name the last error's class, and only its class ---


class SlotTakenError(Exception):
    pass


async def test_a_dead_letter_carries_the_class_of_the_last_error(queue: LocalQueue) -> None:
    await queue.send(QUEUE, message(tenant_id="t1", event_type="appointment.booked"))
    [received] = await queue.receive(QUEUE, max_messages=1, wait_seconds=0)
    await queue.dead_letter(QUEUE, received, reason="max_receives", error=SlotTakenError)
    [dead] = queue.dead_letters(QUEUE)
    assert dict(dead.attributes) == {
        "tenant_id": "t1",
        "event_type": "appointment.booked",
        DEAD_LETTER_REASON_ATTRIBUTE: "max_receives",
        LAST_ERROR_CLASS_ATTRIBUTE: "SlotTakenError",
    }


async def test_a_redriven_message_does_not_keep_the_error_of_its_first_failure(queue: LocalQueue) -> None:
    old = {DEAD_LETTER_REASON_ATTRIBUTE: "max_receives", LAST_ERROR_CLASS_ATTRIBUTE: "SlotTakenError"}
    await queue.send(QUEUE, message(tenant_id="t1", **old))
    [received] = await queue.receive(QUEUE, max_messages=1, wait_seconds=0)
    await queue.dead_letter(QUEUE, received, reason="unsupported_version")
    [dead] = queue.dead_letters(QUEUE)
    assert dict(dead.attributes) == {"tenant_id": "t1", DEAD_LETTER_REASON_ATTRIBUTE: "unsupported_version"}


# --- FIFO queues: one message group is handled in send order, other groups are not held up (P4-S02-AC2) ---


def grouped(body: str, group: str) -> OutgoingMessage:
    return OutgoingMessage(body=body, attributes={}, group_id=group, deduplication_id=body)


async def take(queue: LocalQueue, wait_seconds: float = 0) -> ReceivedMessage | None:
    received = await queue.receive(ORDERED, max_messages=1, wait_seconds=wait_seconds)
    return received[0] if received else None


async def bodies(queue: LocalQueue) -> list[str]:
    """Every message that can be received now, one receive at a time."""
    taken = []
    while (received := await take(queue)) is not None:
        taken.append(received.body)
    return taken


async def test_a_group_waits_for_its_first_message_while_other_groups_go_on(queue: LocalQueue) -> None:
    for body, group in (("a1", "a"), ("a2", "a"), ("b1", "b"), ("a3", "a"), ("b2", "b")):
        await queue.send(ORDERED, grouped(body, group))
    assert await bodies(queue) == ["a1", "b1"]


async def test_a_failed_message_comes_back_before_the_next_of_its_group(
    queue: LocalQueue, clock: FakeClock
) -> None:
    await queue.send(ORDERED, grouped("a1", "a"))
    await queue.send(ORDERED, grouped("a2", "a"))
    first = await take(queue)
    assert first is not None
    clock.now += VISIBILITY_S  # a1 was neither deleted nor extended: it is visible again
    assert await bodies(queue) == ["a1"]


async def test_the_next_of_a_group_follows_once_the_first_is_deleted_or_dead_lettered(
    queue: LocalQueue,
) -> None:
    for body in ("a1", "a2", "a3"):
        await queue.send(ORDERED, grouped(body, "a"))
    first = await take(queue)
    assert first is not None
    await queue.delete(ORDERED, first.receipt)
    second = await take(queue)
    assert second is not None
    assert (first.body, second.body, second.receive_count) == ("a1", "a2", 1)
    await queue.dead_letter(ORDERED, second, reason="max_receives", error=SlotTakenError)
    assert await bodies(queue) == ["a3"]
    [dead] = queue.dead_letters(ORDERED)
    assert (dead.body, dead.group_id) == ("a2", "a")  # a FIFO dead-letter queue needs the group too


async def test_redrive_of_an_abandoned_head_lets_its_group_go_on(queue: LocalQueue, clock: FakeClock) -> None:
    await queue.send(ORDERED, grouped("a1", "a"))
    await queue.send(ORDERED, grouped("a2", "a"))
    for _ in range(3):  # a consumer that crashes on every receive
        assert await bodies(queue) == ["a1"]
        clock.now += VISIBILITY_S
    assert await bodies(queue) == ["a2"]
    assert [dead.body for dead in queue.dead_letters(ORDERED)] == ["a1"]


async def test_a_standard_queue_ignores_the_group(queue: LocalQueue) -> None:
    await queue.send(QUEUE, grouped("a1", "a"))
    await queue.send(QUEUE, grouped("a2", "a"))
    assert [m.body for m in await queue.receive(QUEUE, max_messages=10, wait_seconds=0)] == ["a1", "a2"]


async def test_a_fifo_queue_needs_a_group_and_gives_one_message_per_receive(queue: LocalQueue) -> None:
    with pytest.raises(ValueError, match="group"):
        await queue.send(ORDERED, message())
    with pytest.raises(ValueError, match="one message"):
        await queue.receive(ORDERED, max_messages=2, wait_seconds=0)


async def test_a_long_poll_returns_when_the_group_is_free_again() -> None:
    queue = LocalQueue()
    await queue.send(ORDERED, grouped("a1", "a"))
    await queue.send(ORDERED, grouped("a2", "a"))
    first = await take(queue)
    assert first is not None

    async def delete_soon() -> None:
        await asyncio.sleep(0.05)
        await queue.delete(ORDERED, first.receipt)

    received, _ = await asyncio.wait_for(asyncio.gather(take(queue, wait_seconds=5), delete_soon()), 2)
    assert received is not None
    assert received.body == "a2"


async def test_a_long_poll_returns_when_a_hidden_message_becomes_visible() -> None:
    queue = LocalQueue(visibility_timeout_s=0.05)
    await queue.send(ORDERED, grouped("a1", "a"))
    assert await take(queue) is not None
    received = await asyncio.wait_for(take(queue, wait_seconds=5), 2)
    assert received is not None
    assert (received.body, received.receive_count) == ("a1", 2)


# --- size: the UTF-8 bytes of the body plus every attribute's name, type and value ---


def sized(total: int, *, char: str = "x") -> OutgoingMessage:
    attributes = {"tenant_id": "t1"}
    overhead = len("tenant_id") + len("String") + len("t1")
    body_bytes = total - overhead
    unit = len(char.encode())
    return OutgoingMessage(
        body=char * (body_bytes // unit) + "x" * (body_bytes % unit), attributes=attributes
    )


@pytest.mark.parametrize("char", ["x", "\u0905"])  # one byte, and a Devanagari letter of three
async def test_a_message_over_256_kb_is_refused_and_one_at_the_limit_is_not(
    queue: LocalQueue, char: str
) -> None:
    assert MAX_MESSAGE_BYTES == 256 * 1024
    await queue.send(QUEUE, sized(MAX_MESSAGE_BYTES, char=char))
    with pytest.raises(MessageTooLargeError):
        await queue.send(QUEUE, sized(MAX_MESSAGE_BYTES + 1, char=char))
    assert len(await queue.receive(QUEUE, max_messages=10, wait_seconds=0)) == 1
