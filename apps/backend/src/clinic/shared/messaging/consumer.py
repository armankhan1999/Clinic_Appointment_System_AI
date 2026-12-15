"""The queue consumer base: one tenant-bound unit of work per message, and no handler without a trusted tenant
(P2-S03-T03, P2-S03-AC4 and AC5; backend LLD 6.3, 8.1, 8.7; CTL-17).

For each message the consumer reads the tenant from the `tenant_id` attribute, checks that the envelope's body
names the same tenant, enters that tenant's scope and runs the handler inside one unit of work, whose first
statement sets the tenant for that transaction only. The message is deleted only after the unit of work
commits (LLD 8.1).

A message without a trustworthy tenant (attribute absent, not a canonical tenant id, or different from the
body) never reaches its handler or the database: it goes to the dead-letter queue with reason
`missing_tenant` and a critical `queue_message_missing_tenant` line that operators alert on. No line carries
the body, an attribute value or anything personal.

Not here yet: consumed_events deduplication (P4-S01-T04); schema versions, the last-receive dead letter and
retry backoff (P4-S02-T03); the active-tenant check with reason `tenant_inactive` (LLD 6.3).
"""

import re
from collections.abc import Awaitable, Callable
from typing import Final, Literal

import structlog

from clinic.shared.db.unit_of_work import SessionSource, UnitOfWork
from clinic.shared.messaging.envelope import (
    Envelope,
    MalformedEnvelopeError,
    MessageTenantError,
    message_tenant,
    parse_envelope,
)
from clinic.shared.messaging.queue import MAX_BATCH, QueuePort, ReceivedMessage, check_queue_name
from clinic.shared.observability import bind_entry_point, safe_exception_fields
from clinic.shared.tenancy import Actor, TenantContext, tenant_scope

log = structlog.get_logger(__name__)

type Handler = Callable[[Envelope, UnitOfWork], Awaitable[None]]
type Outcome = Literal["handled", "dead_lettered", "failed"]

# consumed_events.consumer is 1 to 100 characters (data LLD 3.17); the name is also the job's actor.
_CONSUMER_NAME: Final = re.compile(r"[a-z][a-z0-9_.-]{0,99}")


class QueueConsumer:
    def __init__(
        self, *, name: str, queue: str, port: QueuePort, sessions: SessionSource, handler: Handler
    ) -> None:
        if not _CONSUMER_NAME.fullmatch(name):
            raise ValueError("consumer name must be 1 to 100 lower-case letters, digits, '.', '_' or '-'")
        self._name = name
        self._queue = check_queue_name(queue)
        self._port = port
        self._sessions = sessions
        self._handler = handler
        self._actor = Actor(kind="system", audit_id=name)

    async def poll_once(self, *, max_messages: int = MAX_BATCH, wait_seconds: float = 0.0) -> list[Outcome]:
        """Receive one batch and handle its messages one at a time, each in its own transaction."""
        messages = await self._port.receive(self._queue, max_messages=max_messages, wait_seconds=wait_seconds)
        return [await self.handle(message) for message in messages]

    async def handle(self, message: ReceivedMessage) -> Outcome:
        fields: dict[str, str | int] = {
            "consumer": self._name,
            "queue": self._queue,
            "message_id": message.message_id,
            "receive_count": message.receive_count,
        }
        try:
            tenant_id = message_tenant(message.attributes)
        except MessageTenantError as exc:
            return await self._refuse(message, exc, fields)
        try:
            envelope = parse_envelope(message.body)
        except MalformedEnvelopeError:
            # Poison: left undeleted, so it is retried, then redriven after the maximum receives (LLD 8.7).
            log.error("queue_message_failed", error_class="malformed", **fields)
            return "failed"
        if envelope.tenant_id != tenant_id:
            return await self._refuse(message, MessageTenantError("mismatch"), fields)

        ctx = TenantContext(
            tenant_id=tenant_id, actor=self._actor, source="job", request_id=str(envelope.event_id)
        )
        with (
            bind_entry_point(f"consumer.{self._name}"),
            tenant_scope(ctx),
            structlog.contextvars.bound_contextvars(
                event_id=str(envelope.event_id), event_type=envelope.type
            ),
        ):
            try:
                async with UnitOfWork(self._sessions, ctx) as uow:
                    await self._handler(envelope, uow)
            except Exception as exc:
                # The unit of work rolled back; the message stays for redelivery (LLD 8.7).
                log.error(
                    "queue_message_failed", error_class="handler", **fields, **safe_exception_fields(exc)
                )
                return "failed"
            await self._port.delete(self._queue, message.receipt)
            log.info("queue_message_handled", **fields)
        return "handled"

    async def _refuse(
        self, message: ReceivedMessage, exc: MessageTenantError, fields: dict[str, str | int]
    ) -> Outcome:
        await self._port.dead_letter(self._queue, message, reason="missing_tenant")
        log.critical("queue_message_missing_tenant", reason="missing_tenant", problem=exc.problem, **fields)
        return "dead_lettered"
