"""The webhook inbox: each provider event stored once, encrypted, then processed later and kept replayable
(P4-S04-T02, T04, T05; backend LLD 7.6, 8.4, 8.5; data LLD 3.17 and retention class RC-INT; ADR-209).

- The gateway stores each verified event with `store_once`: one row per (tenant, provider, provider event id),
  the body sealed with the tenant's data key, `ON CONFLICT DO NOTHING`, so a provider's retry is acknowledged
  again and processed never. The gateway role may only insert, so the row count says whether it was new.
- A row is announced for processing with a `webhook.received` event in the outbox (`announce`), in a tenant
  unit of work. The handler of the provider's inbox queue (`InboxHandler`) locks the row, opens its body and
  hands it to the provider's processor inside a savepoint. Success marks it `processed` (or `ignored`); a
  failure rolls the processor's writes back and counts an attempt with the error class, never its text. After
  MAX_ATTEMPTS the row is `failed`: it stays in the table, replayable by setting it back to `received`
  (P4-S06), and counted for its tenant (`failure_counts`, P4-S04-AC6).
- `purge` applies RC-INT: payloads are cleared 30 days after receipt (`purge_after`), and rows whose
  processing has ended are deleted after 90 days, so a provider event id is remembered far longer than
  Meta's 7-day retries (P4-S04-AC3: at least 8 days).
"""

import hashlib
import uuid
from collections.abc import Awaitable, Callable, Mapping, Sequence
from dataclasses import dataclass
from datetime import datetime, timedelta
from typing import Any, Final, Literal, cast

import structlog
from sqlalchemy import CursorResult, delete, func, select, update
from sqlalchemy.dialects.postgresql import insert

from clinic.db.models import WebhookInbox
from clinic.shared.crypto import Crypto, Field, TenantKeys
from clinic.shared.db.unit_of_work import UnitOfWork
from clinic.shared.events import WEBHOOK_RECEIVED
from clinic.shared.messaging.envelope import Envelope
from clinic.shared.observability import safe_exception_fields
from clinic.shared.outbox import DomainEvent

log = structlog.get_logger(__name__)

INBOX_PAYLOAD: Final = Field("webhook_inbox", "payload_ct")
PAYLOAD_DAYS: Final = 30  # RC-INT: payloads 30 days (data LLD 3.17 purge_after)
ROW_DAYS: Final = 90  # RC-INT: inbox rows with their provider event ids 90 days
MIN_DEDUPE_DAYS: Final = 8  # P4-S04-AC3: longer than Meta's 7-day retry window
MAX_ATTEMPTS: Final = 5  # the inbox queues' maxReceiveCount (backend LLD 8.4)
MAX_EVENT_ID_CHARS: Final = 255
MAX_EVENT_TYPE_CHARS: Final = 100
_MAX_ERROR_CHARS: Final = 200

type InboxProvider = Literal[
    "whatsapp", "telegram", "razorpay", "cashfree", "payu", "abdm", "his", "telephony"
]
type InboxStatus = Literal["received", "processing", "processed", "failed", "ignored"]
type Outcome = Literal["processed", "ignored"]

ENDED: Final = ("processed", "failed", "ignored")


@dataclass(frozen=True, slots=True, repr=False)
class InboundEvent:
    """One provider event, verified by the gateway. `body` is the provider's own bytes for this event."""

    provider: InboxProvider
    provider_event_id: str
    event_type: str | None
    body: bytes

    def __post_init__(self) -> None:
        if not 0 < len(self.provider_event_id) <= MAX_EVENT_ID_CHARS:
            raise ValueError(f"provider event id must be 1 to {MAX_EVENT_ID_CHARS} characters")
        if self.event_type is not None and not 0 < len(self.event_type) <= MAX_EVENT_TYPE_CHARS:
            raise ValueError(f"event type must be 1 to {MAX_EVENT_TYPE_CHARS} characters")


@dataclass(frozen=True, slots=True, repr=False)
class InboxItem:
    """A stored event as its processor sees it: the opened body and where it came from."""

    id: uuid.UUID
    provider: str
    provider_event_id: str
    event_type: str | None
    received_at: datetime
    body: bytes


type Processor = Callable[[UnitOfWork, InboxItem], Awaitable[Outcome]]


@dataclass(frozen=True, slots=True)
class PendingRow:
    id: uuid.UUID
    provider: str
    attempts: int


@dataclass(frozen=True, slots=True)
class ProviderFailures:
    provider: str
    failed: int
    last_failed_at: datetime | None


@dataclass(frozen=True, slots=True)
class PurgeCounts:
    payloads_cleared: int
    rows_deleted: int


class NoProcessorError(Exception):
    """No processor in this release handles the row's provider."""


class PayloadGoneError(Exception):
    """The row's body was purged before it was processed."""


async def store_once(uow: UnitOfWork, keys: TenantKeys, event: InboundEvent) -> uuid.UUID | None:
    """The new row's id, or None when the tenant already has this provider event (a provider retry)."""
    if keys.tenant_id != uow.context.tenant_id:
        raise ValueError("the keys belong to another tenant than the unit of work")
    row_id = uuid.uuid7()
    sealed = keys.seal(INBOX_PAYLOAD, row_id, event.body)
    statement = (
        insert(WebhookInbox)
        .values(
            id=row_id,
            tenant_id=uow.context.tenant_id,
            provider=event.provider,
            provider_event_id=event.provider_event_id,
            event_type=event.event_type,
            payload_ct=sealed.ciphertext,
            enc_key_version=sealed.key_version,
            payload_sha256=hashlib.sha256(event.body).digest(),
            purge_after=func.now() + timedelta(days=PAYLOAD_DAYS),
        )
        .on_conflict_do_nothing(constraint="uq_webhook_inbox_provider_event")
    )
    result = cast(CursorResult[Any], await uow.session.execute(statement))
    return row_id if result.rowcount == 1 else None


