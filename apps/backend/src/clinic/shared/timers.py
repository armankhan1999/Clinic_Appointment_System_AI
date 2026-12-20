"""One-off timers: work due once, at one moment, for one item (P4-S08-T02, P4-S08-AC2; backend LLD 8.5).

A use case sets a timer in the transaction of the change that starts the clock, so the timer exists if and
only if the change does. `timers.fire_due` runs every minute for each tenant and fires what is due, oldest
first: it claims each row and writes the event that carries it to its handler in one transaction, so a timer
that fell due while nothing ran fires once when the scheduler is back. The handler's work and the row's
`done` commit together, and a timer cancelled after it fired is not run.

A claim is a lease (revision 0031): when the event is lost or its message ends in the dead-letter queue, the
row would stay `claimed` for ever. fire_due claims such a row again once its lease (TIMER_LEASE_SECONDS) has
run out, the oldest claim first and before new due timers, and marks it `failed` for a person to look at
after MAX_TRIES claims. A late copy of an earlier event finds the row `done` and does nothing.

Only kinds with a handler are fired. A due timer of another kind stays due and fires with the release that
brings its handler.
"""

from collections.abc import Awaitable, Callable, Mapping
from dataclasses import dataclass
from datetime import datetime, timedelta
from typing import Final
from uuid import UUID

import structlog
from sqlalchemy import func, select, update
from sqlalchemy.dialects.postgresql import insert

from clinic.db.models import ScheduledJob
from clinic.shared.db import UnitOfWork
from clinic.shared.db.purge import delete_old
from clinic.shared.events import TIMER_FIRED
from clinic.shared.jobs import Every, Job
from clinic.shared.messaging.envelope import Envelope
from clinic.shared.messaging.subscriptions import Subscription
from clinic.shared.outbox import DomainEvent

log = structlog.get_logger(__name__)

# Fired per tenant and minute at most; after a long downtime the rest follow a minute later, oldest first.
FIRE_LIMIT: Final = 500
ENDED_KEPT: Final = timedelta(days=7)  # data LLD 3.17
MAX_TRIES: Final = 3
DEFAULT_LEASE: Final = timedelta(seconds=900)


@dataclass(frozen=True, slots=True)
class Timer:
    """A row of `scheduled_jobs` that fell due."""

    kind: str
    branch_id: UUID | None
    subject_type: str
    subject_id: UUID
    due_at: datetime


type TimerWork = Callable[[Timer, UnitOfWork], Awaitable[None]]


async def set_timer(
    uow: UnitOfWork,
    *,
    kind: str,
    subject_type: str,
    subject_id: UUID,
    due_at: datetime,
    key: str,
    branch_id: UUID | None = None,
) -> None:
    """Set a timer with the change in `uow`. `key` names it within the tenant: set again, it stays as it is.
    `kind` is one of revision 0004's kinds; `due_at` is in UTC (clock.py)."""
    await uow.session.execute(
        insert(ScheduledJob)
        .values(
            tenant_id=uow.context.tenant_id,
            job_kind=kind,
            branch_id=branch_id,
            subject_type=subject_type,
            subject_id=subject_id,
            due_at=due_at,
            idempotency_key=key,
        )
        .on_conflict_do_nothing(constraint="uq_scheduled_jobs_idempotency")
    )


async def cancel_timer(uow: UnitOfWork, key: str) -> bool:
    """The subject is resolved. False when the timer's work is already done, or there is no such timer."""
    cancelled = await uow.session.scalar(
        update(ScheduledJob)
        .where(ScheduledJob.idempotency_key == key, ScheduledJob.status.in_(("scheduled", "claimed")))
        .values(status="cancelled")
        .returning(ScheduledJob.id)
    )
    return cancelled is not None


class UnknownTimerError(Exception):
    """The message names no timer of this tenant, or a kind that this release does not handle."""


