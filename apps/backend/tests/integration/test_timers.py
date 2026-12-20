"""P4-S08-AC2 (P4-S08-T02) and the purge jobs against Postgres with forced row-level security: one-off timers
fire once and oldest first, also after a downtime, and old bookkeeping is deleted for one tenant at a time.

The scheduler and the runs of its jobs are in test_scheduler_leader.py.
"""

from collections.abc import Sequence
from datetime import UTC, datetime, timedelta
from uuid import UUID, uuid7

import pytest
from sqlalchemy import func, select, update

from clinic.db.models import ConsumedEvent, OutboxEvent, ScheduledJob
from clinic.shared import timers as timers_module
from clinic.shared.db import DbRouter, UnitOfWork
from clinic.shared.db import purge as purge_module
from clinic.shared.messaging.purge import CONSUMED_KEPT, PUBLISHED_KEPT, purge_consumed, purge_outbox
from clinic.shared.observability import configure_logging
from clinic.shared.timers import ENDED_KEPT, Timer, Timers, cancel_timer, purge_ended, set_timer

from ..unit.messaging_doubles import log_events
from .test_outbox_relay import TENANT_A, TENANT_B, commit, context
from .test_scheduler_leader import Worker, maintenance, router, worker

__all__ = ["maintenance", "router", "worker"]  # fixtures

NOW = datetime(2030, 1, 9, 2, 30, tzinfo=UTC)
DAY = timedelta(days=1)


@pytest.fixture(autouse=True)
def json_logs() -> None:
    configure_logging("INFO")


class Desk:
    """Handles timers: it notes each one's subject and fails for those in `fails`."""

    def __init__(self) -> None:
        self.did: list[UUID] = []
        self.fails: set[UUID] = set()
        self.timers = Timers({"handoff_sla": self.work})

    async def work(self, timer: Timer, uow: UnitOfWork) -> None:
        assert (timer.kind, timer.subject_type) == ("handoff_sla", "handoff")
        self.did.append(timer.subject_id)
        if timer.subject_id in self.fails:
            raise ConnectionError("provider down")


async def start_clock(
    router: DbRouter, due: timedelta, *, tenant_id: UUID = TENANT_A, kind: str = "handoff_sla"
) -> UUID:
    """One change of business data with its timer, due so long after NOW; the key is the subject's id."""
    subject = uuid7()
    async with UnitOfWork(router, context(tenant_id)) as uow:
        for _ in range(2):  # a repeated request sets the same timer
            await set_timer(
                uow,
                kind=kind,
                subject_type="handoff",
                subject_id=subject,
                due_at=NOW + due,
                key=f"handoff:{subject}",
            )
    return subject


async def failed_change(router: DbRouter) -> None:
    async with UnitOfWork(router, context(TENANT_A)) as uow:
        await set_timer(
            uow, kind="handoff_sla", subject_type="handoff", subject_id=uuid7(), due_at=NOW, key="lost"
        )
        raise ConnectionError


async def fire(router: DbRouter, timers: Timers, now: datetime = NOW, tenant_id: UUID = TENANT_A) -> int:
    async with UnitOfWork(router, context(tenant_id)) as uow:
        return await timers.fire_due(uow, now)


async def statuses(router: DbRouter, tenant_id: UUID = TENANT_A) -> dict[UUID, tuple[str, int]]:
    async with UnitOfWork(router, context(tenant_id)) as uow:
        rows = await uow.session.scalars(select(ScheduledJob))
        return {row.subject_id: (row.status, row.attempts) for row in rows}


async def test_ac2_timers_that_fell_due_during_a_downtime_fire_once_and_oldest_first(
    router: DbRouter, worker: Worker
) -> None:
    desk = Desk()
    hour = timedelta(hours=1)
    second, first, third = [await start_clock(router, due) for due in (-2 * hour, -3 * hour, 0 * hour)]
    later = await start_clock(router, timedelta(seconds=1))
    resolved = await start_clock(router, -hour)
    unknown = await start_clock(router, -hour, kind="callback_sla")  # no handler in this release
    others = await start_clock(router, -hour, tenant_id=TENANT_B)
    with pytest.raises(ConnectionError):  # the change failed, so its timer never was
        await failed_change(router)
    async with UnitOfWork(router, context(TENANT_A)) as uow:
        assert await cancel_timer(uow, f"handoff:{resolved}")
        assert not await cancel_timer(uow, f"handoff:{others}")  # another tenant's

    # Two runs at once, as when the first takes longer than a minute: the second runs and commits while the
    # first holds its rows. Started together, they did not overlap: a new connection outlasts a whole run.
    async with UnitOfWork(router, context(TENANT_A)) as first_run:
        fired = [await desk.timers.fire_due(first_run, NOW), await fire(router, desk.timers)]
    assert fired == [3, 0]
    assert await fire(router, desk.timers) == 0
    assert await worker([desk.timers.subscription]) == ["handled"] * 3
    assert desk.did == [first, second, third]
    assert await statuses(router) == {
        **dict.fromkeys((first, second, third), ("done", 1)),
        **dict.fromkeys((later, unknown), ("scheduled", 0)),
        resolved: ("cancelled", 0),
    }
    assert await statuses(router, TENANT_B) == {others: ("scheduled", 0)}
    assert await fire(router, desk.timers, NOW + timedelta(seconds=1)) == 1