async def pending(uow: UnitOfWork, *, older_than: timedelta, limit: int) -> Sequence[PendingRow]:
    """Rows still `received` that arrived at least `older_than` ago, oldest first."""
    rows = await uow.session.execute(
        select(WebhookInbox.id, WebhookInbox.provider, WebhookInbox.attempts)
        .where(WebhookInbox.status == "received", WebhookInbox.received_at <= func.now() - older_than)
        .order_by(WebhookInbox.received_at)
        .limit(limit)
    )
    return [PendingRow(row.id, row.provider, row.attempts) for row in rows]


def announce(uow: UnitOfWork, rows: Sequence[PendingRow]) -> None:
    """Stage one `webhook.received` event per row; they are published once the unit of work commits."""
    for row in rows:
        uow.outbox.add(
            DomainEvent.of(WEBHOOK_RECEIVED, row.id, {"inbox_id": row.id, "provider": row.provider})
        )


class InboxHandler:
    """The queue handler for `webhook.received` on one inbox queue (`clinic.shared.messaging.subscriptions`).

    `processors` maps each provider this queue owns to its processor. Processing is once per row whatever the
    number of announcements: the row is locked, and a row whose processing has ended is left alone.
    """

    def __init__(self, crypto: Crypto, processors: Mapping[str, Processor]) -> None:
        self._crypto = crypto
        self._processors = processors

    async def __call__(self, envelope: Envelope, uow: UnitOfWork) -> None:
        if envelope.payload.get("provider") not in self._processors:
            return  # another inbox queue's provider: its own handler processes the row
        inbox_id = uuid.UUID(str(envelope.payload["inbox_id"]))
        row = await uow.session.scalar(
            select(WebhookInbox).where(WebhookInbox.id == inbox_id).with_for_update()
        )
        if row is None or row.status not in ("received", "processing"):
            return
        # Read first: a rolled-back savepoint may expire the row, and an async session does not reload it.
        pending_row = PendingRow(row.id, row.provider, row.attempts)
        try:
            async with uow.session.begin_nested():
                outcome = await self._process(uow, row)
        except Exception as exc:
            await self._record_failure(uow, pending_row, exc)
            return
        await uow.session.execute(
            update(WebhookInbox)
            .where(WebhookInbox.id == row.id)
            .values(status=outcome, processed_at=func.now(), last_error=None)
        )

    async def _process(self, uow: UnitOfWork, row: WebhookInbox) -> Outcome:
        processor = self._processors.get(row.provider)
        if processor is None:
            raise NoProcessorError
        if row.payload_ct is None:
            raise PayloadGoneError
        keys = await self._crypto.keys(uow.context)
        body = keys.open(INBOX_PAYLOAD, row.id, row.payload_ct)
        item = InboxItem(row.id, row.provider, row.provider_event_id, row.event_type, row.received_at, body)
        return await processor(uow, item)

    @staticmethod
    async def _record_failure(uow: UnitOfWork, row: PendingRow, exc: Exception) -> None:
        attempts = row.attempts + 1
        status: InboxStatus = "failed" if attempts >= MAX_ATTEMPTS else "received"
        await uow.session.execute(
            update(WebhookInbox)
            .where(WebhookInbox.id == row.id)
            .values(
                attempts=attempts,
                status=status,
                last_error=type(exc).__name__[:_MAX_ERROR_CHARS],
                processed_at=func.now() if status == "failed" else None,
            )
        )
        log.warning(
            "inbox_event_failed" if status == "failed" else "inbox_event_retry",
            inbox_id=str(row.id),
            provider=row.provider,
            attempts=attempts,
            **safe_exception_fields(exc),
        )


async def purge(uow: UnitOfWork) -> PurgeCounts:
    """RC-INT for the tenant of `uow`: clear payloads past `purge_after` (except rows still to process) and
    delete rows whose processing ended more than ROW_DAYS ago."""
    cleared = cast(
        CursorResult[Any],
        await uow.session.execute(
            update(WebhookInbox)
            .where(
                WebhookInbox.payload_ct.is_not(None),
                WebhookInbox.purge_after <= func.now(),
                WebhookInbox.status.in_(ENDED),
            )
            .values(payload_ct=None, enc_key_version=None)
        ),
    )
    deleted = cast(
        CursorResult[Any],
        await uow.session.execute(
            delete(WebhookInbox).where(
                WebhookInbox.status.in_(ENDED),
                WebhookInbox.received_at < func.now() - timedelta(days=max(ROW_DAYS, MIN_DEDUPE_DAYS)),
            )
        ),
    )
    return PurgeCounts(payloads_cleared=cleared.rowcount, rows_deleted=deleted.rowcount)


async def failure_counts(uow: UnitOfWork) -> Sequence[ProviderFailures]:
    """Failed rows of the tenant of `uow`, per provider (P4-S04-AC6)."""
    rows = await uow.session.execute(
        select(WebhookInbox.provider, func.count(), func.max(WebhookInbox.processed_at))
        .where(WebhookInbox.status == "failed")
        .group_by(WebhookInbox.provider)
        .order_by(WebhookInbox.provider)
    )
    return [ProviderFailures(provider, count, last) for provider, count, last in rows]
