"""The producer sends a committed outbox row, and stores a large one's envelope first (P4-S02-AC5; LLD 8.1).

An event above the 256 KB message limit goes to the object store under its tenant's prefix, and the message
carries only a pointer. SSE-KMS belongs to the S3 adapter that comes with the cloud work (D-69, P4-S02-T04).
"""

import json
from pathlib import Path
from uuid import UUID

import pytest

from clinic.shared.local_object_store import LocalObjectStore
from clinic.shared.messaging.envelope import (
    MAX_STORED_ENVELOPE_BYTES,
    outbox_message,
    parse_envelope,
    payload_key,
)
from clinic.shared.messaging.local_queue import LocalQueue
from clinic.shared.messaging.producer import QueueProducer
from clinic.shared.messaging.queue import (
    MAX_MESSAGE_BYTES,
    MessageTooLargeError,
    OutgoingMessage,
    ReceivedMessage,
    message_bytes,
)
from clinic.shared.object_store import ObjectKey

from .messaging_doubles import TENANT_A, TENANT_B, large_payload, outbox_row

QUEUE = "events-ordered"
HANDLER = "tests.producer"


@pytest.fixture
def objects(tmp_path: Path) -> LocalObjectStore:
    return LocalObjectStore(tmp_path)


@pytest.fixture
def queue() -> LocalQueue:
    return LocalQueue()


async def receive(queue: LocalQueue) -> ReceivedMessage:
    [received] = await queue.receive(QUEUE, max_messages=1, wait_seconds=0)
    return received


def stored_files(root: Path) -> list[str]:
    return [path.relative_to(root).as_posix() for path in root.rglob("*") if path.is_file()]


async def test_a_small_event_is_sent_whole_and_nothing_is_stored(
    queue: LocalQueue, objects: LocalObjectStore, tmp_path: Path
) -> None:
    row = outbox_row()
    await QueueProducer(port=queue, objects=objects).publish(QUEUE, row, HANDLER)
    received = await receive(queue)
    assert received.body == outbox_message(row).body
    assert dict(received.attributes) == {**outbox_message(row).attributes, "handler": HANDLER}
    assert received.group_id == f"{TENANT_A}:{row.aggregate_id}:{HANDLER}"
    assert stored_files(tmp_path) == []


@pytest.mark.parametrize("tenant", [TENANT_A, TENANT_B])
async def test_ac5_a_300_kb_payload_is_stored_under_the_tenants_prefix_and_the_message_points_to_it(
    queue: LocalQueue, objects: LocalObjectStore, tmp_path: Path, tenant: UUID
) -> None:
    row = outbox_row(tenant, payload=large_payload(300))
    await QueueProducer(port=queue, objects=objects).publish(QUEUE, row, HANDLER)

    received = await receive(queue)
    assert json.loads(received.body) == {
        "event_id": str(row.id),
        "type": "appointment.booked",
        "version": 1,
        "tenant_id": str(tenant),
        "payload_object_key": f"{tenant}/messages/{row.id}",
    }
    assert dict(received.attributes) == {**outbox_message(row).attributes, "handler": HANDLER}
    assert (
        received.group_id == f"{tenant}:{row.aggregate_id}:{HANDLER}"
    )  # a pointer keeps its place in the order
    assert stored_files(tmp_path) == [f"{tenant}/messages/{row.id}"]
    stored = await objects.get(payload_key(tenant, row.id), max_bytes=MAX_STORED_ENVELOPE_BYTES)
    assert parse_envelope(stored.decode()) == parse_envelope(outbox_message(row).body)


async def test_the_largest_whole_message_still_fits_once_it_is_dead_lettered(
    queue: LocalQueue, objects: LocalObjectStore, tmp_path: Path
) -> None:
    """The dead-letter copy has two more attributes; it must not be over the limit its original was under."""

    class ConnectorError(Exception):
        pass

    ConnectorError.__name__ = "Very" * 500 + "LongError"
    producer = QueueProducer(port=queue, objects=objects)
    row = outbox_row()
    padding = 0
    while not stored_files(tmp_path):  # grow the payload until the producer starts storing it
        row.payload = {"appointment_id": str(row.aggregate_id), "padding": "x" * (260_000 + padding)}
        await producer.publish(QUEUE, row, HANDLER)
        received = await receive(queue)
        if not stored_files(tmp_path):
            largest = received
        await queue.delete(QUEUE, received.receipt)
        padding += 100
    assert "payload_object_key" not in largest.body
    assert message_bytes(largest.body, largest.attributes) > MAX_MESSAGE_BYTES - 2048  # no needless margin

    await queue.dead_letter(
        QUEUE,
        largest,
        reason="unsupported_version",
        error=ConnectorError,
    )
    [dead] = queue.dead_letters(QUEUE)
    assert message_bytes(dead.body, dead.attributes) <= MAX_MESSAGE_BYTES


async def test_an_envelope_over_the_stored_limit_is_refused_before_anything_is_written(
    queue: LocalQueue, objects: LocalObjectStore, tmp_path: Path
) -> None:
    row = outbox_row(payload={"padding": "x" * MAX_STORED_ENVELOPE_BYTES})
    with pytest.raises(MessageTooLargeError):
        await QueueProducer(port=queue, objects=objects).publish(QUEUE, row, HANDLER)
    assert stored_files(tmp_path) == []
    assert await queue.receive(QUEUE, max_messages=1, wait_seconds=0) == []


async def test_publishing_a_row_again_writes_the_same_object(
    queue: LocalQueue, objects: LocalObjectStore, tmp_path: Path
) -> None:
    row = outbox_row(payload=large_payload())
    producer = QueueProducer(port=queue, objects=objects)
    await producer.publish(QUEUE, row, HANDLER)
    await producer.publish("events", row, "tests.other")  # for another handler, or after a relay crash
    assert stored_files(tmp_path) == [f"{TENANT_A}/messages/{row.id}"]


class FailingStore:
    async def put(self, key: ObjectKey, data: bytes) -> None:
        raise OSError("disk unavailable")

    async def get(self, key: ObjectKey, *, max_bytes: int) -> bytes:
        raise NotImplementedError


async def test_no_pointer_is_sent_when_its_object_could_not_be_stored(queue: LocalQueue) -> None:
    producer = QueueProducer(port=queue, objects=FailingStore())
    with pytest.raises(OSError, match="disk unavailable"):
        await producer.publish(QUEUE, outbox_row(payload=large_payload()), HANDLER)
    assert await queue.receive(QUEUE, max_messages=1, wait_seconds=0) == []


async def test_an_event_without_a_group_is_not_sent_to_a_fifo_queue(
    queue: LocalQueue, objects: LocalObjectStore
) -> None:
    row = outbox_row()
    row.fifo_group = None
    with pytest.raises(ValueError, match="group"):
        await QueueProducer(port=queue, objects=objects).publish(QUEUE, row, HANDLER)


def test_message_bytes_counts_the_body_and_every_attributes_name_type_and_value_in_utf_8() -> None:
    message = OutgoingMessage(body="\u0905b", attributes={"k": "\u0905"})
    assert message_bytes(message.body, message.attributes) == (3 + 1) + (1 + len("String") + 3)
