"""P4-S01-T03: the relay's loop in the worker: pacing, outages, the lag alert and shutdown (backend LLD 8.3;
P4-S01-AC3's alert).

The loop is real; the relay behind it answers what each test says. What a pass does is
tests/unit/test_outbox_relay.py and tests/integration/test_outbox_relay.py.
"""

import asyncio
from collections.abc import AsyncIterator, Callable
from contextlib import asynccontextmanager

import pytest

from clinic.entrypoints import relaying
from clinic.entrypoints.lifecycle import Drain
from clinic.entrypoints.relaying import RelayLoop
from clinic.shared.observability import configure_logging

from .messaging_doubles import log_events
from .test_worker_polling import until

PHONE = "+12025550150"  # synthetic (NANPA fictional range): must never reach a log line


class ScriptedRelay:
    def __init__(self) -> None:
        self.passes: list[float] = []
        self.published = 0
        self.fails: BaseException | None = None
        self.overdue_s = 0.0  # how long the oldest unpublished row has been due
        self.asked = 0
        self.lag_fails: BaseException | None = None
        self.stopping: Callable[[], bool] | None = None
        self.hold: asyncio.Event | None = None

    async def publish_due(self, *, stopping: Callable[[], bool]) -> int:
        self.passes.append(asyncio.get_running_loop().time())
        self.stopping = stopping
        if self.hold is not None:
            await self.hold.wait()
        if self.fails is not None:
            raise self.fails
        return self.published

    async def overdue(self, seconds: float) -> int:
        self.asked += 1
        if self.lag_fails is not None:
            raise self.lag_fails
        return 3 if self.overdue_s > seconds else 0


@pytest.fixture(autouse=True)
def fast(monkeypatch: pytest.MonkeyPatch) -> None:
    configure_logging("INFO")
    monkeypatch.setattr(relaying, "LAG_CHECK_S", 0.01)


@asynccontextmanager
async def running(loop: RelayLoop) -> AsyncIterator[Drain]:
    drain = Drain()
    task = asyncio.create_task(loop.run(drain))
    try:
        yield drain
        drain.request("test")
        await asyncio.wait_for(task, 2)
    finally:
        task.cancel()
        await asyncio.wait({task})


def relay_lines(captured: str) -> list[tuple[str, str]]:
    return [(e["event"], e["level"]) for e in log_events(captured) if e["event"].startswith("outbox_")]


async def test_it_polls_fast_while_it_publishes_and_slower_when_idle(monkeypatch: pytest.MonkeyPatch) -> None:
    assert (relaying.BUSY_PAUSE_S, relaying.IDLE_PAUSE_S) == (0.2, 1.0)  # backend LLD 8.3
    monkeypatch.setattr(relaying, "BUSY_PAUSE_S", 0.01)
    relay = ScriptedRelay()
    relay.published = 5
    async with running(RelayLoop(relay)):
        await until(lambda: len(relay.passes) >= 5)
        relay.published = 0
        await asyncio.sleep(0.05)
        settled = len(relay.passes)
        await asyncio.sleep(0.2)
        assert len(relay.passes) == settled  # now waiting IDLE_PAUSE_S


async def test_it_outlives_a_database_outage_and_logs_it_once_per_change(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    monkeypatch.setattr(relaying, "retry_delay", lambda _failures: 0.01)
    monkeypatch.setattr(relaying, "IDLE_PAUSE_S", 0.01)
    relay = ScriptedRelay()
    loop = RelayLoop(relay)
    async with running(loop):
        await until(lambda: len(relay.passes) >= 2)
        assert loop.report()["outbox_relay"]["state"] == "publishing"
        relay.fails = relay.lag_fails = ConnectionError(PHONE)
        seen = len(relay.passes)
        await until(lambda: len(relay.passes) >= seen + 5)
        assert loop.report()["outbox_relay"]["state"] == "failing"
        relay.fails = relay.lag_fails = None
        seen = len(relay.passes)
        await until(lambda: len(relay.passes) >= seen + 3)
        assert loop.report()["outbox_relay"]["state"] == "publishing"
        assert loop.report()["outbox_relay"]["last_successful_pass"] is not None
    output = capsys.readouterr().out
    lines = relay_lines(output)
    assert lines.count(("outbox_relay_failing", "error")) == 1
    assert lines.count(("outbox_relay_recovered", "info")) == 1
    assert PHONE.removeprefix("+") not in output


async def test_ac3_a_backlog_warns_after_a_minute_pages_after_five_and_says_when_it_is_over(
    capsys: pytest.CaptureFixture[str],
) -> None:
    relay = ScriptedRelay()
    loop = RelayLoop(relay)

    async def settle() -> None:
        asked = relay.asked
        await until(lambda: relay.asked >= asked + 4)

    async with running(loop):
        await settle()
        assert loop.report()["outbox_relay"]["lag_over_seconds"] == 0
        relay.overdue_s = 61
        await settle()
        assert loop.report()["outbox_relay"]["lag_over_seconds"] == 60
        relay.overdue_s = 301
        await settle()
        assert loop.report()["outbox_relay"]["lag_over_seconds"] == 300
        relay.overdue_s = 2
        await settle()
        assert loop.report()["outbox_relay"]["lag_over_seconds"] == 0
    lag = [e for e in log_events(capsys.readouterr().out) if e["event"].startswith("outbox_lag")]
    # One line per change, however often it is measured: the alarm counts lines.
    assert [(e["event"], e["level"], e.get("over_seconds"), e.get("tenants")) for e in lag] == [
        ("outbox_lag", "warning", 60, 3),
        ("outbox_lag", "critical", 300, 3),
        ("outbox_lag_over", "info", None, None),
    ]


async def test_the_lag_is_measured_while_a_pass_hangs(capsys: pytest.CaptureFixture[str]) -> None:
    """A relay that is stuck is exactly when the page is needed."""
    relay = ScriptedRelay()
    relay.hold, relay.overdue_s = asyncio.Event(), 301
    async with running(RelayLoop(relay)):
        await until(lambda: relay.asked >= 4)
        relay.hold.set()
    assert ("outbox_lag", "critical") in relay_lines(capsys.readouterr().out)


@pytest.mark.parametrize("failing", [False, True])
async def test_a_shutdown_ends_every_wait_at_once_and_is_seen_inside_a_pass(
    failing: bool, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The waits are minutes here, and `running` allows 2 s: a container gets 30 s in all."""
    for pause in ("IDLE_PAUSE_S", "LAG_CHECK_S"):
        monkeypatch.setattr(relaying, pause, 60.0)
    monkeypatch.setattr(relaying, "retry_delay", lambda _failures: 60.0)
    relay = ScriptedRelay()
    relay.fails = ConnectionError() if failing else None
    async with running(RelayLoop(relay)) as drain:
        await until(lambda: len(relay.passes) == 1 and relay.asked == 1)
        assert relay.stopping is not None
        assert not relay.stopping()
        drain.request("test")
        assert relay.stopping()  # the pass stops between two rows
    assert len(relay.passes) == 1  # no further pass began
