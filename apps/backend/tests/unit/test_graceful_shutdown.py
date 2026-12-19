"""P1-S03-AC5 in real processes: a process that receives SIGTERM while a request or unit of work is in flight
stops accepting new work, finishes the one in flight within 30 s and exits 0 (backend LLD 6.8).

`shutdown_child.py` runs the real serving paths (uvicorn through `serve_http` for api and gateway,
`run_service` for worker and scheduler). On Windows the child raises SIGTERM in itself, because Windows cannot
deliver a POSIX signal to another process; on POSIX the parent sends it as ECS does. The module tests start
the real `python -m clinic.entrypoints.<process>` commands. No test reaches a database.
"""

import asyncio
import json
import os
import signal
import sys
import time
from pathlib import Path
from typing import Any

import httpx
import pytest

from clinic.entrypoints.lifecycle import GRACEFUL_SHUTDOWN_SECONDS

from .shutdown_child import HOLD_SECONDS
from .test_lifecycle import free_port

BACKEND_DIR = Path(__file__).resolve().parents[2]
CHILD = "tests.unit.shutdown_child"
POSIX_ONLY = pytest.mark.skipif(
    sys.platform == "win32",
    reason="Windows cannot send a POSIX SIGTERM to another process: Popen.send_signal(SIGTERM) and "
    "terminate() call TerminateProcess, a hard kill. On Windows the same handlers are proven by a SIGTERM "
    "the child raises in itself (signal_from='self').",
)
SIGNAL_SOURCES = ["self", pytest.param("parent", marks=POSIX_ONLY)]
# Made-up values for the processes started from their modules; no database is reached.
MODULE_ENV = {
    "META_APP_SECRETS": "made-up-meta-app-secret-0123456789abcdef",
    "DB_GATEWAY_PASSWORD": "made-up-gateway-password",
    "DB_HOST": "127.0.0.1",
    "SUPABASE_PROJECT_REF": "",
}


def log_events(output: bytes) -> list[dict[str, Any]]:
    lines = output.decode("utf-8", errors="replace").splitlines()
    return [json.loads(line) for line in lines if line.startswith("{")]


async def start(*args: str, env: dict[str, str] | None = None) -> asyncio.subprocess.Process:
    return await asyncio.create_subprocess_exec(
        sys.executable,
        *args,
        stdout=asyncio.subprocess.PIPE,
        stderr=asyncio.subprocess.PIPE,
        env=os.environ | (env or {}),
        cwd=BACKEND_DIR,
    )


async def stop_if_running(process: asyncio.subprocess.Process) -> None:
    if process.returncode is None:
        process.kill()
        await process.communicate()


async def wait_until_serving(port: int, process: asyncio.subprocess.Process, within: float = 30.0) -> None:
    deadline = time.monotonic() + within
    async with httpx.AsyncClient(base_url=f"http://127.0.0.1:{port}", timeout=5.0) as client:
        while True:
            if process.returncode is not None:
                pytest.fail(f"the process exited with {process.returncode} before serving")
            try:
                if (await client.get("/healthz")).status_code == 200:
                    return
            except httpx.TransportError:
                if time.monotonic() > deadline:
                    raise
            await asyncio.sleep(0.1)


async def refused(port: int, within: float) -> None:
    """Returns once a new connection to `port` is refused; connections accepted before then are closed."""
    deadline = time.monotonic() + within
    while time.monotonic() < deadline:
        try:
            _, writer = await asyncio.open_connection("127.0.0.1", port)
            writer.close()
            await writer.wait_closed()
        except ConnectionRefusedError:
            return
        except ConnectionResetError:
            pass  # accepted while the listener was closing: only a refusal proves that the port is closed
        await asyncio.sleep(0.05)
    pytest.fail(f"new connections were still accepted {within} s after SIGTERM")


@pytest.mark.parametrize("signal_from", SIGNAL_SOURCES)
@pytest.mark.parametrize("kind", ["api", "gateway"])
async def test_sigterm_during_a_request_refuses_new_connections_finishes_it_and_exits_0(
    kind: str, signal_from: str
) -> None:
    port = free_port()
    child = await start("-m", CHILD, kind, str(port), signal_from)
    try:
        await wait_until_serving(port, child)
        async with httpx.AsyncClient(timeout=GRACEFUL_SHUTDOWN_SECONDS) as client:
            started = time.monotonic()
            in_flight = asyncio.create_task(client.get(f"http://127.0.0.1:{port}/readyz"))
            if signal_from == "parent":
                await asyncio.sleep(0.5)
                child.send_signal(signal.SIGTERM)
            await refused(port, within=HOLD_SECONDS - 0.5)
            assert not in_flight.done()  # new connections refused while this request is still running
            response = await in_flight
        stdout, _ = await asyncio.wait_for(child.communicate(), GRACEFUL_SHUTDOWN_SECONDS)
        elapsed = time.monotonic() - started
    finally:
        await stop_if_running(child)
    assert (response.status_code, response.json()) == (200, {"status": "ready"})
    assert child.returncode == 0
    assert elapsed < GRACEFUL_SHUTDOWN_SECONDS
    events = log_events(stdout)
    assert [e["what"] for e in events if e["event"] == "child_work_finished"] == ["request"]
    [stopped] = [e for e in events if e["event"] == "process_stopped"]
    assert (stopped["process"], stopped["reason"]) == (kind, "SIGTERM")


