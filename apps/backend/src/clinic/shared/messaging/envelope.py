"""The queue message envelope and its mandatory attributes (P2-S03-T03, P4-S02-T03; backend LLD 6.3, 8.1,
8.3; CTL-17, CTL-18).

Every message built from an outbox row carries a `tenant_id` message attribute copied from
`outbox_events.tenant_id`, and the same tenant in its body. A consumer takes the tenant from the attribute
only, and only in canonical UUID form; the body must agree with it (CTL-17), or the message is refused.

Every message also carries `event_type` and `schema_version`, so a consumer knows whether it understands the
message before it reads the payload, and `handler`, the one handler this copy of the event is for
(`addressed`). An envelope too large for a message is stored whole in the object store,
under its tenant's prefix, and the message carries only its header and the object's key (`pointer_message`).
"""

import json
import re
from collections.abc import Mapping
from dataclasses import dataclass, replace
from datetime import datetime
from typing import Final, Literal
from uuid import UUID

from clinic.db.models import OutboxEvent
from clinic.shared.events import PayloadValue
from clinic.shared.messaging.queue import OutgoingMessage
from clinic.shared.object_store import ObjectKey

TENANT_ID_ATTRIBUTE: Final = "tenant_id"
EVENT_TYPE_ATTRIBUTE: Final = "event_type"
SCHEMA_VERSION_ATTRIBUTE: Final = "schema_version"
HANDLER_ATTRIBUTE: Final = "handler"
# Bounds what one message can make a worker hold in memory; 16 times the message limit.
MAX_STORED_ENVELOPE_BYTES: Final = 4 * 1024 * 1024

_VERSION: Final = re.compile(r"[1-9][0-9]{0,8}")
_POINTER_FIELD: Final = "payload_object_key"
_STORED_CONTEXT: Final = "messages"

type TenantProblem = Literal["absent", "invalid", "mismatch"]
type EventSchemaKey = tuple[str, int]  # event type and schema version, as the event registry keys them


class MessageTenantError(ValueError):
    """The message names no tenant that may be trusted. Never echoes the value it found."""

    def __init__(self, problem: TenantProblem) -> None:
        super().__init__(f"queue message tenant is {problem}")
        self.problem: TenantProblem = problem


class MalformedEnvelopeError(ValueError):
    """The body is not an envelope. Names the part that failed, never its value."""


@dataclass(frozen=True, slots=True)
class EnvelopeHeader:
    """What every message's body says, whatever its payload's version and wherever its envelope is."""

    event_id: UUID
    type: str
    version: int
    tenant_id: UUID


@dataclass(frozen=True, slots=True)
class Envelope:
    event_id: UUID
    type: str
    version: int
    tenant_id: UUID
    occurred_at: datetime
    aggregate_type: str
    aggregate_id: UUID
    traceparent: str | None
    payload: Mapping[str, PayloadValue]  # ids, codes and times (shared/events.py)


def outbox_message(row: OutboxEvent) -> OutgoingMessage:
    """The message for a committed outbox row (LLD 8.3); the tenant is the row's own."""
    if row.occurred_at is None:
        raise ValueError("an outbox row is sent only once committed (occurred_at is set by the database)")
    return _message(
        row,
        {
            "occurred_at": row.occurred_at.isoformat(),
            "aggregate": {"type": row.aggregate_type, "id": str(row.aggregate_id)},
            "traceparent": row.trace_context,
            "payload": row.payload,
        },
    )


def pointer_message(row: OutboxEvent) -> OutgoingMessage:
    """The message for a row whose envelope is stored under `payload_key` (P4-S02-AC5)."""
    return _message(row, {_POINTER_FIELD: str(payload_key(row.tenant_id, row.id))})


def addressed(message: OutgoingMessage, handler: str) -> OutgoingMessage:
    """The copy of an event's message for one handler.

    The group and the deduplication id are the handler's own: within a shared group, a message that one
    handler cannot process would hold up the others, and SQS would drop the copies after the first.
    """
    return replace(
        message,
        attributes={**message.attributes, HANDLER_ATTRIBUTE: handler},
        group_id=message.group_id and f"{message.group_id}:{handler}",
        deduplication_id=message.deduplication_id and f"{message.deduplication_id}:{handler}",
    )


def payload_key(tenant_id: UUID, event_id: UUID) -> ObjectKey:
    """Where an event's envelope is stored. One object per event, so publishing it again changes nothing."""
    return ObjectKey(tenant_id, _STORED_CONTEXT, event_id)


def _message(row: OutboxEvent, content: Mapping[str, object]) -> OutgoingMessage:
    if row.tenant_id is None:
        raise ValueError("an outbox row without a tenant never becomes a message")
    body = {
        "event_id": str(row.id),
        "type": row.event_type,
        "version": row.event_version,
        "tenant_id": str(row.tenant_id),
        **content,
    }
    return OutgoingMessage(
        body=json.dumps(body, separators=(",", ":"), sort_keys=True),
        attributes={
            TENANT_ID_ATTRIBUTE: str(row.tenant_id),
            EVENT_TYPE_ATTRIBUTE: row.event_type,
            SCHEMA_VERSION_ATTRIBUTE: str(row.event_version),
        },
        group_id=row.fifo_group,
        deduplication_id=str(row.id),
    )