class Timers:
    """The handlers of each timer kind, the job that fires due timers and the subscription that runs them."""

    def __init__(self, handlers: Mapping[str, TimerWork], *, lease: timedelta = DEFAULT_LEASE) -> None:
        """`lease` comes from TIMER_LEASE_SECONDS (WorkerSettings.timer_lease_seconds)."""
        self._handlers = dict(handlers)
        self._lease = lease

    @property
    def job(self) -> Job:
        # Compliance: the rights-request and breach clocks run for a suspended tenant too (D-72). What a timer
        # may send a patient is for its handler to decide.
        return Job("timers.fire_due", Every(minutes=1), "compliance", self.fire_due)

    @property
    def subscription(self) -> Subscription:
        return Subscription("timers.run", "jobs", (TIMER_FIRED,), self.run)

    async def fire_due(self, uow: UnitOfWork, now: datetime) -> int:
        """Two runs at once share the rows out: each skips the rows that the other holds."""
        if not self._handlers:
            return 0
        expired = (
            await uow.session.scalars(
                select(ScheduledJob)
                .where(
                    ScheduledJob.status == "claimed",
                    ScheduledJob.claimed_at <= now - self._lease,
                    ScheduledJob.job_kind.in_(self._handlers),
                )
                .order_by(ScheduledJob.claimed_at, ScheduledJob.id)
                .limit(FIRE_LIMIT)
                .with_for_update(skip_locked=True)
            )
        ).all()
        claimed = 0
        for row in expired:
            if row.attempts >= MAX_TRIES:
                row.status, row.last_error = "failed", f"no run finished after {row.attempts} claims"
                log.warning("timer_failed", kind=row.job_kind, attempts=row.attempts)
            else:
                self._claim(uow, row, now)
                claimed += 1
        if len(expired) == FIRE_LIMIT:
            return claimed
        due = (
            await uow.session.scalars(
                select(ScheduledJob)
                .where(
                    ScheduledJob.status == "scheduled",
                    ScheduledJob.due_at <= now,
                    ScheduledJob.job_kind.in_(self._handlers),
                )
                .order_by(ScheduledJob.due_at, ScheduledJob.id)
                .limit(FIRE_LIMIT - len(expired))
                .with_for_update(skip_locked=True)
            )
        ).all()
        for row in due:
            self._claim(uow, row, now)
        return claimed + len(due)

    @staticmethod
    def _claim(uow: UnitOfWork, row: ScheduledJob, now: datetime) -> None:
        row.status, row.claimed_at = "claimed", now
        row.attempts += 1
        uow.outbox.add(DomainEvent.of(TIMER_FIRED, row.id, {"scheduled_job_id": row.id}))

    async def run(self, envelope: Envelope, uow: UnitOfWork) -> None:
        """The handler of `timer.fired`. It raises when the work fails, and the queue tries it again."""
        timer_id = UUID(str(envelope.payload["scheduled_job_id"]))
        row = await uow.session.scalar(
            select(ScheduledJob).where(ScheduledJob.id == timer_id).with_for_update()
        )
        work = None if row is None else self._handlers.get(row.job_kind)
        if row is None or work is None:
            raise UnknownTimerError
        if row.status != "claimed":
            log.info("timer_not_run", kind=row.job_kind, status=row.status)
            return
        await work(Timer(row.job_kind, row.branch_id, row.subject_type, row.subject_id, row.due_at), uow)
        row.status = "done"


async def purge_ended(uow: UnitOfWork, now: datetime) -> int:
    """The job `timers.purge`. A `failed` row stays for a person to look at; a row has no end time, so a timer
    counts as ended when it was claimed or, never claimed, when it was due."""
    ended_at = func.coalesce(ScheduledJob.claimed_at, ScheduledJob.due_at)
    return await delete_old(
        uow.session,
        ScheduledJob,
        ScheduledJob.status.in_(("done", "cancelled")),
        ended_at < now - ENDED_KEPT,
    )
