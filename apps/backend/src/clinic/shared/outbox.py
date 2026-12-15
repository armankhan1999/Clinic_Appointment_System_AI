"""The transactional outbox writer (backend LLD 6.6, 8.1; data LLD 3.17; ADR-208; P4-S01).

A use case records what happened by adding a domain event to its unit of work (`uow.outbox.add(event)`). The
row is inserted into `outbox_events` in the same transaction as the business change, so an event exists if
and only if the change committed (P4-S01-AC1). The relay publishes committed rows later (LLD 8.3).

The row's tenant is the unit of work's, never the caller's: a DomainEvent has no tenant field, and the
row-level security policy on `outbox_events` refuses any other tenant (data LLD 2.5, template T1).
"""

from __future__ import annotations

import uuid
from collections.abc import Mapping
from dataclasses import dataclass
from types import MappingProxyType
from typing import Final

from opentelemetry.trace.propagation.tracecontext import TraceContextTextMapPropagator
from sqlalchemy.ext.asyncio import AsyncSession

from clinic.db.models import OutboxEvent
from clinic.shared.events import EventPayloadError, EventSchema, event_schema
from clinic.shared.tenancy import TenantContext

_TRACE_CONTEXT: Final = TraceContextTextMapPropagator()
_TRACEPARENT: Final = "traceparent"


@dataclass(frozen=True, slots=True)
class DomainEvent:
    """One registered event (shared/events.py). Construction checks the type, version and payload."""

    type: str
    version: int
    aggregate_type: str
    aggregate_id: uuid.UUID
    payload: Mapping[str, object]  # ids, codes and times; never names, phones or clinical text

    def __post_init__(self) -> None:
        schema = event_schema(self.type, self.version)
        if self.aggregate_type != schema.aggregate_type:
            raise EventPayloadError(
                f"{self.type} v{self.version}: aggregate must be {schema.aggregate_type!r}"
            )
        schema.serialise(self.payload)
        object.__setattr__(self, "payload", MappingProxyType(dict(self.payload)))

    @classmethod
    def of(cls, schema: EventSchema, aggregate_id: uuid.UUID, payload: Mapping[str, object]) -> DomainEvent:
        return cls(schema.type, schema.version, schema.aggregate_type, aggregate_id, payload)


def current_traceparent() -> str | None:
    """The W3C traceparent of the current span, or None when no valid span is active (no SDK yet, P5-S01)."""
    carrier: dict[str, str] = {}
    _TRACE_CONTEXT.inject(carrier)
    return carrier.get(_TRACEPARENT)


class OutboxWriter:
    """Stages `outbox_events` rows in the unit of work's session; they flush and commit with the change."""

    def __init__(self, session: AsyncSession, ctx: TenantContext) -> None:
        self._session = session
        self._ctx = ctx

    def add(self, event: DomainEvent) -> uuid.UUID:
        """Stage one row and return its event id, which is also its idempotency key (data LLD 3.17)."""
        schema = event_schema(event.type, event.version)
        payload = schema.serialise(event.payload)
        event_id = uuid.uuid7()
        fifo_group = None
        if schema.fifo_key is not None:
            fifo_group = f"{self._ctx.tenant_id}:{payload[schema.fifo_key]}"
        self._session.add(
            OutboxEvent(
                id=event_id,
                tenant_id=self._ctx.tenant_id,
                event_type=event.type,
                event_version=event.version,
                aggregate_type=event.aggregate_type,
                aggregate_id=event.aggregate_id,
                payload=payload,
                idempotency_key=str(event_id),
                fifo_group=fifo_group,
                trace_context=current_traceparent(),
            )
        )
        return event_id
