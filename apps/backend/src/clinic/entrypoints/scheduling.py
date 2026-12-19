"""The scheduler's loop: leadership, ticks, outages and shutdown (P4-S03-T02, P4-S03-AC1 and AC2; backend LLD
8.5).

A standby asks for the leader lock every SCHEDULER_LOCK_RETRY_SECONDS. The leader ticks every
SCHEDULER_TICK_SECONDS and first makes sure that the lock is still its own. When the leader stops or loses
its connection, PostgreSQL releases the lock, so a standby ticks within one retry.

Every completed tick logs `scheduler_heartbeat`; an alarm counts these lines, because no tick for three
minutes means that nothing is being started (P4-S03-T04). `/readyz` of a leader in that state answers 503.
"""

from collections.abc import Awaitable, Callable
from datetime import datetime, timedelta
from typing import Any, Final, Literal, Protocol

import structlog

from clinic.entrypoints.lifecycle import Drain
from clinic.shared.clock import Clock
from clinic.shared.jobs import Tick
from clinic.shared.observability import safe_exception_fields

log = structlog.get_logger(__name__)

NO_TICK_ALERT: Final = timedelta(minutes=3)

type Role = Literal["starting", "leader", "standby"]


class Lock(Protocol):
    """`clinic.shared.db.leader.LeaderLock`."""

    async def lead(self) -> datetime | None: ...

    async def release(self) -> None: ...


class TickWork(Protocol):
    """`clinic.shared.jobs.JobScheduler.tick`."""

    def __call__(self, now: datetime, *, stopping: Callable[[], bool]) -> Awaitable[Tick]: ...


class SchedulerLoop:
    def __init__(
        self, lock: Lock, tick: TickWork, *, tick_seconds: float, retry_seconds: float, clock: Clock
    ) -> None:
        self._lock = lock
        self._tick = tick
        self._tick_seconds = tick_seconds
        self._retry_seconds = retry_seconds
        self._clock = clock
        self._role: Role = "starting"
        self._failing = False
        self._alive_at = clock.now()  # the last tick, or the last time that another one led

    @property
    def healthy(self) -> bool:
        return not self._failing and self._clock.now() - self._alive_at < NO_TICK_ALERT

    def report(self) -> dict[str, Any]:
        """For the health port."""
        role = "failing" if self._failing else self._role
        return {"scheduler": {"role": role, "alive_at": self._alive_at.isoformat()}}

    async def run(self, drain: Drain) -> None:
        """Lead or stand by until a shutdown is requested; a running tick then ends after the tenant in hand,
        and the lock is released for the next leader."""
        try:
            while not drain.requested:
                await drain.pause(await self._once(drain))
        finally:
            await self._lock.release()

    async def _once(self, drain: Drain) -> float:
        """One turn; returns how many seconds to wait for the next."""
        began = self._clock.now()
        try:
            now = await self._lock.lead()
            self._become("standby" if now is None else "leader")
            tick = None if now is None else await self._tick(now, stopping=lambda: drain.requested)
        except Exception as exc:  # the scheduler outlives a database outage
            if not self._failing:
                log.error("scheduler_failing", **safe_exception_fields(exc))
            self._failing = True
            return self._retry_seconds
        if self._failing:
            self._failing = False
            log.info("scheduler_recovered")
        self._alive_at = self._clock.now()
        if tick is None:
            return self._retry_seconds
        took = (self._alive_at - began).total_seconds()
        log.info(
            "scheduler_heartbeat",
            tenants=tick.tenants,
            started=tick.started,
            failed=tick.failed,
            seconds=round(took, 1),
        )
        return max(0.0, self._tick_seconds - took)

    def _become(self, role: Role) -> None:
        if role != self._role:
            log.info("scheduler_role", role=role, before=self._role)
            self._role = role
