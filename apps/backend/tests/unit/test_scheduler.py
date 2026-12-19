"""Recurring jobs and the scheduler's loop (P4-S03-T02, P2-S09-T01; backend LLD 8.5), without a database: when
a job's window begins, whom it runs for, and how the loop leads, stands by and outlives an outage.

The lock, the runs and the tenants' transactions are in tests/integration/test_scheduler_leader.py.
"""

import asyncio
from collections.abc import AsyncIterator, Callable
from contextlib import asynccontextmanager
from datetime import UTC, datetime, time, timedelta
from zoneinfo import ZoneInfo

import pytest

from clinic.entrypoints import scheduling
from clinic.entrypoints.jobs import JOBS
from clinic.entrypoints.lifecycle import Drain
from clinic.entrypoints.scheduling import SchedulerLoop
from clinic.shared.clock import FixedClock, due_before
from clinic.shared.db import UnitOfWork
from clinic.shared.jobs import Daily, Every, Job, JobCategory, Schedule, Tick, job_subscriptions, jobs
from clinic.shared.messaging.subscriptions import DatabaseRole
from clinic.shared.observability import configure_logging

from .messaging_doubles import log_events
from .test_worker_polling import until

KOLKATA = ZoneInfo("Asia/Kolkata")
DUBAI = ZoneInfo("Asia/Dubai")
NOW = datetime(2030, 1, 9, 2, 30, 17, tzinfo=UTC)
TICK_S = 30.0


async def no_work(_uow: UnitOfWork, _now: datetime) -> int:
    return 0


def job(
    name: str = "tests.job",
    category: JobCategory = "compliance",
    schedule: Schedule | None = None,
    role: DatabaseRole = "app",
) -> Job:
    return Job(name, schedule or Every(minutes=1), category, no_work, role)


# --- windows ---


def test_an_interval_job_has_one_window_per_interval_in_every_time_zone() -> None:
    assert Every(minutes=1).window(NOW, KOLKATA) == datetime(2030, 1, 9, 2, 30, tzinfo=UTC)
    assert Every(minutes=15).window(NOW, DUBAI) == datetime(2030, 1, 9, 2, 30, tzinfo=UTC)
    assert Every(minutes=60).window(NOW, KOLKATA) == datetime(2030, 1, 9, 2, 0, tzinfo=UTC)
    with pytest.raises(ValueError, match="once a minute"):
        Every(minutes=0)


def test_a_daily_job_has_one_window_per_local_day_that_opens_at_its_hour() -> None:
    at_two = Daily(time(2, 0))
    eighth, ninth = datetime(2030, 1, 7, 18, 30, tzinfo=UTC), datetime(2030, 1, 8, 18, 30, tzinfo=UTC)
    before = datetime(2030, 1, 8, 20, 29, 59, tzinfo=UTC)  # 01:59:59 on the 9th in Kolkata
    assert at_two.window(before, KOLKATA) == eighth  # the midnight that began the 8th there
    assert at_two.window(before + timedelta(seconds=1), KOLKATA) == ninth
    assert at_two.window(before + timedelta(hours=23), KOLKATA) == ninth
    # The clocks in Dubai show half past midnight then, so two o'clock on its 9th is still to come.
    assert at_two.window(before + timedelta(seconds=1), DUBAI) == datetime(2030, 1, 7, 20, 0, tzinfo=UTC)


def test_ac1_what_is_due_at_half_past_two_utc_is_picked_up_before_the_minute_is_over() -> None:
    """P4-S08-AC1: 10:00 in Kolkata, so the 2-hour reminder is due at 08:00 there. Whatever the second at
    which the ticks began, one of them opens the 02:30 window before 02:30:30."""
    due = due_before(datetime(2030, 1, 9, 10, 0, tzinfo=KOLKATA), timedelta(hours=2))
    every_minute = Every(minutes=1)
    for offset in range(int(TICK_S)):
        ticks = [due - timedelta(seconds=60 - offset) + timedelta(seconds=TICK_S * n) for n in range(5)]
        first = next(tick for tick in ticks if every_minute.window(tick, KOLKATA) >= due)
        assert timedelta(0) <= first - due < timedelta(seconds=TICK_S)
        assert time(8, 0) <= first.astimezone(KOLKATA).time() < time(8, 1)


# --- for whom ---


@pytest.mark.parametrize(
    ("category", "active", "suspended"),
    [("compliance", True, True), ("reminder", True, True), ("patient_facing", True, False)],
)
def test_a_suspended_tenant_keeps_compliance_jobs_and_reminders_only(
    category: JobCategory, active: bool, suspended: bool
) -> None:
    """P2-S09-AC3, decision D-72. A tenant in any other status has no jobs at all."""
    one = job(category=category)
    assert (one.runs_for("active"), one.runs_for("suspended")) == (active, suspended)
    assert not any(one.runs_for(status) for status in ("onboarding", "offboarding", "closed"))


def test_a_jobs_name_identifies_its_runs() -> None:
    with pytest.raises(ValueError, match="same name"):
        jobs(job("tests.one"), job("tests.two"), job("tests.one"))
    for refused in ("", "Tests.one", "tests one", "x" * 101):
        with pytest.raises(ValueError, match="name"):
            job(refused)


