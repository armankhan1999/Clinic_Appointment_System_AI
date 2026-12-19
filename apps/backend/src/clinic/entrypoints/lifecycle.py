"""Health, readiness and graceful SIGTERM shutdown for every process (P1-S03-T02; backend LLD 6.8).

api and gateway (`serve_http`): on SIGTERM uvicorn 0.54 closes its listening socket, so no new connection is
accepted, lets the requests in flight finish for up to GRACEFUL_SHUTDOWN_SECONDS, cancels any still running,
runs the app's shutdown, then re-raises the signal under the handler that was installed before it started
(`uvicorn.Server.capture_signals`). Python's default SIGTERM action would then end the process by the signal
(exit 143 on Linux), so `serve_http` installs a handler that returns instead, and the process exits 0.

worker and scheduler (`run_service`): no HTTP except a health port on 127.0.0.1 for the container health
check. `/healthz` answers while the process lives; `/readyz` answers 200 while the process takes work and the
database answers within 5 s, 503 `draining` once a shutdown is requested, 503 `unavailable` otherwise, and
adds what the process reports about its work (the worker: the last successful poll of each queue). On
SIGTERM or SIGINT the process takes no new work (`Drain.unit` refuses it), lets the work in flight finish for
up to GRACEFUL_SHUTDOWN_SECONDS and exits 0. Work still running then is cancelled (an unacknowledged queue
message is delivered again) and the process exits 1, as it does when its work loop fails or ends on its own.
"""

from __future__ import annotations

import asyncio
import contextlib
import signal
import socket
from collections.abc import AsyncIterator, Callable, Coroutine, Generator, Iterator, Mapping
from types import FrameType
from typing import Any, Final

import structlog
import uvicorn
from fastapi import FastAPI
from fastapi.responses import JSONResponse

from clinic.config import AppRoleSettings, DbTarget
from clinic.db.session import make_engine
from clinic.entrypoints.startup import HOST
from clinic.shared.db.readiness import database_probe
from clinic.shared.health import Readiness, is_ready
from clinic.shared.observability import safe_exception_fields

__all__ = [
    "GRACEFUL_SHUTDOWN_SECONDS",
    "HOST",
    "Drain",
    "DrainingError",
    "database_readiness",
    "dispose_within",
    "drain_on_signals",
    "health_app",
    "no_work",
    "run_process",
    "run_service",
    "serve_http",
]

log = structlog.get_logger(__name__)

# P1-S03-AC5: what is in flight at SIGTERM gets 30 s to finish. uvicorn's timeout takes whole seconds.
GRACEFUL_SHUTDOWN_SECONDS: Final = 30
EXIT_OK: Final = 0
EXIT_FAILURE: Final = 1
SHUTDOWN_SIGNALS: Final = (signal.SIGTERM, signal.SIGINT)
# The health port answers probes only; its connections close well within this once the process stops.
_HEALTH_PORT_STOP_SECONDS: Final = 5
# Closing connections to a database that stopped answering must not outlast the container's stop timeout.
_DISPOSE_SECONDS: Final = 5.0

type Work = Callable[[Drain], Coroutine[Any, Any, None]]
# Queue names, states and times only: whoever reaches the health port reads it.
type Report = Callable[[], Mapping[str, object]]


class DrainingError(RuntimeError):
    """The process is shutting down and takes no new work."""


