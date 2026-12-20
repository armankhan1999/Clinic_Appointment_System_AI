"""Recurring jobs: what they are, when they are due and for whom, and how one runs (backend LLD 8.5;
P4-S03-T02, P2-S09-T01).

The scheduler's leader calls `JobScheduler.tick` every 30 seconds. For each tenant it records a run of every
job whose window has begun, in one transaction with the outbox event that starts the run, so a run is started
if and only if it is recorded, and the unique key of `platform.job_runs` starts each window once, whoever
leads. The worker's `JobRunner` then does the run in one unit of work of that tenant.

A window that nobody saw begin is started by the first tick after it. Older windows are not made up: after a
day without a scheduler a daily job runs once. One-off work that must not be missed is a timer (timers.py).

Suspended tenants (D-72) keep `compliance` jobs and reminders for appointments already booked, which is what
`reminder` means; a job that would offer a patient anything else is `patient_facing`.
"""

import re
from collections.abc import Awaitable, Callable, Iterable, Sequence
from dataclasses import dataclass
from datetime import UTC, datetime, time, timedelta
from typing import Final, Literal, Protocol
from uuid import UUID
from zoneinfo import ZoneInfo

import structlog
from sqlalchemy import func, select

from clinic.shared.clock import to_local, to_utc
from clinic.shared.db import POOLED_ROUTE, DbRouter, UnitOfWork, is_database_unreachable
from clinic.shared.db.due_tenants import ScheduledTenant, scheduled_tenants
from clinic.shared.db.job_runs import JobRuns
from clinic.shared.events import JOB_RUN_STARTED, MAINTENANCE_RUN_STARTED, EventSchema
from clinic.shared.messaging.envelope import Envelope
from clinic.shared.messaging.subscriptions import DatabaseRole, Subscription
from clinic.shared.observability import bind_entry_point, new_request_id, safe_exception_fields
from clinic.shared.outbox import DomainEvent
from clinic.shared.tenancy import Actor, TenantContext, tenant_scope

log = structlog.get_logger(__name__)

type JobCategory = Literal["compliance", "reminder", "patient_facing"]
# The unit of work of one tenant and the database's time when the run began; returns how many rows it changed.
type JobWork = Callable[[UnitOfWork, datetime], Awaitable[int]]

_NAME: Final = re.compile(r"[a-z][a-z0-9_.]{0,99}")  # job_runs.job_name
_ACTOR: Final = Actor(kind="system", audit_id="scheduler")
_KEPT_WHEN_SUSPENDED: Final = frozenset({"compliance", "reminder"})


class Schedule(Protocol):
    def window(self, now: datetime, zone: ZoneInfo) -> datetime:
        """The start of the latest window that has begun by `now`, in UTC."""
        ...