def test_runs_have_one_handler_for_each_role_that_a_job_needs() -> None:
    def handlers(*items: Job) -> list[tuple[str, str, str]]:
        return [(each.name, each.queue, each.role) for each in job_subscriptions(items, "platform")]

    assert handlers() == []
    assert handlers(job()) == [("jobs.run", "jobs", "app")]
    assert handlers(job("tests.a"), job("tests.b", role="maintenance"), job("tests.c")) == [
        ("jobs.run", "jobs", "app"),
        ("jobs.run_maintenance", "jobs", "maintenance"),
    ]


def test_the_jobs_of_this_release_have_different_names() -> None:
    assert jobs(*JOBS) == JOBS


# --- the loop ---


class ScriptedLock:
    """Answers what each test says; the real one is in the integration test."""

    def __init__(self) -> None:
        self.leads = True
        self.fails: Exception | None = None
        self.asked = 0
        self.released = 0

    async def lead(self) -> datetime | None:
        self.asked += 1
        if self.fails is not None:
            raise self.fails
        return NOW if self.leads else None

    async def release(self) -> None:
        self.released += 1


class Ticks:
    def __init__(self) -> None:
        self.at: list[datetime] = []
        self.fails: Exception | None = None
        self.stopping: Callable[[], bool] = lambda: False

    async def __call__(self, now: datetime, *, stopping: Callable[[], bool]) -> Tick:
        self.at.append(now)
        self.stopping = stopping
        if self.fails is not None:
            raise self.fails
        return Tick(tenants=3, started=2, failed=1)


@pytest.fixture(autouse=True)
def json_logs() -> None:
    configure_logging("INFO")


@asynccontextmanager
async def running(
    lock: ScriptedLock, ticks: Ticks, *, clock: FixedClock | None = None, tick_s: float = 0.01
) -> AsyncIterator[tuple[SchedulerLoop, Drain]]:
    loop = SchedulerLoop(lock, ticks, tick_seconds=tick_s, retry_seconds=0.01, clock=clock or FixedClock(NOW))
    drain = Drain()
    task = asyncio.create_task(loop.run(drain))
    try:
        yield loop, drain
        drain.request("test")
        await asyncio.wait_for(task, 2)
    finally:
        task.cancel()
        await asyncio.wait({task})


def role_of(loop: SchedulerLoop) -> str:
    role: str = loop.report()["scheduler"]["role"]
    return role


async def test_only_the_leader_ticks_and_a_standby_keeps_asking(capsys: pytest.CaptureFixture[str]) -> None:
    lock, ticks = ScriptedLock(), Ticks()
    lock.leads = False
    async with running(lock, ticks) as (loop, _):
        await until(lambda: lock.asked >= 3)
        assert (ticks.at, role_of(loop), loop.healthy) == ([], "standby", True)
        lock.leads = True
        await until(lambda: len(ticks.at) >= 3)
        assert (set(ticks.at), role_of(loop)) == ({NOW}, "leader")
        assert lock.asked >= len(ticks.at) + 3  # each tick first makes sure that the lock is still held
    assert lock.released == 1
    lines = log_events(capsys.readouterr().out)
    assert [e["role"] for e in lines if e["event"] == "scheduler_role"] == ["standby", "leader"]
    beat = next(e for e in lines if e["event"] == "scheduler_heartbeat")
    assert (beat["tenants"], beat["started"], beat["failed"]) == (3, 2, 1)


@pytest.mark.parametrize("broken", ["lock", "tick"])
async def test_the_loop_outlives_a_database_outage_and_logs_it_once(
    broken: str, capsys: pytest.CaptureFixture[str]
) -> None:
    lock, ticks = ScriptedLock(), Ticks()
    target = lock if broken == "lock" else ticks
    async with running(lock, ticks) as (loop, _):
        await until(lambda: len(ticks.at) >= 2)
        target.fails = ConnectionError("+12025550150")
        asked = lock.asked
        await until(lambda: lock.asked >= asked + 4)
        assert (role_of(loop), loop.healthy) == ("failing", False)
        target.fails = None
        await until(lambda: loop.healthy)
    output = capsys.readouterr().out
    lines = [(e["event"], e["level"]) for e in log_events(output)]
    assert lines.count(("scheduler_failing", "error")) == 1
    assert lines.count(("scheduler_recovered", "info")) == 1
    assert "2025550150" not in output


async def test_a_leader_that_has_not_ticked_for_three_minutes_is_not_healthy() -> None:
    assert timedelta(minutes=3) == scheduling.NO_TICK_ALERT  # backend LLD 8.5
    clock, ticks = FixedClock(NOW), Ticks()
    async with running(ScriptedLock(), ticks, clock=clock, tick_s=30) as (loop, _):
        await until(lambda: len(ticks.at) == 1)
        clock.advance(timedelta(seconds=179))
        assert loop.healthy
        clock.advance(timedelta(seconds=1))
        assert not loop.healthy


async def test_a_shutdown_ends_the_pause_stops_the_tick_and_releases_the_lock() -> None:
    lock, ticks = ScriptedLock(), Ticks()
    async with running(lock, ticks, tick_s=30) as (_, drain):
        await until(lambda: len(ticks.at) == 1)
        assert not ticks.stopping()
        drain.request("test")
        assert ticks.stopping()
    assert (lock.released, len(ticks.at)) == (1, 1)
