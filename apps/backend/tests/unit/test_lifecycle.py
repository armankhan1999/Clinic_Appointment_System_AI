"""P1-S03-T02 (P1-S03-AC2, AC5; backend LLD 6.8): health, readiness and graceful SIGTERM shutdown.

The worker and the scheduler serve no HTTP except a health port on 127.0.0.1: `/healthz` while the process
lives, `/readyz` 200 while the database answers within its 5 s budget and the process takes work, 503
otherwise. On SIGTERM (or SIGINT) they stop taking new work, answer 503 `draining`, let the work in flight
finish for up to 30 s and exit 0. The api and the gateway run under uvicorn with a 30 s graceful shutdown and
exit 0 after it.

Signals are raised in this process with `signal.raise_signal` against the real handlers, because Windows
cannot send a POSIX signal to another process; `test_graceful_shutdown.py` runs the same paths as child
processes.
"""

import asyncio
import json
import signal
import socket
import time
from collections.abc import Awaitable, Callable, Iterator
from types import FrameType
from typing import Any

import httpx
import pytest

from clinic.entrypoints import lifecycle
from clinic.entrypoints.lifecycle import (
    GRACEFUL_SHUTDOWN_SECONDS,
    Drain,
    DrainingError,
    drain_on_signals,
    health_app,
    no_work,
    run_service,
    serve_http,
)
from clinic.observability import configure_logging
from clinic.shared import health


def log_events(output: str) -> list[dict[str, Any]]:
    return [json.loads(line) for line in output.splitlines() if line.startswith("{")]


def free_port() -> int:
    with socket.socket() as probe:
        probe.bind(("127.0.0.1", 0))
        return int(probe.getsockname()[1])


async def ready() -> bool:
    return True


async def not_ready() -> bool:
    return False


async def broken() -> bool:
    raise ConnectionError("password authentication failed for user clinic_app at 10.0.0.5")


@pytest.fixture(autouse=True)
def signal_guard() -> Iterator[list[int]]:
    """Catches a signal no handler under test took, so a broken handler fails the test instead of ending
    pytest (SIGTERM's default action) or interrupting it (SIGINT)."""
    caught: list[int] = []

    def record(signum: int, _frame: FrameType | None) -> None:
        caught.append(signum)

    previous = {sig: signal.signal(sig, record) for sig in (signal.SIGTERM, signal.SIGINT)}
    yield caught
    for sig, handler in previous.items():
        signal.signal(sig, handler)


@pytest.fixture(autouse=True)
def json_logs() -> None:
    configure_logging("INFO")


def http(port: int) -> httpx.AsyncClient:
    return httpx.AsyncClient(base_url=f"http://127.0.0.1:{port}", timeout=5.0)


async def wait_until_serving(port: int, within: float = 10.0) -> None:
    deadline = time.monotonic() + within
    async with http(port) as client:
        while True:
            try:
                if (await client.get("/healthz")).status_code == 200:
                    return
            except httpx.TransportError:
                if time.monotonic() > deadline:
                    raise
            await asyncio.sleep(0.05)


async def readiness_until(port: int, accept: Callable[[httpx.Response], bool]) -> httpx.Response:
    async with http(port) as client:
        for _ in range(40):
            response = await client.get("/readyz")
            if accept(response):
                return response
            await asyncio.sleep(0.05)
    pytest.fail("readiness never reached the expected state")


# --- the drain state ---


def test_a_new_drain_takes_work_and_has_nothing_in_flight() -> None:
    drain = Drain()
    assert (drain.requested, drain.reason, drain.in_flight) == (False, None, 0)


def test_a_unit_counts_as_in_flight_until_it_ends() -> None:
    drain = Drain()
    with drain.unit():
        assert drain.in_flight == 1
        with drain.unit():
            assert drain.in_flight == 2
        assert drain.in_flight == 1
    assert drain.in_flight == 0


def test_a_unit_that_fails_is_no_longer_in_flight() -> None:
    drain = Drain()
    with pytest.raises(RuntimeError), drain.unit():
        raise RuntimeError("handler failed")
    assert drain.in_flight == 0


