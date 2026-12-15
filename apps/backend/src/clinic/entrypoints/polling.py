"""The worker's poll loops: bounded concurrency, outages and shutdown (P4-S03-T01, P4-S03-AC3; backend LLD
6.8, 8.4).

Each loop receives one message, handles it and receives the next, so a loop is one handler at a time and the
number of loops is the worker's concurrency. One message also on a standard queue: the later messages of a
batch would wait for the earlier handlers while their visibility runs out. The loops are shared out among the
queues, each queue its own, so a busy queue cannot stop another one.

Outages. A queue that cannot be polled is retried with backoff and jitter. A database that does not answer
stops every receive, because a message received then can only fail: five receives last about 75 s, so a longer
outage would dead-letter whatever was in hand. The database is asked before the first receive and after every
message that was not handled; the handler's exception cannot tell, as a slow provider raises the same
TimeoutError as a lost database. Each outage is logged once when it starts and once when it ends.

Shutdown, inside the process's GRACEFUL_SHUTDOWN_SECONDS. Loops without a message stop at once. A running
handler gets FINISH_SECONDS, while its message stays hidden from other workers. One that is still running then
is cancelled; once its unit of work has rolled back, its message is back on the queue and visible at once.
"""

import asyncio
import contextlib
import itertools
import random
from collections.abc import AsyncIterator, Callable, Iterable, Sequence
from dataclasses import dataclass
from datetime import UTC, datetime
from typing import Any, Final

import structlog

from clinic.entrypoints.lifecycle import GRACEFUL_SHUTDOWN_SECONDS, Drain
from clinic.shared import health
from clinic.shared.health import Readiness
from clinic.shared.messaging.consumer import QueueConsumer
from clinic.shared.messaging.queue import ReceivedMessage
from clinic.shared.observability import safe_exception_fields

log = structlog.get_logger(__name__)

# The end of the grace period is for rolling back what did not finish and for returning its message.
RETURN_SECONDS: Final = 5.0
FINISH_SECONDS: Final = GRACEFUL_SHUTDOWN_SECONDS - RETURN_SECONDS
DATABASE_RECHECK_S: Final = 5.0
QUEUE_RETRY_BASE_S: Final = 1.0
QUEUE_RETRY_CAP_S: Final = 30.0
_jitter: Final = random.SystemRandom()


def queue_retry_delay(failures: int) -> float:
    """Between half and all of min(cap, base x 2^(failures - 1)): spread out, and never close to zero."""
    doublings = min(failures - 1, 32)  # past the cap; keeps the power small in a long outage
    ceiling = min(QUEUE_RETRY_CAP_S, QUEUE_RETRY_BASE_S * 2.0**doublings)
    return _jitter.uniform(ceiling / 2, ceiling)


class _Interruptible:
    """Waits that can be ended from outside, without an error where they are awaited.

    Built on `asyncio.timeout`, whose deadline can be moved while the block runs, so a loop needs no second
    task to wait for "a message or a shutdown", and a cancellation from elsewhere still passes through.
    """

    def __init__(self) -> None:
        self._scopes: set[asyncio.Timeout] = set()

    @contextlib.asynccontextmanager
    async def wait(self) -> AsyncIterator[None]:
        scope = asyncio.timeout(None)
        try:
            async with scope:
                self._scopes.add(scope)
                try:
                    yield
                finally:
                    self._scopes.discard(scope)
        except TimeoutError:
            if not scope.expired():
                raise

    def interrupt(self) -> None:
        now = asyncio.get_running_loop().time()
        for scope in self._scopes:
            if not scope.expired():
                scope.reschedule(now)


class _Database:
    """Whether the database answers, as the loops last learned it. One loop asks for all of them."""

    def __init__(self, probe: Readiness, *, on_unreachable: Callable[[], None]) -> None:
        self._probe = probe
        self._on_unreachable = on_unreachable
        self._asking = asyncio.Lock()
        self._answered = False
        self.unreachable = False

    def doubt(self) -> None:
        """A message failed, perhaps because of the database: ask before the next receive."""
        self._answered = False

    async def wait(self) -> None:
        """Returns once the database answers."""
        if self._answered:
            return
        async with self._asking:
            while not self._answered:
                error = await self._ask()
                if error is None:
                    self._answered = True
                    if self.unreachable:
                        self.unreachable = False
                        log.info("worker_receiving_resumed")
                    return
                if not self.unreachable:
                    self.unreachable = True
                    log.error("worker_receiving_paused", reason="database_unreachable", error=error)
                    self._on_unreachable()
                await asyncio.sleep(DATABASE_RECHECK_S)

    async def _ask(self) -> str | None:
        """Why the database is not ready; None when it is. Not `is_ready`, which logs every failed try."""
        try:
            async with asyncio.timeout(health.READINESS_TIMEOUT_S):
                ready = await self._probe()
        except Exception as exc:  # any failure means "not ready"; its type is logged, never its text
            return type(exc).__name__
        return None if ready else "not_ready"


@dataclass(slots=True)
class _Queue:
    consumer: QueueConsumer
    last_poll: datetime | None = None
    failing: bool = False

    @property
    def name(self) -> str:
        return self.consumer.queue


