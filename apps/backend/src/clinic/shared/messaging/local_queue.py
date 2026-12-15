"""An in-process queue that stands in for SQS while everything runs locally (owner decision, 15 Dec 2026).

It keeps the semantics the consumers rely on: at-least-once delivery, each queue's visibility timeout and
maximum receives (LLD 8.4), redrive to the queue's dead-letter queue once a message has used up its receives
(reason `max_receives`), dead letters that keep their attributes and carry their reason, the message size
limit, and message groups on FIFO queues: while one message of a group is being handled or waits for its
retry, the group gives no other message.

Not kept, by design for now: durability (messages live in this process's memory, so a restart loses what was
queued; the outbox rows are the durable record), deduplication on FIFO queues (SQS drops a repeated
deduplication id for 5 minutes; consumers dedupe by themselves, LLD 8.3) and delay. One event loop only.
"""

import asyncio
import time
import uuid
from collections.abc import Callable, Mapping
from dataclasses import dataclass, field
from types import MappingProxyType
from typing import Final

from clinic.shared.messaging.queue import (
    MAX_BATCH,
    MAX_MESSAGE_BYTES,
    MAX_VISIBILITY_TIMEOUT_S,
    MAX_WAIT_SECONDS,
    DeadLetterReason,
    MessageTooLargeError,
    OutgoingMessage,
    ReceivedMessage,
    dead_letter_attributes,
    message_bytes,
)
from clinic.shared.messaging.queue_table import queue_spec

# SQS limit: maxReceiveCount 1 to 1,000.
_MAX_RECEIVES_LIMIT: Final = 1_000


@dataclass(frozen=True, slots=True)
class DeadLetteredMessage:
    message_id: str
    body: str
    attributes: Mapping[str, str]  # the original attributes plus the reason (dead_letter_attributes)
    group_id: str | None


@dataclass(slots=True)
class _Stored:
    message_id: str
    body: str
    attributes: Mapping[str, str]
    group_id: str | None
    receive_count: int = 0
    visible_at: float = 0.0
    receipt: str | None = None


@dataclass(slots=True)
class _Queue:
    fifo: bool
    visibility_timeout_s: float
    max_receives: int
    messages: list[_Stored] = field(default_factory=list)
    dead: list[DeadLetteredMessage] = field(default_factory=list)
    changed: asyncio.Event = field(default_factory=asyncio.Event)  # something may be receivable now

    def find(self, receipt: str) -> _Stored | None:
        return next((stored for stored in self.messages if stored.receipt == receipt), None)