async def test_a_timer_that_failed_is_tried_again_and_one_cancelled_after_it_fired_is_not_run(
    router: DbRouter, worker: Worker, capsys: pytest.CaptureFixture[str]
) -> None:
    desk = Desk()
    failing, cancelled = await start_clock(router, -DAY), await start_clock(router, timedelta(0))
    desk.fails = {failing}
    assert await fire(router, desk.timers) == 2
    async with UnitOfWork(router, context(TENANT_A)) as uow:
        assert await cancel_timer(uow, f"handoff:{cancelled}")
    assert await worker([desk.timers.subscription]) == ["failed", "handled"]
    assert await statuses(router) == {failing: ("claimed", 1), cancelled: ("cancelled", 1)}
    desk.fails = set()
    assert await worker([desk.timers.subscription]) == ["handled"]
    assert desk.did == [failing, failing]
    assert (await statuses(router))[failing] == ("done", 1)
    async with UnitOfWork(router, context(TENANT_A)) as uow:
        assert not await cancel_timer(uow, f"handoff:{failing}")  # too late: its work is done
    [skipped] = [e for e in log_events(capsys.readouterr().out) if e["event"] == "timer_not_run"]
    assert (skipped["kind"], skipped["status"]) == ("handoff_sla", "cancelled")


async def test_a_claim_whose_run_never_finished_is_claimed_again_oldest_first_and_fails_after_three(
    router: DbRouter, worker: Worker, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Revision 0031: the event of a claim can be lost, and then only the lease brings the timer back."""
    desk = Desk()
    lease, minute = timedelta(minutes=15), timedelta(minutes=1)
    timers = Timers({"handoff_sla": desk.work}, lease=lease)
    older = await start_clock(router, -2 * DAY)
    assert await fire(router, timers, NOW) == 1
    newer = await start_clock(router, -DAY)
    assert await fire(router, timers, NOW + minute) == 1
    assert await fire(router, timers, NOW + lease - timedelta(seconds=1)) == 0, "the lease has not run out"

    at = NOW + lease + minute
    monkeypatch.setattr(timers_module, "FIRE_LIMIT", 1)
    assert await fire(router, timers, at) == 1
    assert await statuses(router) == {older: ("claimed", 2), newer: ("claimed", 1)}, "the oldest claim first"
    monkeypatch.undo()
    at += minute
    assert await fire(router, timers, at) == 1
    at += lease
    assert await fire(router, timers, at) == 2
    at += lease
    fresh = await start_clock(router, at - NOW)
    assert await fire(router, timers, at) == 1, "new due timers still fire beside the expired claims"
    assert await statuses(router) == {older: ("failed", 3), newer: ("failed", 3), fresh: ("claimed", 1)}

    await worker([timers.subscription])
    assert desk.did == [fresh], "a late copy of an earlier event does not run a failed timer"
    assert (await statuses(router))[fresh] == ("done", 1)


async def published(router: DbRouter, tenant_id: UUID, ages: Sequence[timedelta | None]) -> list[UUID]:
    """Outbox rows that were published so long before NOW; None: not published, however old."""
    ids = await commit(router, tenant_id, *(uuid7() for _ in ages))
    async with UnitOfWork(router, context(tenant_id)) as uow:
        for event_id, age in zip(ids, ages, strict=True):
            at = None if age is None else NOW - age
            row = update(OutboxEvent).where(OutboxEvent.id == event_id)
            await uow.session.execute(row.values(published_at=at))
            if age is not None:
                uow.session.add(
                    ConsumedEvent(
                        consumer="tests.purge", event_id=event_id, tenant_id=tenant_id, consumed_at=at
                    )
                )
    return ids


async def kept(router: DbRouter, tenant_id: UUID) -> tuple[set[UUID], set[UUID]]:
    async with UnitOfWork(router, context(tenant_id)) as uow:
        outbox = set(await uow.session.scalars(select(OutboxEvent.id)))
        return outbox, set(await uow.session.scalars(select(ConsumedEvent.event_id)))


async def test_the_purges_delete_what_is_old_enough_and_only_their_tenants(
    router: DbRouter,
    maintenance: DbRouter,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    assert (PUBLISHED_KEPT, CONSUMED_KEPT, ENDED_KEPT) == (7 * DAY, 23 * DAY, 7 * DAY)
    second = timedelta(seconds=1)
    ages = [None, 7 * DAY - second, 7 * DAY + second, 23 * DAY - second, 23 * DAY + second]
    mine, theirs = [await published(router, tenant, ages) for tenant in (TENANT_A, TENANT_B)]
    async with UnitOfWork(maintenance, context(TENANT_A)) as uow:
        assert await purge_outbox(uow, NOW) == 3
        assert await purge_consumed(uow, NOW) == 1
    assert await kept(router, TENANT_A) == (set(mine[:2]), set(mine[1:4]))
    assert await kept(router, TENANT_B) == (set(theirs), set(theirs[1:]))

    done, young, waiting, failed = [
        await start_clock(router, due) for due in (-8 * DAY, -DAY, -8 * DAY, -8 * DAY)
    ]
    async with UnitOfWork(router, context(TENANT_A)) as uow:
        for subject, status in ((done, "done"), (young, "cancelled"), (failed, "failed")):
            row = update(ScheduledJob).where(ScheduledJob.subject_id == subject)
            await uow.session.execute(row.values(status=status))
    async with UnitOfWork(maintenance, context(TENANT_A)) as uow:
        assert await purge_ended(uow, NOW) == 1
    assert set(await statuses(router)) == {young, waiting, failed}

    monkeypatch.setattr(purge_module, "PURGE_LIMIT", 2)
    async with UnitOfWork(maintenance, context(TENANT_B)) as uow:
        assert [await purge_outbox(uow, NOW) for _ in range(2)] == [2, 1]
        assert await uow.session.scalar(select(func.count()).select_from(OutboxEvent)) == 2
    cut = [e for e in log_events(capsys.readouterr().out) if e["event"] == "purge_incomplete"]
    assert [(e["level"], e["table"], e["deleted"]) for e in cut] == [("warning", "outbox_events", 2)]
