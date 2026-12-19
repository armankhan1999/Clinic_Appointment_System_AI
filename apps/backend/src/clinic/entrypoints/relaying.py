"""The worker's outbox relay loop: pacing, outages, the lag alert and shutdown (P4-S01-T03; backend LLD 8.3).

It publishes every BUSY_PAUSE_S while there is something to publish and every IDLE_PAUSE_S when there is not.
A database that does not answer is retried with backoff and logged once per outage; a queue that does not is
the relay's own matter (clinic.shared.messaging.relay).

The lag is how long the oldest unpublished row has been due. It is measured beside the passes, because a pass
that hangs is when it matters, and logged once per change: `outbox_lag` as a warning after a minute and as
critical after five, which pages on-call (P4-S01-AC3), `outbox_lag_over` when the backlog is gone. There is no
metrics client yet (P5-S01), so an alarm counts these lines.
"""

import asyncio
import contextlib
from collections.abc import Callable
from datetime import UTC, datetime
from typing import Any, Final, Protocol

import structlog

from clinic.entrypoints.lifecycle import Drain
from clinic.shared.messaging.backoff import retry_delay
from clinic.shared.observability import safe_exception_fields

log = structlog.get_logger(__name__)

BUSY_PAUSE_S: Final = 0.2
IDLE_PAUSE_S: Final = 1.0
LAG_CHECK_S: Final = 10.0
LAG_WARNING_S: Final = 60
LAG_PAGE_S: Final = 300


class Relay(Protocol):
    """`clinic.shared.messaging.relay.OutboxRelay`."""

    async def publish_due(self, *, stopping: Callable[[], bool]) -> int: ...

    async def overdue(self, seconds: float) -> int: ...


async def _pause(drain: Drain, seconds: float) -> None:
    """Wait, but not through a shutdown."""
    with contextlib.suppress(TimeoutError):
        async with asyncio.timeout(seconds):
            await drain.wait_requested()


class RelayLoop:
    def __init__(self, relay: Relay) -> None:
        self._relay = relay
        self._failures = 0
        self._last_pass: datetime | None = None
        self._lag_over = 0

    def report(self) -> dict[str, Any]:
        """For the health port. `lag_over_seconds` is the alert level the oldest due row is past, or 0."""
        state = "failing" if self._failures else "publishing" if self._last_pass else "starting"
        return {
            "outbox_relay": {
                "state": state,
                "last_successful_pass": self._last_pass.isoformat() if self._last_pass else None,
                "lag_over_seconds": self._lag_over,
            }
        }

    async def run(self, drain: Drain) -> None:
        """Publish until a shutdown is requested. A pass that is running then ends after the row in hand."""
        async with asyncio.TaskGroup() as tasks:
            tasks.create_task(self._publish(drain))
            tasks.create_task(self._watch_lag(drain))

    async def _publish(self, drain: Drain) -> None:
        while not drain.requested:
            try:
                published = await self._relay.publish_due(stopping=lambda: drain.requested)
            except Exception as exc:  # the worker outlives a database outage
                self._failures += 1
                if self._failures == 1:
                    log.error("outbox_relay_failing", **safe_exception_fields(exc))
                await _pause(drain, retry_delay(self._failures))
                continue
            if self._failures:
                self._failures = 0
                log.info("outbox_relay_recovered")
            self._last_pass = datetime.now(UTC)
            await _pause(drain, BUSY_PAUSE_S if published else IDLE_PAUSE_S)

    async def _watch_lag(self, drain: Drain) -> None:
        failing = False
        while not drain.requested:
            try:
                over, tenants = await self._measure_lag()
            except Exception as exc:
                if not failing:
                    log.warning("outbox_lag_unknown", **safe_exception_fields(exc))
                failing = True
            else:
                failing = False
                self._alert(over, tenants)
            await _pause(drain, LAG_CHECK_S)

    async def _measure_lag(self) -> tuple[int, int]:
        """The highest alert level that is passed, and by how many tenants."""
        over, tenants = 0, 0
        for seconds in (LAG_WARNING_S, LAG_PAGE_S):
            late = await self._relay.overdue(seconds)
            if not late:
                break
            over, tenants = seconds, late
        return over, tenants

    def _alert(self, over: int, tenants: int) -> None:
        if over == self._lag_over:
            return
        self._lag_over = over
        if over == LAG_PAGE_S:
            log.critical("outbox_lag", over_seconds=over, tenants=tenants)
        elif over:
            log.warning("outbox_lag", over_seconds=over, tenants=tenants)
        else:
            log.info("outbox_lag_over")
