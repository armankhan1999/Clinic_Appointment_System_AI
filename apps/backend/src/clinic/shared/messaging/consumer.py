"""The queue consumer base: one tenant-bound unit of work per message, each event handled once, and no handler
without a trusted tenant (P2-S03-T03, P2-S03-AC4 and AC5; P4-S01-T04; P4-S02-T03; backend LLD 6.3, 8.1, 8.4,
8.7; CTL-17).

For each message the consumer reads the tenant from the `tenant_id` attribute, checks that the envelope's body
names the same tenant, enters that tenant's scope and runs the handler inside one unit of work, whose first
statement sets the tenant for that transaction only. The message is deleted only after the unit of work
commits (LLD 8.1). An envelope that was too large for its message is read from the object store first, and
must name the same tenant and event too.

Messages repeat: a queue may deliver one twice, and the relay publishes again after a crash. The unit of work
therefore first inserts (consumer, event id) into `consumed_events`, and that commits or rolls back with the
handler's work. A message whose event is there already is acknowledged without its handler (P4-S01-AC4). Two
copies at the same time are settled by the table's primary key: the second insert waits for the first
transaction to end. What a handler does outside its unit of work, such as a call to a provider, is not
covered; it needs the provider's own idempotency key.

A message that cannot be handled ends in the dead-letter queue with a reason and its own attributes:

- `missing_tenant`, at once: the tenant is absent, not a canonical tenant id, or not the same everywhere. The
  message never reaches its handler or the database, and a critical `queue_message_missing_tenant` line
  alerts operators.
- `unsupported_version`, at once: this consumer does not know the event type and schema version.
- `payload_missing`, on the last receive: the object with the envelope is not there.
- `max_receives`, on the last receive: the handler failed, or the body is not an envelope.

The last two also carry `last_error_class`. Before the last receive a failed message waits with exponential
backoff and full jitter. No log line and no attribute carries the body, an exception's text or anything
personal.

Not here yet: the active-tenant check with reason `tenant_inactive` (LLD 6.3); what some handlers do on the
last receive, such as a fallback reply (LLD 8.7), which comes with those handlers; extending the visibility of
a message whose handler runs long (LLD 8.4). Until then a handler on a FIFO queue is stopped before its
message would be offered again.
"""

import asyncio
import random
import re
from collections.abc import Awaitable, Callable, Container, Mapping
from typing import Final, Literal
from uuid import UUID

import structlog
from sqlalchemy.dialects.postgresql import insert

from clinic.db.models import ConsumedEvent
from clinic.shared.db.unit_of_work import SessionSource, UnitOfWork
from clinic.shared.events import EVENTS
from clinic.shared.messaging.envelope import (
    MAX_STORED_ENVELOPE_BYTES,
    Envelope,
    EnvelopeHeader,
    EventSchemaKey,
    MalformedEnvelopeError,
    MessageTenantError,
    message_schema,
    message_tenant,
    parse_document,
    parse_header,
    parse_stored_envelope,
    read_envelope,
    stored_envelope_key,
)
from clinic.shared.messaging.queue import MAX_BATCH, DeadLetterReason, QueuePort, ReceivedMessage
from clinic.shared.messaging.queue_table import queue_spec
from clinic.shared.object_store import ObjectNotFoundError, ObjectStore
from clinic.shared.observability import bind_entry_point, safe_exception_fields
from clinic.shared.tenancy import Actor, TenantContext, tenant_scope

log = structlog.get_logger(__name__)

type Handler = Callable[[Envelope, UnitOfWork], Awaitable[None]]
type Outcome = Literal["handled", "duplicate", "dead_lettered", "failed"]
type LogFields = dict[str, str | int]

# consumed_events.consumer is 1 to 100 characters (data LLD 3.17); the name is also the job's actor.
_CONSUMER_NAME: Final = re.compile(r"[a-z][a-z0-9_.-]{0,99}")
RETRY_BASE_S: Final = 5.0  # LLD 8.7
# On a FIFO queue a handler ends this long before its message would be offered again: time for the rollback.
FIFO_MARGIN_S: Final = 5.0
_jitter: Final = random.SystemRandom()


