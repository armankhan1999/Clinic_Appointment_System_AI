"""Shared pieces of the messaging unit tests: a clock, a session that reaches no database, and event rows."""

import json
from collections.abc import Callable, Mapping
from datetime import UTC, datetime
from typing import Any, ClassVar
from uuid import UUID, uuid7

from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from clinic.db.models import OutboxEvent

TENANT_A = UUID("00000000-0000-7000-8000-00000000000a")
TENANT_B = UUID("00000000-0000-7000-8000-00000000000b")
OCCURRED = datetime(2027, 1, 14, 4, 31, 7, 120000, tzinfo=UTC)


class FakeClock:
    def __init__(self) -> None:
        self.now = 1000.0

    def __call__(self) -> float:
        return self.now


class OfflineSession(AsyncSession):
    """A real session and transaction whose statements go nowhere, so a unit of work needs no database.

    What consumers do against Postgres is in tests/integration/test_consumer_tenancy.py and
    test_consumer_dedupe.py.
    """

    seen_before: ClassVar[bool] = False  # what `consumed_events` says of every event

    async def execute(self, *_args: Any, **_kwargs: Any) -> Any:
        return None

    async def scalar(self, *_args: Any, **_kwargs: Any) -> Any:
        """The consumer's claim: the event's id the first time, nothing when the row is there already."""
        return None if self.seen_before else TENANT_A


def offline_sessions() -> async_sessionmaker[AsyncSession]:
    return async_sessionmaker(class_=OfflineSession)


def outbox_row(
    tenant_id: UUID = TENANT_A, *, appointment: UUID | None = None, payload: Mapping[str, str] | None = None
) -> OutboxEvent:
    """A committed `appointment.booked` row as the relay reads it, with the FIFO group the writer gives it."""
    appointment = appointment or uuid7()
    event_id = uuid7()
    return OutboxEvent(
        id=event_id,
        tenant_id=tenant_id,
        event_type="appointment.booked",
        event_version=1,
        aggregate_type="appointment",
        aggregate_id=appointment,
        payload=dict(payload) if payload is not None else {"appointment_id": str(appointment)},
        idempotency_key=str(event_id),
        fifo_group=f"{tenant_id}:{appointment}",
        trace_context=None,
        occurred_at=OCCURRED,
    )


def large_payload(kilobytes: int = 300) -> dict[str, str]:
    """Synthetic ids adding up to at least `kilobytes` of JSON."""
    payload = {"appointment_id": str(uuid7())}
    while len(json.dumps(payload)) < kilobytes * 1024:
        payload.update({f"slot_{len(payload) + n:06}_id": str(uuid7()) for n in range(500)})
    return payload


def log_events(captured: str) -> list[dict[str, Any]]:
    return [json.loads(line) for line in captured.splitlines() if line.startswith("{")]


class NothingDue:
    """An outbox relay with nothing to publish, for tests of the worker that are not about the outbox."""

    async def publish_due(self, *, stopping: Callable[[], bool]) -> int:
        return 0

    async def overdue(self, seconds: float) -> int:
        return 0