def test_once_draining_no_new_unit_starts_and_the_first_reason_is_logged_once(
    capsys: pytest.CaptureFixture[str],
) -> None:
    drain = Drain()
    drain.request("SIGTERM")
    drain.request("SIGINT")
    assert (drain.requested, drain.reason) == (True, "SIGTERM")
    with pytest.raises(DrainingError), drain.unit():
        pytest.fail("a unit started while draining")
    assert drain.in_flight == 0
    requested = [e for e in log_events(capsys.readouterr().out) if e["event"] == "shutdown_requested"]
    assert [(e["reason"], e["in_flight"]) for e in requested] == [("SIGTERM", 0)]


async def test_wait_idle_returns_once_the_work_in_flight_ends() -> None:
    drain = Drain()
    release = asyncio.Event()

    async def one_unit() -> None:
        with drain.unit():
            await release.wait()

    task = asyncio.create_task(one_unit())
    await asyncio.sleep(0)
    assert drain.in_flight == 1
    assert await drain.wait_idle(0.05) is False
    release.set()
    assert await drain.wait_idle(1.0) is True
    await task


async def test_wait_idle_is_immediate_with_nothing_in_flight() -> None:
    assert await Drain().wait_idle(0) is True


async def test_no_work_takes_nothing_and_returns_once_shutdown_is_requested() -> None:
    drain = Drain()
    task = asyncio.create_task(no_work(drain))
    await asyncio.sleep(0.02)
    assert not task.done()
    drain.request("SIGTERM")
    await asyncio.wait_for(task, 1.0)
    assert drain.in_flight == 0


# --- the health port's answers ---


def health_client(drain: Drain, probe: Callable[[], Awaitable[bool]]) -> httpx.AsyncClient:
    transport = httpx.ASGITransport(app=health_app(drain, probe))
    return httpx.AsyncClient(transport=transport, base_url="http://health.test")


@pytest.mark.parametrize(
    ("probe", "status", "body"),
    [(ready, 200, "ready"), (not_ready, 503, "unavailable"), (broken, 503, "unavailable")],
)
async def test_readyz_reports_whether_the_database_answers(
    probe: Callable[[], Awaitable[bool]], status: int, body: str, capsys: pytest.CaptureFixture[str]
) -> None:
    async with health_client(Drain(), probe) as client:
        live = await client.get("/healthz")
        readiness = await client.get("/readyz")
    assert (live.status_code, live.json()) == (200, {"status": "ok"})
    assert (readiness.status_code, readiness.json()) == (status, {"status": body})
    output = capsys.readouterr().out
    assert "10.0.0.5" not in readiness.text + output
    assert "clinic_app" not in readiness.text + output


async def test_a_broken_probe_is_logged_by_type_only(capsys: pytest.CaptureFixture[str]) -> None:
    async with health_client(Drain(), broken) as client:
        await client.get("/readyz")
    [failed] = [e for e in log_events(capsys.readouterr().out) if e["event"] == "readiness_failed"]
    assert failed["error"] == "ConnectionError"


async def test_readyz_is_503_draining_without_asking_the_database_once_shutdown_is_requested() -> None:
    asked: list[bool] = []

    async def counted() -> bool:
        asked.append(True)
        return True

    drain = Drain()
    drain.request("SIGTERM")
    async with health_client(drain, counted) as client:
        live = await client.get("/healthz")
        readiness = await client.get("/readyz")
    assert (live.status_code, live.json()) == (200, {"status": "ok"})
    assert (readiness.status_code, readiness.json()) == (503, {"status": "draining"})
    assert asked == []


async def test_the_health_port_exposes_no_docs() -> None:
    async with health_client(Drain(), ready) as client:
        answers = [await client.get(path) for path in ("/openapi.json", "/docs", "/redoc")]
    assert [answer.status_code for answer in answers] == [404, 404, 404]


# --- the readiness budget shared by every process ---


def test_the_readiness_budget_is_5_seconds() -> None:
    assert health.READINESS_TIMEOUT_S == 5.0


