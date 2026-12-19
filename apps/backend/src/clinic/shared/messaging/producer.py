"""The producer helper: sends a committed outbox row to a queue, storing an envelope that is too large for a
message first (P4-S02-T03, P4-S02-AC5; backend LLD 8.1, 8.3).

The relay (P4-S01-T03) calls it once per (event, handler). It adds no retry: a row that could not be sent
stays unpublished in the outbox, and publishing it again is safe, because the object's key is the event's own.
"""

from typing import Final

from clinic.db.models import OutboxEvent
from clinic.shared.messaging.envelope import (
    MAX_STORED_ENVELOPE_BYTES,
    addressed,
    outbox_message,
    payload_key,
    pointer_message,
)
from clinic.shared.messaging.queue import (
    DEAD_LETTER_RESERVE_BYTES,
    MAX_MESSAGE_BYTES,
    MessageTooLargeError,
    QueuePort,
    message_bytes,
)
from clinic.shared.object_store import ObjectStore

_MAX_INLINE_BYTES: Final = MAX_MESSAGE_BYTES - DEAD_LETTER_RESERVE_BYTES


class QueueProducer:
    def __init__(self, *, port: QueuePort, objects: ObjectStore) -> None:
        self._port = port
        self._objects = objects

    async def publish(self, queue: str, row: OutboxEvent, handler: str) -> str:
        """Send `row`'s event to `handler` on `queue`; returns the queue's message id."""
        message = addressed(outbox_message(row), handler)
        if message_bytes(message.body, message.attributes) > _MAX_INLINE_BYTES:
            envelope = message.body.encode()
            if len(envelope) > MAX_STORED_ENVELOPE_BYTES:
                raise MessageTooLargeError(f"the event's envelope is over {MAX_STORED_ENVELOPE_BYTES} bytes")
            # Stored before it is announced, so no consumer receives a pointer to nothing.
            await self._objects.put(payload_key(row.tenant_id, row.id), envelope)
            message = addressed(pointer_message(row), handler)
        return await self._port.send(queue, message)