@pytest.mark.parametrize("signal_from", SIGNAL_SOURCES)
@pytest.mark.parametrize("kind", ["worker", "consumer"])
async def test_sigterm_during_a_worker_unit_reports_draining_finishes_the_unit_and_exits_0(
    kind: str, signal_from: str
) -> None:
    """`consumer` is P4-S03-AC3: the unit is a queue message, handled by the worker's own poll loops."""
    port = free_port()
    child = await start("-m", CHILD, kind, str(port), signal_from)
    try:
        await wait_until_serving(port, child)
        started = time.monotonic()
        if signal_from == "parent":
            await asyncio.sleep(0.5)
            child.send_signal(signal.SIGTERM)
        async with httpx.AsyncClient(base_url=f"http://127.0.0.1:{port}", timeout=5.0) as client:
            readiness = await client.get("/readyz")
            for _ in range(20):
                if readiness.status_code == 503:
                    break
                await asyncio.sleep(0.05)
                readiness = await client.get("/readyz")
        stdout, _ = await asyncio.wait_for(child.communicate(), GRACEFUL_SHUTDOWN_SECONDS)
        elapsed = time.monotonic() - started
    finally:
        await stop_if_running(child)
    assert (readiness.status_code, readiness.json()["status"]) == (503, "draining")
    assert child.returncode == 0
    assert elapsed < GRACEFUL_SHUTDOWN_SECONDS
    events = log_events(stdout)
    if kind == "consumer":
        assert [e["count"] for e in events if e["event"] == "child_messages_left"] == [0]
    work = [(e["event"], e["what"]) for e in events if e["event"].startswith("child_work_")]
    assert work == [("child_work_started", "unit"), ("child_work_finished", "unit")]
    [stopped] = [e for e in events if e["event"] == "process_stopped"]
    assert (stopped["process"], stopped["reason"]) == ("worker", "SIGTERM")


@pytest.mark.parametrize(
    ("module", "port_variable"), [("worker", "WORKER_HEALTH_PORT"), ("scheduler", "SCHEDULER_HEALTH_PORT")]
)
async def test_the_worker_and_the_scheduler_serve_a_health_port_and_report_an_unreachable_database(
    module: str, port_variable: str
) -> None:
    port, closed = free_port(), free_port()
    env = MODULE_ENV | {port_variable: str(port), "DB_PORT": str(closed)}
    child = await start("-m", f"clinic.entrypoints.{module}", env=env)
    try:
        await wait_until_serving(port, child)
        async with httpx.AsyncClient(base_url=f"http://127.0.0.1:{port}", timeout=10.0) as client:
            readiness = await client.get("/readyz")
    finally:
        await stop_if_running(child)
    assert (readiness.status_code, readiness.json()) == (503, {"status": "unavailable"})


@POSIX_ONLY
@pytest.mark.parametrize(
    ("module", "port_variable"),
    [
        ("api", "API_PORT"),
        ("gateway", "GATEWAY_PORT"),
        ("worker", "WORKER_HEALTH_PORT"),
        ("scheduler", "SCHEDULER_HEALTH_PORT"),
    ],
)
async def test_sigterm_from_outside_stops_each_process_with_exit_0(module: str, port_variable: str) -> None:
    port, closed = free_port(), free_port()
    env = MODULE_ENV | {port_variable: str(port), "DB_PORT": str(closed)}
    child = await start("-m", f"clinic.entrypoints.{module}", env=env)
    try:
        await wait_until_serving(port, child)
        child.send_signal(signal.SIGTERM)
        stdout, _ = await asyncio.wait_for(child.communicate(), GRACEFUL_SHUTDOWN_SECONDS)
    finally:
        await stop_if_running(child)
    assert child.returncode == 0
    [stopped] = [e for e in log_events(stdout) if e["event"] == "process_stopped"]
    assert (stopped["process"], stopped["reason"]) == (module, "SIGTERM")