class LocalQueue:
    """Implements `QueuePort` in memory, for one process.

    `visibility_timeout_s` and `max_receives` replace the queue table's values for every queue.
    """

    def __init__(
        self,
        *,
        visibility_timeout_s: float | None = None,
        max_receives: int | None = None,
        clock: Callable[[], float] = time.monotonic,
    ) -> None:
        if visibility_timeout_s is not None:
            _check_visibility(visibility_timeout_s)
        if max_receives is not None and not 1 <= max_receives <= _MAX_RECEIVES_LIMIT:
            raise ValueError("max_receives must be 1 to 1,000, as in SQS")
        self._visibility_timeout_s = visibility_timeout_s
        self._max_receives = max_receives
        self._clock = clock
        self._queues: dict[str, _Queue] = {}

    def _queue(self, name: str) -> _Queue:
        queue = self._queues.get(name)
        if queue is None:
            spec = queue_spec(name)
            visibility, receives = self._visibility_timeout_s, self._max_receives
            queue = self._queues[name] = _Queue(
                fifo=spec.fifo,
                visibility_timeout_s=spec.visibility_timeout_s if visibility is None else visibility,
                max_receives=spec.max_receives if receives is None else receives,
            )
        return queue

    async def send(self, queue: str, message: OutgoingMessage) -> str:
        target = self._queue(queue)
        if target.fifo and not message.group_id:
            raise ValueError("a message for a FIFO queue needs a group id, as in SQS")
        if message_bytes(message.body, message.attributes) > MAX_MESSAGE_BYTES:
            raise MessageTooLargeError(f"the message is over {MAX_MESSAGE_BYTES} bytes")
        message_id = str(uuid.uuid4())
        attributes = MappingProxyType(dict(message.attributes))
        target.messages.append(
            _Stored(message_id, message.body, attributes, message.group_id, visible_at=self._clock())
        )
        target.changed.set()
        return message_id

    async def receive(self, queue: str, *, max_messages: int, wait_seconds: float) -> list[ReceivedMessage]:
        if not 1 <= max_messages <= MAX_BATCH:
            raise ValueError("max_messages must be 1 to 10, as in SQS")
        if not 0 <= wait_seconds <= MAX_WAIT_SECONDS:
            raise ValueError("wait_seconds must be 0 to 20, as in SQS")
        target = self._queue(queue)
        if target.fifo and max_messages > 1:
            raise ValueError("max_messages must be 1 on a FIFO queue, which gives one message per receive")
        loop = asyncio.get_running_loop()
        deadline = loop.time() + wait_seconds
        while True:
            batch = self._take(target, max_messages)
            remaining = deadline - loop.time()
            if batch or remaining <= 0:
                return batch
            target.changed.clear()
            try:
                async with asyncio.timeout(min(remaining, self._next_visible_in(target))):
                    await target.changed.wait()
            except TimeoutError:
                pass  # the wait is over, or a hidden message has become visible

    def _next_visible_in(self, target: _Queue) -> float:
        now = self._clock()
        hidden = [stored.visible_at - now for stored in target.messages if stored.visible_at > now]
        return min(hidden, default=MAX_WAIT_SECONDS)

    def _take(self, target: _Queue, max_messages: int) -> list[ReceivedMessage]:
        now = self._clock()
        # A standard queue has no groups to hold back.
        busy_groups = {m.group_id for m in target.messages if target.fifo and m.visible_at > now}
        batch: list[ReceivedMessage] = []
        for stored in list(target.messages):
            if len(batch) == max_messages:
                break
            if stored.visible_at > now or stored.group_id in busy_groups:
                continue
            if stored.receive_count >= target.max_receives:  # SQS redrive policy
                self._append_dead_letter(target, stored, "max_receives", None)
                target.messages.remove(stored)
                continue
            stored.receive_count += 1
            stored.visible_at = now + target.visibility_timeout_s
            stored.receipt = str(uuid.uuid4())
            batch.append(
                ReceivedMessage(
                    message_id=stored.message_id,
                    receipt=stored.receipt,
                    body=stored.body,
                    attributes=stored.attributes,
                    receive_count=stored.receive_count,
                    last_receive=stored.receive_count >= target.max_receives,
                    group_id=stored.group_id,
                )
            )
        return batch

    async def delete(self, queue: str, receipt: str) -> None:
        target = self._queue(queue)
        target.messages = [stored for stored in target.messages if stored.receipt != receipt]
        target.changed.set()  # the next message of its group may go

    async def change_visibility(self, queue: str, receipt: str, seconds: float) -> None:
        _check_visibility(seconds)
        target = self._queue(queue)
        stored = target.find(receipt)
        if stored is not None:
            stored.visible_at = self._clock() + seconds
            target.changed.set()

    async def dead_letter(
        self,
        queue: str,
        message: ReceivedMessage,
        *,
        reason: DeadLetterReason,
        error: type[BaseException] | None = None,
    ) -> None:
        # As with SQS: send a copy to the dead-letter queue, then delete with this receive's handle.
        self._append_dead_letter(self._queue(queue), message, reason, error)
        await self.delete(queue, message.receipt)

    @staticmethod
    def _append_dead_letter(
        target: _Queue,
        message: ReceivedMessage | _Stored,
        reason: DeadLetterReason,
        error: type[BaseException] | None,
    ) -> None:
        marked = MappingProxyType(dead_letter_attributes(message.attributes, reason, error))
        target.dead.append(DeadLetteredMessage(message.message_id, message.body, marked, message.group_id))

    def dead_letters(self, queue: str) -> list[DeadLetteredMessage]:
        """The dead-letter queue's messages, oldest first (operators inspect envelopes only, LLD 8.7)."""
        return list(self._queue(queue).dead)


def _check_visibility(seconds: float) -> None:
    if not 0 <= seconds <= MAX_VISIBILITY_TIMEOUT_S:
        raise ValueError("visibility timeout must be 0 to 43,200 seconds, as in SQS")