async def test_a_probe_that_hangs_is_not_ready_once_the_budget_runs_out(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    monkeypatch.setattr(health, "READINESS_TIMEOUT_S", 0.2)

    async def hangs() -> bool:
        await asyncio.sleep(60)
        return True

    started = time.perf_counter()
    assert await health.is_ready(hangs) is False
    assert time.perf_counter() - started < 1.0
    [failed] = [e for e in log_events(capsys.readouterr().out) if e["event"] == "readiness_failed"]
    assert failed["error"] == "TimeoutError"


# --- signals ---


@pytest.mark.parametrize("sig", [signal.SIGTERM, signal.SIGINT])
async def test_a_shutdown_signal_requests_the_drain_and_the_previous_handler_comes_back(
    sig: signal.Signals, signal_guard: list[int]
) -> None:
    before = signal.getsignal(sig)
    drain = Drain()
    with drain_on_signals(drain, asyncio.get_running_loop()):
        signal.raise_signal(sig)
        await asyncio.wait_for(drain.wait_requested(), 1.0)
    assert drain.reason == sig.name
    assert signal.getsignal(sig) == before
    assert signal_guard == []


# --- the worker and scheduler runtime, on a real health port ---


async def test_sigterm_lets_the_unit_in_flight_finish_takes_no_new_work_and_exits_0(
    capsys: pytest.CaptureFixture[str], signal_guard: list[int]
) -> None:
    port = free_port()
    started: list[int] = []
    finished: list[int] = []
    in_flight = asyncio.Event()
    release = asyncio.Event()

    async def work(drain: Drain) -> None:
        while not drain.requested:
            with drain.unit():
                started.append(len(started))
                in_flight.set()
                await release.wait()
                finished.append(len(finished))

    service = asyncio.create_task(run_service("worker", port=port, probe=ready, work=work))
    await wait_until_serving(port)
    await asyncio.wait_for(in_flight.wait(), 5.0)
    async with http(port) as client:
        assert (await client.get("/readyz")).json() == {"status": "ready"}

    signal.raise_signal(signal.SIGTERM)  # what ECS sends on scale-in, here while a unit is in flight
    draining = await readiness_until(port, lambda response: response.status_code == 503)
    assert draining.json() == {"status": "draining"}
    assert not service.done()  # still waiting for the unit in flight

    release.set()
    assert await asyncio.wait_for(service, 5.0) == 0
    assert (started, finished) == ([0], [0])  # the unit finished and nothing new was taken
    assert signal_guard == []
    with pytest.raises(httpx.TransportError):
        async with http(port) as client:
            await client.get("/healthz")
    events = log_events(capsys.readouterr().out)
    names = [e["event"] for e in events]
    assert names.index("health_port_listening") < names.index("shutdown_requested")
    assert names.index("shutdown_requested") < names.index("process_stopped")
    [stopped] = [e for e in events if e["event"] == "process_stopped"]
    assert (stopped["process"], stopped["reason"]) == ("worker", "SIGTERM")


async def test_work_still_in_flight_after_the_grace_period_is_cancelled_and_exits_1(
    capsys: pytest.CaptureFixture[str],
) -> None:
    port = free_port()
    in_flight = asyncio.Event()
    cancelled: list[bool] = []

    async def stubborn(drain: Drain) -> None:
        with drain.unit():
            in_flight.set()
            try:
                await asyncio.sleep(60)
            except asyncio.CancelledError:
                cancelled.append(True)
                raise

    service = asyncio.create_task(
        run_service("scheduler", port=port, probe=ready, work=stubborn, grace_seconds=0.3)
    )
    await wait_until_serving(port)
    await asyncio.wait_for(in_flight.wait(), 5.0)
    signal.raise_signal(signal.SIGTERM)
    assert await asyncio.wait_for(service, 5.0) == 1
    assert cancelled == [True]
    [incomplete] = [e for e in log_events(capsys.readouterr().out) if e["event"] == "shutdown_incomplete"]
    assert (incomplete["process"], incomplete["in_flight"]) == ("scheduler", 1)


async def test_a_failing_work_loop_stops_the_process_with_exit_1_and_no_error_text(
    capsys: pytest.CaptureFixture[str],
) -> None:
    async def fails(_drain: Drain) -> None:
        raise RuntimeError("queue body for +12025550150")

    assert await asyncio.wait_for(run_service("worker", port=free_port(), probe=ready, work=fails), 10.0) == 1
    output = capsys.readouterr().out
    assert "+12025550150" not in output
    [failed] = [e for e in log_events(output) if e["event"] == "process_work_failed"]
    assert (failed["process"], failed["error"]) == ("worker", "RuntimeError")


async def test_a_work_loop_that_ends_before_any_shutdown_request_exits_1(
    capsys: pytest.CaptureFixture[str],
) -> None:
    async def ends(_drain: Drain) -> None:
        return None

    assert await asyncio.wait_for(run_service("worker", port=free_port(), probe=ready, work=ends), 10.0) == 1
    assert "process_work_ended" in [e["event"] for e in log_events(capsys.readouterr().out)]


async def test_a_busy_health_port_exits_1_before_any_work_starts(capsys: pytest.CaptureFixture[str]) -> None:
    started: list[bool] = []

    async def work(drain: Drain) -> None:
        started.append(True)
        await drain.wait_requested()

    with socket.create_server(("127.0.0.1", 0)) as taken:
        port = int(taken.getsockname()[1])
        assert await asyncio.wait_for(run_service("worker", port=port, probe=ready, work=work), 10.0) == 1
    assert started == []
    [busy] = [e for e in log_events(capsys.readouterr().out) if e["event"] == "health_port_unavailable"]
    assert (busy["process"], busy["port"]) == ("worker", port)


# --- api and gateway: uvicorn's graceful shutdown ---


class UvicornRun:
    def __init__(self, on_run: Callable[[], None] | None = None) -> None:
        self.calls: list[tuple[object, dict[str, Any]]] = []
        self.on_run = on_run

    def __call__(self, app: object, **options: Any) -> None:
        self.calls.append((app, options))
        if self.on_run is not None:
            self.on_run()


def test_serve_http_gives_requests_in_flight_30_seconds(monkeypatch: pytest.MonkeyPatch) -> None:
    run = UvicornRun()
    monkeypatch.setattr("uvicorn.run", run)
    serve_http("api", "clinic.api.app:create_app", host="127.0.0.1", port=8091, factory=True)
    assert GRACEFUL_SHUTDOWN_SECONDS == 30
    assert run.calls == [
        (
            "clinic.api.app:create_app",
            {"host": "127.0.0.1", "port": 8091, "factory": True, "timeout_graceful_shutdown": 30},
        )
    ]


def test_the_sigterm_uvicorn_re_raises_after_its_graceful_shutdown_ends_the_process_with_exit_0(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str], signal_guard: list[int]
) -> None:
    """uvicorn 0.54 re-raises the SIGTERM it handled once its graceful shutdown is done, under the handler
    that was installed before it started (`Server.capture_signals`). Python's default action would end the
    process by the signal (exit 143); serve_http returns instead, so the process exits 0."""
    before = signal.getsignal(signal.SIGTERM)

    def re_raise() -> None:
        signal.raise_signal(signal.SIGTERM)

    monkeypatch.setattr("uvicorn.run", UvicornRun(on_run=re_raise))
    serve_http("gateway", "clinic.entrypoints.gateway:app")
    assert signal_guard == []
    assert signal.getsignal(signal.SIGTERM) == before
    [stopped] = [e for e in log_events(capsys.readouterr().out) if e["event"] == "process_stopped"]
    assert (stopped["process"], stopped["reason"]) == ("gateway", "SIGTERM")


def test_serve_http_restores_the_previous_sigterm_handler_after_a_normal_return(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    before = signal.getsignal(signal.SIGTERM)
    monkeypatch.setattr("uvicorn.run", UvicornRun())
    serve_http("api", "clinic.api.app:create_app")
    assert signal.getsignal(signal.SIGTERM) == before
    assert lifecycle.HOST == "127.0.0.1"
