"""P4-S03-AC1 and AC2, P2-S09-AC3 (P4-S03-T02, P2-S09-T01) against Postgres with forced row-level security, as
the app and maintenance roles: one leader at a time, each window started once whoever leads, suspended tenants
left out of patient-facing jobs, and a run done and recorded in its own tenant's unit of work.

The loop around them is tests/unit/test_scheduler.py.
"""

import asyncio
import secrets
from collections.abc import AsyncIterator, Awaitable, Callable, Sequence
from datetime import UTC, datetime, time, timedelta
from pathlib import Path
from typing import Any
from uuid import UUID

import pytest
from sqlalchemy import func, select, text
from sqlalchemy.exc import DBAPIError
from sqlalchemy.ext.asyncio import AsyncConnection, AsyncEngine

from clinic.config import DbTarget, Settings
from clinic.db.models import OutboxEvent
from clinic.db.session import make_engine
from clinic.shared.db import DbRouter, UnitOfWork
from clinic.shared.db.job_runs import JobRuns
from clinic.shared.db.leader import LeaderLock
from clinic.shared.jobs import Daily, Every, Job, JobScheduler, job_subscriptions, jobs
from clinic.shared.local_object_store import LocalObjectStore
from clinic.shared.messaging.local_queue import LocalQueue
from clinic.shared.messaging.producer import QueueProducer
from clinic.shared.messaging.relay import OutboxRelay
from clinic.shared.messaging.subscriptions import QueueHandlers, Subscription
from clinic.shared.observability import configure_logging

from ..unit.messaging_doubles import FakeClock
from .test_outbox_relay import context, never
from .test_platform_schema import add_cluster, add_tenant, on_schema, sqlstate

NOW = datetime(2030, 1, 9, 2, 30, 17, tzinfo=UTC)  # 08:00 in Kolkata, the zone of `add_tenant`'s tenants

type Worker = Callable[[Sequence[Subscription]], Awaitable[list[str]]]


@pytest.fixture(autouse=True)
def json_logs() -> None:
    configure_logging("INFO")


@pytest.fixture
async def platform(
    settings: Settings, platform_engine: AsyncEngine, clean_platform: None
) -> AsyncIterator[AsyncConnection]:
    async with on_schema(platform_engine, settings.db_test_platform_schema, autocommit=True) as conn:
        yield conn


@pytest.fixture
async def router(settings: Settings, clean_db: None) -> AsyncIterator[DbRouter]:
    router = DbRouter.from_settings(settings, DbTarget.test(settings))
    yield router
    await router.dispose()


@pytest.fixture
async def maintenance(settings: Settings) -> AsyncIterator[DbRouter]:
    router = DbRouter.from_settings(settings, DbTarget.maintenance(settings, settings.db_test_schema))
    yield router
    await router.dispose()


@pytest.fixture
def worker(router: DbRouter, maintenance: DbRouter, tmp_path: Path) -> Worker:
    """Relays once and handles what is then on `jobs`, like the worker; gives the outcomes."""
    clock = FakeClock()
    port, objects = LocalQueue(clock=clock), LocalObjectStore(tmp_path)

    async def work(handlers: Sequence[Subscription]) -> list[str]:
        clock.now += 3600  # past the wait of every retry
        producer = QueueProducer(port=port, objects=objects)
        relay = OutboxRelay(producer=producer, subscriptions=handlers, router=router)
        await relay.publish_due(stopping=never)
        reader = QueueHandlers(
            "jobs", handlers, port=port, sessions=router, objects=objects, maintenance=maintenance
        )
        return sorted(await reader.poll_once())

    return work


class Work:
    """What a job does: it notes whose unit of work it got, and raises while `fails`."""

    def __init__(self) -> None:
        self.did: list[tuple[UUID, str]] = []
        self.fails = False

    async def __call__(self, uow: UnitOfWork, _now: datetime) -> int:
        seen = text("select current_setting('app.tenant_id')::uuid, current_user::text")
        tenant_id, role = (await uow.session.execute(seen)).one()
        self.did.append((tenant_id, role))
        if self.fails:
            raise ConnectionError("provider down")
        return 7


async def recorded(platform: AsyncConnection) -> list[tuple[Any, ...]]:
    rows = await platform.execute(
        text("select tenant_id, job_name, window_start, status from job_runs order by job_name, window_start")
    )
    return [tuple(row) for row in rows]


