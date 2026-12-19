"""Who handles which event (backend LLD 8.2, 8.4): the relay sends one message for each subscribed handler,
and the worker gives each message to the handler it is addressed to.

Handlers of one queue are therefore independent. Each has its own copy of the event, with its own receives,
retries and dead letter, its own unit of work and its own row in `consumed_events`. On a FIFO queue each also
has its own message group, so it sees the events of an aggregate in order while another handler's failure
holds nothing up.

A handler gets the events that are relayed from its first release on. An event that nobody subscribes to is
published to nobody.
"""

import re
from collections.abc import Iterable
from dataclasses import dataclass
from typing import Final, Literal

from clinic.shared.db.unit_of_work import SessionSource, UnitOfWork
from clinic.shared.events import EventSchema
from clinic.shared.messaging.consumer import Handler, Outcome, QueueConsumer
from clinic.shared.messaging.envelope import HANDLER_ATTRIBUTE, Envelope
from clinic.shared.messaging.queue import QueuePort, ReceivedMessage
from clinic.shared.object_store import ObjectStore

# An SQS message group id holds 128 characters, and `<tenant id>:<aggregate id>:` takes 74 of them.
_NAME: Final = re.compile(r"[a-z][a-z0-9_.-]{0,49}")

# The database role of a handler's unit of work: clinic_app, or clinic_maintenance for the jobs of LLD 8.5
# that delete or seal what the app role may not.
type DatabaseRole = Literal["app", "maintenance"]


@dataclass(frozen=True, slots=True)
class Subscription:
    """One handler, the queue it reads and the events it gets.

    `name` is `<context>.<what it does>`. It addresses the handler's messages and identifies it in
    `consumed_events`, in logs and in audit rows, so it never changes: under a new name the handler would do
    again what is delivered a second time, and messages on their way to the old name would be dead-lettered.
    `events` holds every schema version the handler reads (LLD 8.2).
    """

    name: str
    queue: str
    events: tuple[EventSchema, ...]
    handler: Handler
    role: DatabaseRole = "app"

    def __post_init__(self) -> None:
        if not _NAME.fullmatch(self.name):
            raise ValueError("a handler's name must be 1 to 50 lower-case letters, digits, '.', '_' or '-'")
        if not self.events:
            raise ValueError(f"{self.name}: name at least one event")
        for schema in self.events:
            if self.queue not in schema.queues:
                raise ValueError(f"{self.name}: {schema.type} does not travel on {self.queue} (events.py)")

    def gets(self, event_type: str) -> bool:
        """By type: a version the handler does not read is dead-lettered by it, not silently left out."""
        return any(schema.type == event_type for schema in self.events)


def subscriptions(*items: Subscription) -> tuple[Subscription, ...]:
    names = [each.name for each in items]
    if len(set(names)) != len(names):
        raise ValueError("two handlers have the same name")
    return items


class UnknownHandlerError(Exception):
    """The message is addressed to a handler that this release does not have."""


async def _unknown_handler(_envelope: Envelope, _uow: UnitOfWork) -> None:
    raise UnknownHandlerError


class QueueHandlers(QueueConsumer):
    """Every handler of one queue behind one reader.

    A message for none of them fails like any other, because a newer release may have sent it: it is tried
    again, by then perhaps by that release, and ends in the dead-letter queue.
    """

    def __init__(
        self,
        queue: str,
        items: Iterable[Subscription],
        *,
        port: QueuePort,
        sessions: SessionSource,
        objects: ObjectStore,
        maintenance: SessionSource | None = None,
    ) -> None:
        """`maintenance` logs in as clinic_maintenance; only handlers with that role need it."""
        super().__init__(
            name="unknown-handler",
            queue=queue,
            port=port,
            sessions=sessions,
            objects=objects,
            handler=_unknown_handler,
        )

        def sessions_for(each: Subscription) -> SessionSource:
            if each.role == "app":
                return sessions
            if maintenance is None:
                raise ValueError(
                    f"{each.name} runs as clinic_maintenance, which this worker cannot log in as"
                )
            return maintenance

        self._handlers = {
            each.name: QueueConsumer(
                name=each.name,
                queue=queue,
                port=port,
                sessions=sessions_for(each),
                objects=objects,
                handler=each.handler,
                accepts=frozenset((schema.type, schema.version) for schema in each.events),
            )
            for each in items
            if each.queue == queue
        }

    async def handle(self, message: ReceivedMessage) -> Outcome:
        addressee = self._handlers.get(message.attributes.get(HANDLER_ATTRIBUTE, ""))
        return await (super().handle(message) if addressee is None else addressee.handle(message))
