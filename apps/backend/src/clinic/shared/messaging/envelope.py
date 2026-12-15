"""The queue message envelope and its mandatory tenant attribute (P2-S03-T03; backend LLD 6.3, 8.1, 8.3;
CTL-17).

Every message built from an outbox row carries a `tenant_id` message attribute copied from
`outbox_events.tenant_id`, and the same tenant in its body. A consumer takes the tenant from the attribute
only, and only in canonical UUID form; the body must agree with it (CTL-17), or the message is refused.
"""

import json
from collections.abc import Mapping
from dataclasses import dataclass
from datetime import datetime
from typing import Final, Literal
from uuid import UUID

from clinic.db.models import OutboxEvent
from clinic.shared.events import PayloadValue
from clinic.shared.messaging.queue import OutgoingMessage

TENANT_ID_ATTRIBUTE: Final = "tenant_id"
EVENT_TYPE_ATTRIBUTE: Final = "event_type"

type TenantProblem = Literal["absent", "invalid", "mismatch"]


class MessageTenantError(ValueError):
    """The message names no tenant that may be trusted. Never echoes the value it found."""

    def __init__(self, problem: TenantProblem) -> None:
        super().__init__(f"queue message tenant is {problem}")
        self.problem: TenantProblem = problem


class MalformedEnvelopeError(ValueError):
    """The body is not an envelope. Names the part that failed, never its value."""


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
    """The message the relay sends for a committed outbox row (LLD 8.3); the tenant is the row's own."""
    if row.tenant_id is None:
        raise ValueError("an outbox row without a tenant never becomes a message")
    if row.occurred_at is None:
        raise ValueError("an outbox row is sent only once committed (occurred_at is set by the database)")
    body = {
        "event_id": str(row.id),
        "type": row.event_type,
        "version": row.event_version,
        "tenant_id": str(row.tenant_id),
        "occurred_at": row.occurred_at.isoformat(),
        "aggregate": {"type": row.aggregate_type, "id": str(row.aggregate_id)},
        "traceparent": row.trace_context,
        "payload": row.payload,
    }
    return OutgoingMessage(
        body=json.dumps(body, separators=(",", ":"), sort_keys=True),
        attributes={TENANT_ID_ATTRIBUTE: str(row.tenant_id), EVENT_TYPE_ATTRIBUTE: row.event_type},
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


def parse_envelope(body: str) -> Envelope:
    try:
        document = json.loads(body)
    except ValueError:
        raise MalformedEnvelopeError("envelope body is not JSON") from None
    if not isinstance(document, dict):
        raise MalformedEnvelopeError("envelope body is not a JSON object")
    aggregate = document.get("aggregate")
    if not isinstance(aggregate, dict):
        raise MalformedEnvelopeError("envelope aggregate is missing or invalid")
    event_type, aggregate_type = document.get("type"), aggregate.get("type")
    version, traceparent = document.get("version"), document.get("traceparent")
    if not isinstance(version, int) or isinstance(version, bool) or version < 1:
        raise MalformedEnvelopeError("envelope version is missing or invalid")
    if traceparent is not None and not isinstance(traceparent, str):
        raise MalformedEnvelopeError("envelope traceparent is invalid")
    return Envelope(
        event_id=_require(_canonical_uuid(document.get("event_id")), "event_id"),
        type=_require(event_type if isinstance(event_type, str) and event_type else None, "type"),
        version=version,
        tenant_id=_require(_canonical_uuid(document.get("tenant_id")), "tenant_id"),
        occurred_at=_require(_aware(document.get("occurred_at")), "occurred_at"),
        aggregate_type=_require(
            aggregate_type if isinstance(aggregate_type, str) and aggregate_type else None, "aggregate type"
        ),
        aggregate_id=_require(_canonical_uuid(aggregate.get("id")), "aggregate id"),
        traceparent=traceparent,
        payload=_require(_payload(document.get("payload")), "payload"),
    )
