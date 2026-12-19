"""The domain event registry: every event type with its schema version and payload schema (backend LLD 6.2,
6.6, 8.2).

A payload holds ids, short lower-case codes and aware times only, so names, phone numbers and clinical text
cannot reach the outbox or a queue: consumers re-read what they need inside their own tenant unit of work
(LLD 8.1). An event type that is not registered here cannot be written (P4-S01-T02). A new payload shape is a
new version, registered next to the old one while consumers move (LLD 8.2).
"""

import re
from collections.abc import Mapping
from dataclasses import dataclass
from datetime import UTC, datetime
from types import MappingProxyType
from typing import Final, Literal
from uuid import UUID

from clinic.shared.messaging.queue_table import queue_spec

# id: a UUID; code: a short lower snake case code such as `bot` or `no_show`; time: a timezone-aware datetime,
# stored in UTC (ADR-229). There is deliberately no kind for text.
type FieldKind = Literal["id", "code", "time"]
type PayloadValue = str
type SerialisedPayload = dict[str, PayloadValue]

_CODE: Final = re.compile(r"[a-z][a-z0-9_]{0,63}")


class UnregisteredEventError(LookupError):
    """An event type and version that the registry does not know; nothing is written."""


class EventPayloadError(ValueError):
    """A payload that does not match its event's schema. The message names fields, never their values."""


@dataclass(frozen=True, slots=True)
class EventSchema:
    type: str  # <aggregate>.<past-tense verb>, for example appointment.booked (LLD 8.2)
    version: int
    aggregate_type: str
    fields: Mapping[str, FieldKind]  # every field is required
    # Where the event's handlers may read it (LLD 8.2, last column). Part of the registration, so whether its
    # events need a FIFO queue is decided once, not by each subscription (messaging/subscriptions.py).
    queues: tuple[str, ...]
    # The payload id that, after the tenant, names the FIFO message group (`tenant_id:<id>`, LLD 8.3), for
    # events whose consumers must see one aggregate's changes in order.
    fifo_key: str | None = None

    def __post_init__(self) -> None:
        if self.version < 1:
            raise ValueError(f"{self.type}: version must be 1 or more")
        if self.fifo_key is not None and self.fields.get(self.fifo_key) != "id":
            raise ValueError(f"{self.type}: fifo_key must name an id field of the payload")
        if not self.queues:
            raise ValueError(f"{self.type}: name at least one queue")
        if len(set(self.queues)) != len(self.queues):
            raise ValueError(f"{self.type}: a queue is named twice")
        if self.fifo_key is None and any(queue_spec(queue).fifo for queue in self.queues):
            raise ValueError(f"{self.type}: a FIFO queue needs a fifo_key for its message group")
        object.__setattr__(self, "fields", MappingProxyType(dict(self.fields)))

    def serialise(self, payload: Mapping[str, object]) -> SerialisedPayload:
        """The JSON form of `payload`; EventPayloadError if a field is missing, extra or of the wrong kind."""
        extra = sorted(set(payload) - set(self.fields))
        missing = sorted(set(self.fields) - set(payload))
        if extra or missing:
            raise EventPayloadError(
                f"{self.type} v{self.version} payload: fields outside the schema {extra}, missing {missing}"
            )
        return {name: self._value(name, kind, payload[name]) for name, kind in self.fields.items()}

    def _value(self, name: str, kind: FieldKind, value: object) -> PayloadValue:
        match kind:
            case "id" if isinstance(value, UUID):
                return str(value)
            case "time" if isinstance(value, datetime) and value.utcoffset() is not None:
                return value.astimezone(UTC).isoformat()
            case "code" if isinstance(value, str) and _CODE.fullmatch(value):
                return value
        raise EventPayloadError(f"{self.type} v{self.version} payload: {name} must be a {kind}")


def registry(*schemas: EventSchema) -> Mapping[tuple[str, int], EventSchema]:
    entries: dict[tuple[str, int], EventSchema] = {}
    for schema in schemas:
        key = (schema.type, schema.version)
        if key in entries:
            raise ValueError(f"{schema.type} v{schema.version} is registered twice")
        entries[key] = schema
    return MappingProxyType(entries)


# Backend LLD 8.2 evt-appointment_booked. `source` is the appointment's booking source as stored (Phase 1:
# bot or staff). The catalogue's branch joins when appointments carry one (data LLD 3, revision 0011), as v2.
APPOINTMENT_BOOKED: Final = EventSchema(
    type="appointment.booked",
    version=1,
    aggregate_type="appointment",
    fields={
        "appointment_id": "id",
        "patient_id": "id",
        "doctor_id": "id",
        "start": "time",
        "source": "code",
    },
    queues=("events-ordered",),
    fifo_key="appointment_id",
)

# A verified webhook stored in webhook_inbox and due for processing (P4-S04-T04; backend LLD 7.6, 8.4). The
# provider says which inbox queue's handler owns it; the body stays encrypted in the row.
WEBHOOK_RECEIVED: Final = EventSchema(
    type="webhook.received",
    version=1,
    aggregate_type="webhook_inbox",
    fields={"inbox_id": "id", "provider": "code"},
    queues=("inbox-messaging", "inbox-payments", "inbox-integration"),
)

# A contact's message stored for its conversation (E03-S02-T03; backend LLD 10.1). The assistant answers it
# (agent-turns); other handlers see it in order per conversation.
MESSAGE_RECEIVED: Final = EventSchema(
    type="message.received",
    version=1,
    aggregate_type="conversation",
    fields={"message_id": "id", "conversation_id": "id", "channel": "code", "sent_at": "time"},
    queues=("agent-turns", "events-ordered"),
    fifo_key="conversation_id",
)

# An outbound message moved forward (E03-S02-T03, P4-S07): `failed` starts the channel fallback.
MESSAGE_STATUS_CHANGED: Final = EventSchema(
    type="message.status_changed",
    version=1,
    aggregate_type="message",
    fields={"message_id": "id", "conversation_id": "id", "status": "code"},
    queues=("notifications", "events"),
)

EVENTS: Final = registry(APPOINTMENT_BOOKED, WEBHOOK_RECEIVED, MESSAGE_RECEIVED, MESSAGE_STATUS_CHANGED)


def event_schema(event_type: str, version: int) -> EventSchema:
    try:
        return EVENTS[(event_type, version)]
    except KeyError:
        raise UnregisteredEventError(f"event {event_type!r} v{version} is not registered") from None
