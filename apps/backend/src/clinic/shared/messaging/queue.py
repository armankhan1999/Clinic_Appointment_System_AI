"""The queue port: the operations the relay and the consumers use, shaped after Amazon SQS (ADR-208,
backend LLD 8.3, 8.4, 8.7).

Today `LocalQueue` implements it in-process; an SQS adapter implements the same protocol later (no AWS SDK
is a dependency yet, so its client library is still to be chosen), and no handler changes.
"""

import re
from collections.abc import Mapping
from dataclasses import dataclass
from typing import Final, Literal, Protocol

# Queue names of the queue table (LLD 8.4), without the `<env>-` prefix the deployment adds.
QUEUE_NAME: Final = re.compile(r"[a-z0-9]+(?:-[a-z0-9]+)*")
# SQS ReceiveMessage limits: at most 10 messages per call, long poll of at most 20 seconds.
MAX_BATCH: Final = 10
MAX_WAIT_SECONDS: Final = 20.0
# The message attribute that records why a message is in a dead-letter queue (reason codes: LLD 11.1).
DEAD_LETTER_REASON_ATTRIBUTE: Final = "dead_letter_reason"

type DeadLetterReason = Literal["missing_tenant", "max_receives"]


@dataclass(frozen=True, slots=True)
class OutgoingMessage:
    body: str
    attributes: Mapping[str, str]
    group_id: str | None = None  # FIFO MessageGroupId (LLD 8.3)
    deduplication_id: str | None = None  # FIFO MessageDeduplicationId: the event id


@dataclass(frozen=True, slots=True)
class ReceivedMessage:
    message_id: str
    receipt: str  # the handle of this receive; deleting needs the latest one
    body: str
    attributes: Mapping[str, str]
    receive_count: int


class QueuePort(Protocol):
    async def send(self, queue: str, message: OutgoingMessage) -> str:
        """Enqueue `message`; returns the queue's message id."""
        ...

    async def receive(self, queue: str, *, max_messages: int, wait_seconds: float) -> list[ReceivedMessage]:
        """Up to `max_messages` visible messages, waiting at most `wait_seconds` for the first one."""
        ...

    async def delete(self, queue: str, receipt: str) -> None:
        """Acknowledge a message once its work committed."""
        ...

    async def dead_letter(self, queue: str, message: ReceivedMessage, *, reason: DeadLetterReason) -> None:
        """Copy `message` with its attributes and `reason` to the dead-letter queue, then delete it."""
        ...


def check_queue_name(queue: str) -> str:
    if not QUEUE_NAME.fullmatch(queue):
        raise ValueError("queue name must be lower-case words joined by hyphens, as in the queue table")
    return queue