class PayloadMissingError(Exception):
    """The object that holds the message's envelope is not in the store."""


def retry_ceiling_s(receive_count: int, cap_s: float) -> float:
    """The longest wait before the next receive: min(cap, base x 2^(receive_count - 1)) (LLD 8.7)."""
    doublings = min(receive_count - 1, 32)  # past any cap; keeps the power small whatever the count says
    return min(cap_s, RETRY_BASE_S * 2.0**doublings)


class QueueConsumer:
    """`name` identifies the consumer in `consumed_events`. Renamed, it would handle again every event whose
    message is still to come a second time.

    `accepts` holds the (event type, schema version) pairs the handler reads: by default every registered
    one; during a rollout the current and the previous version (LLD 8.2)."""

    def __init__(
        self,
        *,
        name: str,
        queue: str,
        port: QueuePort,
        sessions: SessionSource,
        objects: ObjectStore,
        handler: Handler,
        accepts: Container[EventSchemaKey] = EVENTS,
    ) -> None:
        if not _CONSUMER_NAME.fullmatch(name):
            raise ValueError("consumer name must be 1 to 100 lower-case letters, digits, '.', '_' or '-'")
        self._name = name
        self._spec = queue_spec(queue)
        self._queue = self._spec.name
        self._port = port
        self._sessions = sessions
        self._objects = objects
        self._handler = handler
        self._accepts = accepts
        self._actor = Actor(kind="system", audit_id=name)
        # A handler that outlives the visibility timeout would still be running when another worker gets the
        # same message, finishes it and starts the next of its group. Standard queues promise no order.
        self._time_limit_s = self._spec.visibility_timeout_s - FIFO_MARGIN_S if self._spec.fifo else None

    @property
    def queue(self) -> str:
        return self._queue

    async def poll_once(self, *, max_messages: int = MAX_BATCH, wait_seconds: float = 0.0) -> list[Outcome]:
        """Receive one batch and handle its messages one at a time, each in its own transaction."""
        messages = await self.receive(max_messages=max_messages, wait_seconds=wait_seconds)
        return [await self.handle(message) for message in messages]

    async def receive(self, *, max_messages: int, wait_seconds: float) -> list[ReceivedMessage]:
        """The messages of one poll, each still to be given to `handle` or, with `hide`, back to the queue.

        A FIFO queue gives one message per receive. Run several polls at once to handle several groups.
        """
        limit = 1 if self._spec.fifo else max_messages
        return await self._port.receive(self._queue, max_messages=limit, wait_seconds=wait_seconds)

    async def hide(self, message: ReceivedMessage, seconds: float) -> None:
        """Keep a received message from every other worker for `seconds` from now; 0 gives it back."""
        await self._port.change_visibility(self._queue, message.receipt, seconds)

    async def handle(self, message: ReceivedMessage) -> Outcome:
        fields: LogFields = {
            "consumer": self._name,
            "queue": self._queue,
            "message_id": message.message_id,
            "receive_count": message.receive_count,
        }
        schema = message_schema(message.attributes)
        try:
            document, header = _open(message)
        except MessageTenantError as exc:
            return await self._refuse(message, exc, fields)
        except MalformedEnvelopeError as exc:
            if schema is not None and schema not in self._accepts:
                # Not poison: a later release's message, whose body this one cannot be expected to read.
                return await self._dead_letter(message, "unsupported_version", None, fields)
            return await self._fail(message, exc, fields)

        ctx = TenantContext(
            tenant_id=header.tenant_id, actor=self._actor, source="job", request_id=str(header.event_id)
        )
        with (
            bind_entry_point(f"consumer.{self._name}"),
            tenant_scope(ctx),
            structlog.contextvars.bound_contextvars(event_id=str(header.event_id)),
        ):
            if schema != (header.type, header.version) or schema not in self._accepts:
                return await self._dead_letter(message, "unsupported_version", None, fields)
            with structlog.contextvars.bound_contextvars(event_type=header.type):
                try:
                    async with asyncio.timeout(self._time_limit_s):
                        envelope = await self._envelope(document, header)
                        async with UnitOfWork(self._sessions, ctx) as uow:
                            first_time = await self._claim(uow, header.event_id)
                            if first_time:
                                await self._handler(envelope, uow)
                except MessageTenantError as exc:
                    return await self._refuse(message, exc, fields)
                except Exception as exc:
                    # The unit of work rolled back.
                    return await self._fail(message, exc, fields)
                await self._port.delete(self._queue, message.receipt)
                if not first_time:
                    log.info("queue_message_duplicate", **fields)
                    return "duplicate"
                log.info("queue_message_handled", **fields)
        return "handled"

    async def _claim(self, uow: UnitOfWork, event_id: UUID) -> bool:
        """Whether this consumer has not handled the event before; from now on it has, if `uow` commits."""
        claim = (
            insert(ConsumedEvent)
            .values(consumer=self._name, event_id=event_id, tenant_id=uow.context.tenant_id)
            .on_conflict_do_nothing()
            .returning(ConsumedEvent.event_id)
        )
        return await uow.session.scalar(claim) is not None

    async def _envelope(self, document: Mapping[str, object], header: EnvelopeHeader) -> Envelope:
        key = stored_envelope_key(document, header)
        if key is None:
            return read_envelope(document, header)
        try:
            data = await self._objects.get(key, max_bytes=MAX_STORED_ENVELOPE_BYTES)
        except ObjectNotFoundError:
            raise PayloadMissingError("the message's stored envelope is missing") from None
        return parse_stored_envelope(data, header)

    async def _fail(self, message: ReceivedMessage, exc: Exception, fields: LogFields) -> Outcome:
        """Leave the message for a retry, or dead-letter it when this was its last receive (LLD 8.4, 8.7)."""
        error_class, reason = _classify(exc)
        log.error("queue_message_failed", error_class=error_class, **fields, **safe_exception_fields(exc))
        if message.last_receive:
            return await self._dead_letter(message, reason, type(exc), fields)
        ceiling = retry_ceiling_s(message.receive_count, self._spec.retry_cap_s)
        await self._port.change_visibility(self._queue, message.receipt, _jitter.uniform(0, ceiling))
        return "failed"

    async def _dead_letter(
        self,
        message: ReceivedMessage,
        reason: DeadLetterReason,
        error: type[Exception] | None,
        fields: LogFields,
    ) -> Outcome:
        await self._port.dead_letter(self._queue, message, reason=reason, error=error)
        last_error_class = error.__name__ if error is not None else None
        log.error("queue_message_dead_lettered", reason=reason, last_error_class=last_error_class, **fields)
        return "dead_lettered"

    async def _refuse(self, message: ReceivedMessage, exc: MessageTenantError, fields: LogFields) -> Outcome:
        await self._port.dead_letter(self._queue, message, reason="missing_tenant")
        log.critical("queue_message_missing_tenant", reason="missing_tenant", problem=exc.problem, **fields)
        return "dead_lettered"


def _open(message: ReceivedMessage) -> tuple[Mapping[str, object], EnvelopeHeader]:
    """The body's fields and its header, whose tenant is the one the message's attribute names."""
    tenant_id = message_tenant(message.attributes)
    document = parse_document(message.body)
    header = parse_header(document)
    if header.tenant_id != tenant_id:
        raise MessageTenantError("mismatch")
    return document, header


def _classify(exc: Exception) -> tuple[str, DeadLetterReason]:
    """What failed, for the log, and the reason if the message is dead-lettered for it."""
    match exc:
        case PayloadMissingError():
            return "payload_missing", "payload_missing"
        case MalformedEnvelopeError():
            return "malformed", "max_receives"
        case _:
            return "handler", "max_receives"
