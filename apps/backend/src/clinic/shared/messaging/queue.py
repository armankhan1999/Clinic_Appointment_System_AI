"""The queue port: the operations the producer and the consumers use, shaped after Amazon SQS (ADR-208,
backend LLD 8.3, 8.4, 8.7).

Today `LocalQueue` implements it in-process; an SQS adapter implements the same protocol later (no AWS SDK
is a dependency yet, so its client library is still to be chosen), and no handler changes.
"""

from collections.abc import Mapping
from dataclasses import dataclass
from typing import Final, Literal, Protocol

# SQS ReceiveMessage limits: at most 10 messages per call, long poll of at most 20 seconds.
MAX_BATCH: Final = 10
MAX_WAIT_SECONDS: Final = 20.0
# SQS: a message may stay hidden for at most 12 hours.
MAX_VISIBILITY_TIMEOUT_S: Final = 43_200.0
# The design limit (P4-S02-AC5, LLD 8.1). The SQS Developer Guide allows 1 MiB, the AWS General Reference
# still says 256 KB (both read on 15 Dec 2026), so the smaller one holds everywhere.
MAX_MESSAGE_BYTES: Final = 256 * 1024
# The attributes that say why a message is in a dead-letter queue (reason codes: LLD 11.1).
DEAD_LETTER_REASON_ATTRIBUTE: Final = "dead_letter_reason"
LAST_ERROR_CLASS_ATTRIBUTE: Final = "last_error_class"
# Room a producer leaves in every message for those two attributes, so that the dead-letter copy fits too.
DEAD_LETTER_RESERVE_BYTES: Final = 1024
_MAX_ERROR_CLASS_CHARS: Final = 100
_ATTRIBUTE_TYPE: Final = "String"

type DeadLetterReason = Literal["missing_tenant", "unsupported_version", "payload_missing", "max_receives"]


class MessageTooLargeError(ValueError):
    """The message, or the envelope stored for it, is over its size limit."""


@dataclass(frozen=True, slots=True)
class OutgoingMessage:
    body: str
    attributes: Mapping[str, str]
    group_id: str | None = None  # FIFO MessageGroupId (LLD 8.3); standard queues do not order by it
    deduplication_id: str | None = None  # FIFO MessageDeduplicationId: the event id and the handler


@dataclass(frozen=True, slots=True)
class ReceivedMessage:
    message_id: str
    receipt: str  # the handle of this receive; deleting needs the latest one
    body: str
    attributes: Mapping[str, str]
    receive_count: int
    last_receive: bool  # the queue gives the message no further receive; its redrive policy takes it next
    group_id: str | None = None


class QueuePort(Protocol):
    async def send(self, queue: str, message: OutgoingMessage) -> str:
        """Enqueue `message`; returns the queue's message id. MessageTooLargeError above MAX_MESSAGE_BYTES."""
        ...

    async def receive(self, queue: str, *, max_messages: int, wait_seconds: float) -> list[ReceivedMessage]:
        """Up to `max_messages` visible messages, waiting at most `wait_seconds` for the first one.

        A FIFO queue gives one message per call. SQS could put several of one group in a batch, and then each
        failure of the first would also use up a receive of those behind it.
        """
        ...

    async def delete(self, queue: str, receipt: str) -> None:
        """Acknowledge a message once its work committed."""
        ...

    async def change_visibility(self, queue: str, receipt: str, seconds: float) -> None:
        """Offer the message again in `seconds`; no effect unless `receipt` is its latest."""
        ...

    async def dead_letter(
        self,
        queue: str,
        message: ReceivedMessage,
        *,
        reason: DeadLetterReason,
        error: type[BaseException] | None = None,
    ) -> None:
        """Copy `message` with `dead_letter_attributes` to the dead-letter queue, then delete it."""
        ...


def message_bytes(body: str, attributes: Mapping[str, str]) -> int:
    """The size SQS counts: the UTF-8 body plus each attribute's name, type and value."""
    return len(body.encode()) + sum(
        len(name.encode()) + len(_ATTRIBUTE_TYPE) + len(value.encode()) for name, value in attributes.items()
    )


def dead_letter_attributes(
    attributes: Mapping[str, str], reason: DeadLetterReason, error: type[BaseException] | None
) -> dict[str, str]:
    """The message's own attributes plus why it is dead.

    Takes the error's class, not the error, so no exception text can get into a queue. A message that was
    redriven loses what its earlier failure left.
    """
    kept = {name: value for name, value in attributes.items() if name != LAST_ERROR_CLASS_ATTRIBUTE}
    kept[DEAD_LETTER_REASON_ATTRIBUTE] = reason
    if error is not None:
        kept[LAST_ERROR_CLASS_ATTRIBUTE] = error.__name__[:_MAX_ERROR_CLASS_CHARS]
    return kept
