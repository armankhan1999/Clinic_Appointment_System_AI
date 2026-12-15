"""An in-process queue that stands in for SQS while everything runs locally (owner decision, 15 Dec 2026).

It keeps the semantics the consumers rely on: at-least-once delivery, a visibility timeout after each receive,
a receive count, redrive to the queue's dead-letter queue once a message has been received `max_receives`
times (reason `max_receives`), and dead letters that keep their attributes and carry their reason (LLD 8.4).

Not kept, by design for now: durability (messages live in this process's memory, so a restart loses what was
queued; the outbox rows are the durable record), FIFO group ordering and deduplication (every queue behaves as
a standard queue), and delay. One event loop only.
"""

import asyncio
import time
import uuid
from collections.abc import Callable, Mapping
from dataclasses import dataclass, field
from types import MappingProxyType
from typing import Final

from clinic.shared.messaging.queue import (
    DEAD_LETTER_REASON_ATTRIBUTE,
    MAX_BATCH,
    MAX_WAIT_SECONDS,
    DeadLetterReason,
    OutgoingMessage,
    ReceivedMessage,
    check_queue_name,
)

# Starting points of the queue table (LLD 8.4): most queues use a 60 s visibility timeout and 5 receives.
DEFAULT_VISIBILITY_TIMEOUT_S: Final = 60.0
DEFAULT_MAX_RECEIVES: Final = 5
# SQS limits: visibility timeout up to 12 hours, maxReceiveCount 1 to 1,000.
_MAX_VISIBILITY_TIMEOUT_S: Final = 43_200.0
_MAX_RECEIVES_LIMIT: Final = 1_000


@dataclass(frozen=True, slots=True)
class DeadLetteredMessage:
    message_id: str
    body: str
    attributes: Mapping[str, str]  # the original attributes plus DEAD_LETTER_REASON_ATTRIBUTE


@dataclass(slots=True)
class _Stored:
    message_id: str
    body: str
    attributes: Mapping[str, str]
    receive_count: int = 0
    visible_at: float = 0.0
    receipt: str | None = None


@dataclass(slots=True)
class _Queue:
    messages: list[_Stored] = field(default_factory=list)
    dead: list[DeadLetteredMessage] = field(default_factory=list)
    arrival: asyncio.Event = field(default_factory=asyncio.Event)


class LocalQueue:
    """Implements `QueuePort` in memory, for one process."""

    def __init__(
        self,
        *,
        visibility_timeout_s: float = DEFAULT_VISIBILITY_TIMEOUT_S,
        max_receives: int = DEFAULT_MAX_RECEIVES,
        clock: Callable[[], float] = time.monotonic,
    ) -> None:
        if not 0 <= visibility_timeout_s <= _MAX_VISIBILITY_TIMEOUT_S:
            raise ValueError("visibility timeout must be 0 to 43,200 seconds, as in SQS")
        if not 1 <= max_receives <= _MAX_RECEIVES_LIMIT:
            raise ValueError("max_receives must be 1 to 1,000, as in SQS")
        self._visibility_timeout_s = visibility_timeout_s
        self._max_receives = max_receives
        self._clock = clock
        self._queues: dict[str, _Queue] = {}

    def _queue(self, name: str) -> _Queue:
        return self._queues.setdefault(check_queue_name(name), _Queue())

    async def send(self, queue: str, message: OutgoingMessage) -> str:
        target = self._queue(queue)
        message_id = str(uuid.uuid4())
        attributes = MappingProxyType(dict(message.attributes))
        target.messages.append(_Stored(message_id, message.body, attributes, visible_at=self._clock()))
        target.arrival.set()
        return message_id

    async def receive(self, queue: str, *, max_messages: int, wait_seconds: float) -> list[ReceivedMessage]:
        if not 1 <= max_messages <= MAX_BATCH:
            raise ValueError("max_messages must be 1 to 10, as in SQS")
        if not 0 <= wait_seconds <= MAX_WAIT_SECONDS:
            raise ValueError("wait_seconds must be 0 to 20, as in SQS")
        target = self._queue(queue)
        batch = self._take(target, max_messages)
        if batch or wait_seconds == 0:
            return batch
        target.arrival.clear()
        try:
            await asyncio.wait_for(target.arrival.wait(), timeout=wait_seconds)
        except TimeoutError:
            return []
        return self._take(target, max_messages)

    def _take(self, target: _Queue, max_messages: int) -> list[ReceivedMessage]:
        now = self._clock()
        batch: list[ReceivedMessage] = []
        for stored in list(target.messages):
            if len(batch) == max_messages:
                break
            if stored.visible_at > now:
                continue
            if stored.receive_count >= self._max_receives:  # SQS redrive policy
                self._move_to_dead_letters(target, stored, "max_receives")
                continue
            stored.receive_count += 1
            stored.visible_at = now + self._visibility_timeout_s
            stored.receipt = str(uuid.uuid4())
            batch.append(
                ReceivedMessage(
                    stored.message_id, stored.receipt, stored.body, stored.attributes, stored.receive_count
                )
            )
        return batch

    async def delete(self, queue: str, receipt: str) -> None:
        target = self._queue(queue)
        target.messages = [stored for stored in target.messages if stored.receipt != receipt]

    async def dead_letter(self, queue: str, message: ReceivedMessage, *, reason: DeadLetterReason) -> None:
        # As with SQS: send a copy to the dead-letter queue, then delete with this receive's handle.
        target = self._queue(queue)
        self._append_dead_letter(target, message.message_id, message.body, message.attributes, reason)
        await self.delete(queue, message.receipt)

    def _move_to_dead_letters(self, target: _Queue, stored: _Stored, reason: DeadLetterReason) -> None:
        self._append_dead_letter(target, stored.message_id, stored.body, stored.attributes, reason)
        target.messages.remove(stored)

    @staticmethod
    def _append_dead_letter(
        target: _Queue, message_id: str, body: str, attributes: Mapping[str, str], reason: DeadLetterReason
    ) -> None:
        marked = MappingProxyType({**attributes, DEAD_LETTER_REASON_ATTRIBUTE: reason})
        target.dead.append(DeadLetteredMessage(message_id, body, marked))

    def dead_letters(self, queue: str) -> list[DeadLetteredMessage]:
        """The dead-letter queue's messages, oldest first (operators inspect envelopes only, LLD 8.7)."""
        return list(self._queue(queue).dead)