class Drain:
    """Whether the process still takes work, and how many units of work are in flight."""

    def __init__(self) -> None:
        self._requested = asyncio.Event()
        self._idle = asyncio.Event()
        self._idle.set()
        self._in_flight = 0
        self.reason: str | None = None

    @property
    def requested(self) -> bool:
        return self._requested.is_set()

    @property
    def in_flight(self) -> int:
        return self._in_flight

    def request(self, reason: str) -> None:
        """Stop taking new work. Only the first request counts."""
        if self.requested:
            return
        self.reason = reason
        self._requested.set()
        log.info("shutdown_requested", reason=reason, in_flight=self._in_flight)

    async def wait_requested(self) -> None:
        await self._requested.wait()

    async def pause(self, seconds: float) -> None:
        """Wait, but not through a shutdown."""
        with contextlib.suppress(TimeoutError):
            async with asyncio.timeout(seconds):
                await self._requested.wait()

    @contextlib.contextmanager
    def unit(self) -> Iterator[None]:
        """One unit of work (a queue message, a job run), refused once a shutdown is requested."""
        if self.requested:
            raise DrainingError("shutting down: no new work is taken")
        self._in_flight += 1
        self._idle.clear()
        try:
            yield
        finally:
            self._in_flight -= 1
            if not self._in_flight:
                self._idle.set()

    async def wait_until_idle(self) -> None:
        await self._idle.wait()

    async def wait_idle(self, within: float) -> bool:
        """Whether nothing is in flight within `within` seconds."""
        try:
            async with asyncio.timeout(within):
                await self._idle.wait()
        except TimeoutError:
            return False
        return True


async def no_work(drain: Drain) -> None:
    """The work loop of a process with nothing built for it yet: it takes no work and ends on shutdown."""
    await drain.wait_requested()


@contextlib.contextmanager
def drain_on_signals(drain: Drain, loop: asyncio.AbstractEventLoop) -> Iterator[None]:
    """SIGTERM and SIGINT request the drain while the block runs; the previous handlers come back after it.

    `signal.signal`, not `loop.add_signal_handler`, which Windows' event loop does not implement, so the
    handler the Windows tests prove is the one that runs on Linux. It only schedules the request on the loop.
    """

    def handler(signum: int, _frame: FrameType | None) -> None:
        loop.call_soon_threadsafe(drain.request, signal.Signals(signum).name)

    previous = {sig: signal.signal(sig, handler) for sig in SHUTDOWN_SIGNALS}
    try:
        yield
    finally:
        for sig, handler_before in previous.items():
            signal.signal(sig, handler_before)


def nothing_to_report() -> Mapping[str, object]:
    return {}


def health_app(drain: Drain, probe: Readiness, report: Report = nothing_to_report) -> FastAPI:
    """`/healthz` and `/readyz` for a process that serves no other HTTP. `/readyz` answers a status word and
    the process's `report`."""
    app = FastAPI(title="SlotSense AI health port", openapi_url=None, docs_url=None, redoc_url=None)

    @app.get("/healthz", include_in_schema=False)
    async def healthz() -> dict[str, str]:
        return {"status": "ok"}

    def answer(status: str, status_code: int) -> JSONResponse:
        return JSONResponse({"status": status, **report()}, status_code=status_code)

    @app.get("/readyz", include_in_schema=False)
    async def readyz() -> JSONResponse:
        if drain.requested:
            return answer("draining", 503)
        ready = await is_ready(probe)
        if drain.requested:
            return answer("draining", 503)
        return answer("ready", 200) if ready else answer("unavailable", 503)

    return app


class _HealthServer(uvicorn.Server):
    """uvicorn serving the health port. The process owns SIGTERM and SIGINT (`drain_on_signals`), not this
    server, so the health port keeps answering `draining` while the work in flight finishes."""

    @contextlib.contextmanager
    def capture_signals(self) -> Generator[None]:
        yield


async def run_service(
    process: str,
    *,
    port: int,
    probe: Readiness,
    work: Work,
    report: Report = nothing_to_report,
    grace_seconds: float = GRACEFUL_SHUTDOWN_SECONDS,
) -> int:
    """Serve the health port and run `work` until SIGTERM or SIGINT; returns the process exit code."""
    try:
        # Bound here rather than by uvicorn, whose bind failure exits the whole process from inside its task.
        listener = socket.create_server((HOST, port))
    except OSError as exc:
        log.error("health_port_unavailable", process=process, port=port, **safe_exception_fields(exc))
        return EXIT_FAILURE
    drain = Drain()
    config = uvicorn.Config(
        health_app(drain, probe, report),
        host=HOST,
        port=port,
        lifespan="off",
        access_log=False,
        log_config=None,
        timeout_graceful_shutdown=_HEALTH_PORT_STOP_SECONDS,
    )
    server = _HealthServer(config)
    with drain_on_signals(drain, asyncio.get_running_loop()):
        health = asyncio.create_task(server.serve(sockets=[listener]))
        log.info("health_port_listening", process=process, host=HOST, port=port)
        running = asyncio.create_task(work(drain))
        requested = asyncio.create_task(drain.wait_requested())
        try:
            await asyncio.wait({running, requested, health}, return_when=asyncio.FIRST_COMPLETED)
            code = await _wind_down(process, drain, running, health, grace_seconds)
        finally:
            requested.cancel()
            server.should_exit = True
            await _stopped(process, health)
    return code