class QueuePolls:
    """Runs `consumers`, one per queue, with `concurrency` messages in hand at most."""

    def __init__(
        self,
        consumers: Sequence[QueueConsumer],
        *,
        concurrency: int,
        wait_seconds: float,
        database: Readiness,
        finish_seconds: float = FINISH_SECONDS,
    ) -> None:
        if concurrency < len(consumers):
            raise ValueError("every queue needs at least one poll loop: raise the concurrency")
        self._queues = [_Queue(consumer) for consumer in consumers]
        self._concurrency = concurrency
        self._wait_seconds = wait_seconds
        self._finish_seconds = finish_seconds
        self._idle = _Interruptible()  # every wait of a loop that has no message
        self._long_polls = _Interruptible()
        self._probe = database
        self._database = _Database(database, on_unreachable=self._long_polls.interrupt)
        self._handling: dict[asyncio.Timeout, tuple[_Queue, ReceivedMessage]] = {}

    @property
    def receiving(self) -> bool:
        """Whether every queue is being polled successfully, as far as is known."""
        return not self._database.unreachable and not any(queue.failing for queue in self._queues)

    async def ready(self) -> bool:
        """The worker's readiness: the database answers now, and no queue is failing."""
        return await self._probe() and self.receiving

    def report(self) -> dict[str, Any]:
        """For the health port: each queue's state and when a receive last succeeded, empty or not."""
        return {
            "queues": {
                queue.name: {
                    "state": self._state(queue),
                    "last_successful_poll": queue.last_poll.isoformat() if queue.last_poll else None,
                }
                for queue in self._queues
            }
        }

    def _state(self, queue: _Queue) -> str:
        if self._database.unreachable:
            return "paused"
        if queue.failing:
            return "failing"
        return "polling" if queue.last_poll else "starting"

    async def run(self, drain: Drain) -> None:
        """The worker's `Work`: polls until a shutdown is requested, then finishes or returns what it has."""
        async with asyncio.TaskGroup() as loops:
            for queue in itertools.islice(itertools.cycle(self._queues), self._concurrency):
                loops.create_task(self._loop(queue, drain))
            await drain.wait_requested()
            self._idle.interrupt()
            in_hand = list(self._handling.items())
            finish_by = asyncio.get_running_loop().time() + self._finish_seconds
            for limit, _ in in_hand:
                limit.reschedule(finish_by)
            await self._keep_hidden(held for _, held in in_hand)

    async def _loop(self, queue: _Queue, drain: Drain) -> None:
        failures = 0
        while not drain.requested:
            try:
                polled = await self._poll(queue, drain)
            except Exception as exc:  # whatever a queue's client raises; the worker outlives it
                failures += 1
                if not queue.failing:
                    queue.failing = True
                    log.error("queue_poll_failing", queue=queue.name, **safe_exception_fields(exc))
                if not drain.requested:
                    async with self._idle.wait():
                        await asyncio.sleep(queue_retry_delay(failures))
                continue
            if polled:
                failures = 0
                if queue.failing:
                    queue.failing = False
                    log.info("queue_poll_recovered", queue=queue.name)

    async def _poll(self, queue: _Queue, drain: Drain) -> bool:
        """One long poll and the message it gave, if any; False when the wait was interrupted."""
        messages: list[ReceivedMessage] | None = None
        async with self._idle.wait():
            await self._database.wait()
            async with self._long_polls.wait():
                messages = await queue.consumer.receive(max_messages=1, wait_seconds=self._wait_seconds)
                queue.last_poll = datetime.now(UTC)
        if messages is None:
            return False
        for message in messages:
            if drain.requested:  # the shutdown began while the message was on its way
                await self._give_back(queue, message)
            else:
                await self._handle(queue, message, drain)
        return True

    async def _handle(self, queue: _Queue, message: ReceivedMessage, drain: Drain) -> None:
        limit = asyncio.timeout(None)  # `run` sets it when the shutdown starts
        try:
            with drain.unit():
                async with limit:
                    self._handling[limit] = (queue, message)
                    try:
                        outcome = await queue.consumer.handle(message)
                    finally:
                        del self._handling[limit]
        except TimeoutError:
            if not limit.expired():
                raise
            await self._give_back(queue, message)
            return
        if outcome != "handled":
            self._database.doubt()

    async def _keep_hidden(self, held: Iterable[tuple[_Queue, ReceivedMessage]]) -> None:
        """A message's visibility may be about to end; cover its handler's last seconds and its return."""

        async def extend(queue: _Queue, message: ReceivedMessage) -> None:
            try:
                await queue.consumer.hide(message, self._finish_seconds + RETURN_SECONDS)
            except Exception as exc:  # at worst the message is delivered twice, as a standard queue may do
                log.warning(
                    "queue_message_not_hidden", **_fields(queue, message), **safe_exception_fields(exc)
                )

        await asyncio.gather(*(extend(queue, message) for queue, message in held))

    async def _give_back(self, queue: _Queue, message: ReceivedMessage) -> None:
        try:
            await queue.consumer.hide(message, 0)
        except Exception as exc:  # it comes back by itself when its visibility timeout ends
            log.error("queue_message_not_returned", **_fields(queue, message), **safe_exception_fields(exc))
        else:
            log.info("queue_message_returned", **_fields(queue, message))


def _fields(queue: _Queue, message: ReceivedMessage) -> dict[str, str | int]:
    return {
        "queue": queue.name,
        "message_id": message.message_id,
        "receive_count": message.receive_count,
    }