async def lead_soon(lock: LeaderLock) -> None:
    """PostgreSQL lets go of a lock a moment after its session ended."""
    for _ in range(50):
        if await lock.lead() is not None:
            return
        await asyncio.sleep(0.2)
    pytest.fail("nobody leads")


async def test_ac1_ac2_one_scheduler_leads_and_another_takes_over_when_its_session_dies(
    settings: Settings, migrated: None
) -> None:
    key = secrets.randbits(62)
    engines = [make_engine(DbTarget.test(settings), settings, null_pool=True) for _ in range(2)]
    first, second = (LeaderLock(engine, key) for engine in engines)
    try:
        assert await first.lead() is not None
        assert await second.lead() is None
        assert await first.lead() is not None  # still, on every later tick
        async with engines[0].connect() as conn:  # a role may end its own sessions
            killed = await conn.scalars(
                text(
                    "select pg_terminate_backend(pid) from pg_locks where locktype = 'advisory' "
                    "and granted and objsubid = 1 and ((classid::bigint << 32) | objid::bigint) = :key"
                ),
                {"key": key},
            )
            assert killed.all() == [True]
        await lead_soon(second)
        with pytest.raises((DBAPIError, OSError)):
            await first.lead()
        assert await first.lead() is None  # connected again, as a standby
        await second.release()
        await lead_soon(first)
    finally:
        for lock in (first, second):
            await lock.release()


async def test_ac2_ac3_each_window_starts_once_and_a_suspended_tenant_gets_no_patient_facing_job(
    settings: Settings, platform: AsyncConnection, router: DbRouter
) -> None:
    cluster = await add_cluster(platform)
    active, suspended, broken = [
        await add_tenant(platform, cluster, slug, status=status)
        for slug, status in (("sunrise", "active"), ("dawn", "suspended"), ("dusk", "active"))
    ]
    await add_tenant(platform, cluster, "new-hospital")  # onboarding
    await platform.execute(
        text("update tenants set timezone = 'Mars/Olympus' where id = :id"), {"id": broken}
    )
    work = Work()
    items = jobs(
        Job("tests.purge", Daily(time(2, 0)), "compliance", work, role="maintenance"),
        Job("tests.remind", Every(minutes=1), "reminder", work),
        Job("tests.survey", Every(minutes=1), "patient_facing", work),
    )
    schema = settings.db_test_platform_schema
    first, second = (
        JobScheduler(items, router=router, platform_schema=schema, owner=owner)
        for owner in ("host-1:1", "host-2:2")
    )
    # Two leaders at once, as for a moment during a failover, and then the next tick of the same minute.
    ticks = await asyncio.gather(*(each.tick(NOW, stopping=never) for each in (first, second)))
    assert sum(tick.started for tick in ticks) == 5
    assert [(tick.tenants, tick.failed) for tick in ticks] == [(3, 1), (3, 1)]
    assert (await second.tick(NOW + timedelta(seconds=30), stopping=never)).started == 0
    minute, day = datetime(2030, 1, 9, 2, 30, tzinfo=UTC), datetime(2030, 1, 8, 18, 30, tzinfo=UTC)
    rows = await recorded(platform)
    assert {row[3] for row in rows} == {"running"}
    assert {row[:3] for row in rows} == {
        (active, "tests.purge", day),
        (active, "tests.remind", minute),
        (active, "tests.survey", minute),
        (suspended, "tests.purge", day),
        (suspended, "tests.remind", minute),
    }
    assert len(rows) == 5
    for tenant_id, expected in ((active, 3), (suspended, 2)):  # one event for each recorded run
        async with UnitOfWork(router, context(tenant_id)) as uow:
            assert await uow.session.scalar(select(func.count()).select_from(OutboxEvent)) == expected
    assert (await first.tick(NOW + timedelta(minutes=1), stopping=never)).started == 3