@dataclass(frozen=True, slots=True)
class Every:
    minutes: int

    def __post_init__(self) -> None:
        if self.minutes < 1:
            raise ValueError("a job runs at most once a minute")

    def window(self, now: datetime, zone: ZoneInfo) -> datetime:
        seconds = self.minutes * 60
        return datetime.fromtimestamp(now.timestamp() // seconds * seconds, UTC)


@dataclass(frozen=True, slots=True)
class Daily:
    """Once for each local day of the tenant, from `at` on that day. The window is the day itself, so a
    release that moves `at` does not run the job twice that day."""

    at: time

    def window(self, now: datetime, zone: ZoneInfo) -> datetime:
        day = to_local(now, zone).date()
        if to_utc(day, self.at, zone) > now:
            day -= timedelta(days=1)
        return to_utc(day, time.min, zone)


@dataclass(frozen=True, slots=True)
class OnPlatform:
    """Work on a table of the platform schema, whose name the worker knows only from its settings: `make`
    builds the work for that schema."""

    make: Callable[[str], JobWork]


@dataclass(frozen=True, slots=True)
class Job:
    name: str
    schedule: Schedule
    category: JobCategory
    work: JobWork | OnPlatform
    role: DatabaseRole = "app"

    def __post_init__(self) -> None:
        if not _NAME.fullmatch(self.name):
            raise ValueError("a job's name must be 1 to 100 lower-case letters, digits, '.' or '_'")

    def runs_for(self, tenant_status: str) -> bool:
        return tenant_status == "active" or (
            tenant_status == "suspended" and self.category in _KEPT_WHEN_SUSPENDED
        )


def jobs(*items: Job) -> tuple[Job, ...]:
    names = [each.name for each in items]
    if len(set(names)) != len(names):
        raise ValueError("two jobs have the same name")
    return items


# The event and the handler of each role's runs. A handler's name never changes (subscriptions.py).
_RUN_BY: Final[dict[DatabaseRole, tuple[EventSchema, str]]] = {
    "app": (JOB_RUN_STARTED, "jobs.run"),
    "maintenance": (MAINTENANCE_RUN_STARTED, "jobs.run_maintenance"),
}


@dataclass(frozen=True, slots=True)
class Tick:
    tenants: int
    started: int
    failed: int  # tenants whose runs could not be started


class JobScheduler:
    """Starts the runs that are due. `router`'s engines must carry no tenant-context guard, because the list
    of tenants is read before there is a tenant."""

    def __init__(self, items: Sequence[Job], *, router: DbRouter, platform_schema: str, owner: str) -> None:
        self._jobs = {each.name: each for each in items}
        self._router = router
        self._platform_schema = platform_schema
        self._runs = JobRuns(platform_schema)
        self._owner = owner

    async def tick(self, now: datetime, *, stopping: Callable[[], bool]) -> Tick:
        """One look at every tenant. One that fails is logged and left to the next tick; the others go on.

        Raises when the database does not answer, because then every tenant would fail.
        """
        started = failed = 0
        tenants = await scheduled_tenants(self._router.engine_for(POOLED_ROUTE), self._platform_schema)
        for tenant in tenants:
            if stopping():
                break
            ctx = TenantContext(
                tenant_id=tenant.tenant_id, actor=_ACTOR, source="job", request_id=new_request_id()
            )
            with bind_entry_point("scheduler.tick"), tenant_scope(ctx):
                try:
                    started += await self._start_due(tenant, ctx, now)
                except Exception as exc:
                    if is_database_unreachable(exc):
                        raise
                    failed += 1
                    log.error("scheduler_tenant_failed", **safe_exception_fields(exc))
        return Tick(tenants=len(tenants), started=started, failed=failed)

    async def _start_due(self, tenant: ScheduledTenant, ctx: TenantContext, now: datetime) -> int:
        zone = ZoneInfo(tenant.timezone)
        windows = {
            each.name: each.schedule.window(now, zone)
            for each in self._jobs.values()
            if each.runs_for(tenant.status)
        }
        if not windows:
            return 0
        async with UnitOfWork(self._router, ctx) as uow:
            runs = await self._runs.start(uow.session, tenant.tenant_id, windows, owner=self._owner)
            for run in runs:
                event, _ = _RUN_BY[self._jobs[run.job_name].role]
                uow.outbox.add(DomainEvent.of(event, run.id, {"job_run_id": run.id}))
        return len(runs)


class UnknownJobRunError(Exception):
    """The message names no run of this tenant, or a job that this release does not have."""


class JobRunner:
    """Does one run in the unit of work that also records its end.

    A run that raises is recorded as failed, in a transaction of its own, and the queue tries it again.
    """

    def __init__(self, items: Iterable[Job], platform_schema: str) -> None:
        self._jobs = {each.name: each for each in items}
        self._work = {
            name: job.work.make(platform_schema) if isinstance(job.work, OnPlatform) else job.work
            for name, job in self._jobs.items()
        }
        self._runs = JobRuns(platform_schema)

    async def __call__(self, envelope: Envelope, uow: UnitOfWork) -> None:
        run_id = UUID(str(envelope.payload["job_run_id"]))
        name = await self._runs.job_name(uow.session, run_id)
        job = None if name is None else self._jobs.get(name)
        if job is None:
            raise UnknownJobRunError
        with structlog.contextvars.bound_contextvars(job=job.name, job_run_id=str(run_id)):
            try:
                now = (await uow.session.execute(select(func.now()))).scalar_one()
                rows = await self._work[job.name](uow, now)
                await self._runs.succeeded(uow.session, run_id, rows)
            except Exception as exc:
                async with uow.separate() as record:
                    await self._runs.failed(record.session, run_id, type(exc))
                raise
            log.info("job_run_done", rows=rows)


def job_subscriptions(items: Sequence[Job], platform_schema: str) -> tuple[Subscription, ...]:
    """The worker's handlers for `items`: one for each database role that they run as."""
    by_role = {role: [each for each in items if each.role == role] for role in _RUN_BY}
    return tuple(
        Subscription(handler, "jobs", (event,), JobRunner(by_role[role], platform_schema), role)
        for role, (event, handler) in _RUN_BY.items()
        if by_role[role]
    )


JOB_RUNS_KEPT: Final = timedelta(days=30)


def purge_runs(platform_schema: str) -> JobWork:
    """The job `job_runs.purge`: the evidence that the other jobs ran is kept 30 days (revision p011)."""
    runs = JobRuns(platform_schema)

    async def purge(uow: UnitOfWork, now: datetime) -> int:
        return await runs.purge(uow.session, now - JOB_RUNS_KEPT)

    return purge