async def _wind_down(
    process: str, drain: Drain, running: asyncio.Task[None], health: asyncio.Task[None], grace_seconds: float
) -> int:
    if running.done() and not drain.requested:
        failure = None if running.cancelled() else running.exception()
        if failure is None:
            log.error("process_work_ended", process=process)
        else:
            log.error("process_work_failed", process=process, **safe_exception_fields(failure))
        return EXIT_FAILURE
    if health.done() and not drain.requested:
        log.error("health_port_stopped", process=process)
        drain.request("health_port_stopped")
    try:
        async with asyncio.timeout(grace_seconds):
            await asyncio.wait({running})
            await drain.wait_until_idle()
    except TimeoutError:
        log.error(
            "shutdown_incomplete", process=process, in_flight=drain.in_flight, grace_seconds=grace_seconds
        )
        running.cancel()
        await asyncio.wait({running})
        return EXIT_FAILURE
    failure = None if running.cancelled() else running.exception()
    if failure is not None:
        log.error("process_work_failed", process=process, **safe_exception_fields(failure))
        return EXIT_FAILURE
    if health.done():
        return EXIT_FAILURE
    log.info("process_stopped", process=process, reason=drain.reason)
    return EXIT_OK


async def _stopped(process: str, health: asyncio.Task[None]) -> None:
    try:
        await health
    except Exception as exc:  # the process is already stopping; the failure is logged by type only
        log.error("health_port_failed", process=process, **safe_exception_fields(exc))


async def run_process(process: str, *, settings: AppRoleSettings, port: int, work: Work) -> int:
    """`run_service`, ready while the database answers."""
    async with database_readiness(process, settings) as probe:
        return await run_service(process, port=port, probe=probe, work=work)


@contextlib.asynccontextmanager
async def database_readiness(process: str, settings: AppRoleSettings) -> AsyncIterator[Readiness]:
    """Whether the database answers clinic_app (backend LLD 11.2), on an engine of its own."""
    engine = make_engine(DbTarget.app(settings), settings)
    try:
        yield database_probe(engine)
    finally:
        await dispose_within(process, engine.dispose())


async def dispose_within(process: str, disposal: Coroutine[Any, Any, None]) -> None:
    """Close database connections, but not for longer than a stopping process can wait."""
    try:
        async with asyncio.timeout(_DISPOSE_SECONDS):
            await disposal
    except TimeoutError:
        log.warning("database_dispose_timeout", process=process, seconds=_DISPOSE_SECONDS)


class _Stopped(BaseException):
    """Raised by the SIGTERM handler of `serve_http`: uvicorn has finished its graceful shutdown, or had not
    started. A BaseException, so no `except Exception` on the way out can swallow it."""


def serve_http(process: str, app: str | FastAPI, **options: Any) -> None:
    """`uvicorn.run` with a GRACEFUL_SHUTDOWN_SECONDS graceful shutdown that returns after SIGTERM."""

    def stopped(_signum: int, _frame: FrameType | None) -> None:
        raise _Stopped

    previous = signal.signal(signal.SIGTERM, stopped)
    try:
        uvicorn.run(app, **options, timeout_graceful_shutdown=GRACEFUL_SHUTDOWN_SECONDS)
    except _Stopped:
        log.info("process_stopped", process=process, reason="SIGTERM")
    finally:
        signal.signal(signal.SIGTERM, previous)