async def test_a_run_is_done_and_recorded_in_its_tenants_unit_of_work_as_the_role_of_the_job(
    settings: Settings,
    platform: AsyncConnection,
    router: DbRouter,
    worker: Worker,
    capsys: pytest.CaptureFixture[str],
) -> None:
    cluster = await add_cluster(platform)
    tenants = [await add_tenant(platform, cluster, slug, status="active") for slug in ("sunrise", "dawn")]
    good, bad = Work(), Work()
    bad.fails = True
    items = jobs(
        Job("tests.purge", Daily(time(2, 0)), "compliance", good, role="maintenance"),
        Job("tests.remind", Every(minutes=1), "reminder", bad),
    )
    schema = settings.db_test_platform_schema
    scheduler = JobScheduler(items, router=router, platform_schema=schema, owner="host-1:1")
    assert (await scheduler.tick(NOW, stopping=never)).started == 4

    handlers = job_subscriptions(items, schema)
    assert await worker(handlers) == ["failed", "failed", "handled", "handled"]
    maintenance_role = DbTarget.maintenance(settings, settings.db_test_schema).role
    assert sorted(good.did) == sorted((tenant, maintenance_role) for tenant in tenants)
    assert sorted(bad.did) == sorted((tenant, DbTarget.test(settings).role) for tenant in tenants)
    ended = text(
        "select job_name, status, rows_affected, error_code, finished_at is not null from job_runs "
        "order by job_name"
    )
    assert [tuple(row) for row in await platform.execute(ended)] == [
        ("tests.purge", "succeeded", 7, None, True),
        ("tests.purge", "succeeded", 7, None, True),
        ("tests.remind", "failed", None, "ConnectionError", True),
        ("tests.remind", "failed", None, "ConnectionError", True),
    ]
    bad.fails = False
    assert await worker(handlers) == ["handled", "handled"]
    assert await worker(handlers) == []
    assert {row[3] for row in await recorded(platform)} == {"succeeded"}
    assert "provider down" not in capsys.readouterr().out


async def test_a_tenant_neither_sees_nor_starts_nor_ends_another_tenants_runs(
    settings: Settings, platform: AsyncConnection, router: DbRouter, maintenance: DbRouter
) -> None:
    cluster = await add_cluster(platform)
    mine, other = [await add_tenant(platform, cluster, slug, status="active") for slug in ("sunrise", "dawn")]
    runs = JobRuns(settings.db_test_platform_schema)
    async with UnitOfWork(router, context(other)) as uow:
        [run] = await runs.start(uow.session, other, {"tests.purge": NOW}, owner="host-1:1")
    for role in (router, maintenance):
        async with UnitOfWork(role, context(mine)) as uow:
            assert await runs.job_name(uow.session, run.id) is None
            await runs.succeeded(uow.session, run.id, 1)
        with pytest.raises(DBAPIError) as caught:
            async with UnitOfWork(role, context(mine)) as uow:
                await runs.start(uow.session, other, {"tests.remind": NOW}, owner="host-1:1")
        assert sqlstate(caught.value) == "42501"
    assert await recorded(platform) == [(other, "tests.purge", NOW, "running")]


async def test_the_purge_keeps_a_month_of_runs_and_the_newest_of_each_job_for_its_own_tenant_only(
    settings: Settings, platform: AsyncConnection, router: DbRouter, maintenance: DbRouter
) -> None:
    """`job_runs.purge` (platform revision p011) as the maintenance role; the app role may not delete."""
    cluster = await add_cluster(platform)
    mine, other = [await add_tenant(platform, cluster, slug, status="active") for slug in ("sunrise", "dawn")]
    days = [40, 35, 1]
    rows = [(mine, "tests.remind", "succeeded", ago) for ago in days]
    rows += [(mine, "tests.alone", "failed", 60), (mine, "tests.stuck", "running", 50)]
    rows += [(mine, "tests.stuck", "succeeded", 2), (other, "tests.remind", "succeeded", 40)]
    rows += [(other, "tests.remind", "succeeded", 1)]
    for tenant, job, status, ago in rows:
        await platform.execute(
            text(
                "insert into job_runs (job_name, tenant_id, window_start, status, finished_at, lease_owner) "
                "values (:job, :tenant, :window, :status, "
                "case when :status = 'running' then null else now() end, 'host-1:1')"
            ),
            {"job": job, "tenant": tenant, "window": NOW - timedelta(days=ago), "status": status},
        )
    purge = JobRuns(settings.db_test_platform_schema)
    with pytest.raises(DBAPIError) as caught:
        async with UnitOfWork(router, context(mine)) as uow:
            await purge.purge(uow.session, NOW - timedelta(days=30))
    assert sqlstate(caught.value) == "42501"
    async with UnitOfWork(maintenance, context(mine)) as uow:
        assert await purge.purge(uow.session, NOW - timedelta(days=30)) == 2
    kept = {(tenant, job, (NOW - window).days) for tenant, job, window, _ in await recorded(platform)}
    assert kept == {
        (mine, "tests.remind", 1),
        (mine, "tests.alone", 60),
        (mine, "tests.stuck", 50),
        (mine, "tests.stuck", 2),
        (other, "tests.remind", 40),
        (other, "tests.remind", 1),
    }