def _canonical_uuid(value: object) -> UUID | None:
    if not isinstance(value, str):
        return None
    try:
        parsed = UUID(value)
    except ValueError:
        return None
    # UUID() also accepts braces, a urn: prefix, upper case and no hyphens; only one spelling is trusted.
    if str(parsed) != value or parsed.int == 0:
        return None
    return parsed


def message_tenant(attributes: Mapping[str, str]) -> UUID:
    """The tenant named by the message's `tenant_id` attribute; MessageTenantError when absent or invalid."""
    if TENANT_ID_ATTRIBUTE not in attributes:
        raise MessageTenantError("absent")
    tenant = _canonical_uuid(attributes[TENANT_ID_ATTRIBUTE])
    if tenant is None:
        raise MessageTenantError("invalid")
    return tenant


def message_schema(attributes: Mapping[str, str]) -> EventSchemaKey | None:
    """The event type and schema version the attributes name; None when either is absent or not plain."""
    event_type = attributes.get(EVENT_TYPE_ATTRIBUTE)
    version = attributes.get(SCHEMA_VERSION_ATTRIBUTE)
    if not event_type or version is None or not _VERSION.fullmatch(version):
        return None
    return event_type, int(version)


def _require[T](value: T | None, part: str) -> T:
    if value is None:
        raise MalformedEnvelopeError(f"envelope {part} is missing or invalid")
    return value


def _aware(value: object) -> datetime | None:
    if not isinstance(value, str):
        return None
    try:
        parsed = datetime.fromisoformat(value)
    except ValueError:
        return None
    return parsed if parsed.utcoffset() is not None else None


def _payload(value: object) -> dict[str, PayloadValue] | None:
    if not isinstance(value, dict):
        return None
    if not all(isinstance(key, str) and isinstance(item, str) for key, item in value.items()):
        return None
    return dict(value)


def parse_document(body: str | bytes) -> Mapping[str, object]:
    try:
        document = json.loads(body)
    except ValueError, RecursionError:  # RecursionError: nested deeper than the parser goes
        raise MalformedEnvelopeError("envelope body is not JSON") from None
    if not isinstance(document, dict):
        raise MalformedEnvelopeError("envelope body is not a JSON object")
    return document


def parse_header(document: Mapping[str, object]) -> EnvelopeHeader:
    event_type, version = document.get("type"), document.get("version")
    if not isinstance(version, int) or isinstance(version, bool) or version < 1:
        raise MalformedEnvelopeError("envelope version is missing or invalid")
    return EnvelopeHeader(
        event_id=_require(_canonical_uuid(document.get("event_id")), "event_id"),
        type=_require(event_type if isinstance(event_type, str) and event_type else None, "type"),
        version=version,
        tenant_id=_require(_canonical_uuid(document.get("tenant_id")), "tenant_id"),
    )


def parse_envelope(body: str) -> Envelope:
    document = parse_document(body)
    return read_envelope(document, parse_header(document))


def read_envelope(document: Mapping[str, object], header: EnvelopeHeader) -> Envelope:
    """The whole envelope of a message that carries its payload; `header` is the document's own."""
    aggregate = document.get("aggregate")
    if not isinstance(aggregate, dict):
        raise MalformedEnvelopeError("envelope aggregate is missing or invalid")
    aggregate_type, traceparent = aggregate.get("type"), document.get("traceparent")
    if traceparent is not None and not isinstance(traceparent, str):
        raise MalformedEnvelopeError("envelope traceparent is invalid")
    return Envelope(
        event_id=header.event_id,
        type=header.type,
        version=header.version,
        tenant_id=header.tenant_id,
        occurred_at=_require(_aware(document.get("occurred_at")), "occurred_at"),
        aggregate_type=_require(
            aggregate_type if isinstance(aggregate_type, str) and aggregate_type else None, "aggregate type"
        ),
        aggregate_id=_require(_canonical_uuid(aggregate.get("id")), "aggregate id"),
        traceparent=traceparent,
        payload=_require(_payload(document.get("payload")), "payload"),
    )


def stored_envelope_key(document: Mapping[str, object], header: EnvelopeHeader) -> ObjectKey | None:
    """The object that holds this message's envelope, or None when the message carries it itself.

    The key must be the one this tenant's event is stored under, so a message can never point at anything
    else: a key of another tenant is a tenant mismatch, any other key is malformed.
    """
    if _POINTER_FIELD not in document:
        return None
    text = document[_POINTER_FIELD]
    try:
        key = ObjectKey.parse(text if isinstance(text, str) else "")
    except ValueError:
        raise MalformedEnvelopeError("envelope object key is invalid") from None
    if key.tenant_id != header.tenant_id:
        raise MessageTenantError("mismatch")
    if key != payload_key(header.tenant_id, header.event_id) or "payload" in document:
        raise MalformedEnvelopeError("envelope object key is not the event's own")
    return key


def parse_stored_envelope(data: bytes, header: EnvelopeHeader) -> Envelope:
    """The envelope read from the object store, once it is shown to be the one the message announced."""
    document = parse_document(data)
    stored = parse_header(document)
    if stored.tenant_id != header.tenant_id:
        raise MessageTenantError("mismatch")
    if stored != header:
        raise MalformedEnvelopeError("stored envelope is another event's")
    return read_envelope(document, stored)
