"""P1-S03-AC2 (backend LLD 6.8): with the database unreachable, `/readyz` answers 503 within its 5 s budget in
every process, so the load balancer and ECS take the task out of service; with the database up it answers 200.

Unreachable means three things here, each with the real asyncpg connect path: a closed port (refused), a
listener that accepts TCP and never answers (a black-holed pooler: the timeout path), and an address that is
never routed (TEST-NET-1, RFC 5737). The engines use made-up passwords, and none of these endpoints ever asks
for one.
"""

import asyncio
import socket
import time
from collections.abc import AsyncIterator, Callable
from contextlib import asynccontextmanager

import httpx
import pytest
from fastapi import FastAPI
from pydantic import SecretStr
from sqlalchemy.ext.asyncio import AsyncEngine

from clinic.api.app import create_app
from clinic.config import DbTarget, Settings
from clinic.db.session import make_engine, make_session_factory
from clinic.entrypoints.gateway import create_gateway_app
from clinic.entrypoints.lifecycle import Drain, health_app
from clinic.shared.db import install_context_guard
from clinic.shared.db.readiness import database_probe
from clinic.shared.health import READINESS_TIMEOUT_S

# The probe is cut at the budget; the 503 then crosses the in-process ASGI transport.
RESPONSE_OVERHEAD_S = 0.5
UNROUTABLE = "192.0.2.1"  # TEST-NET-1: for documentation only, never routed (RFC 5737)
MADE_UP = SecretStr("made-up-password-never-sent")

type AppFactory = Callable[[Settings], tuple[FastAPI, AsyncEngine]]


def free_port() -> int:
    with socket.socket() as probe:
        probe.bind(("127.0.0.1", 0))
        return int(probe.getsockname()[1])


@asynccontextmanager
async def database_at(kind: str) -> AsyncIterator[tuple[str, int]]:
    if kind == "closed_port":
        yield "127.0.0.1", free_port()
    elif kind == "silent_listener":
        held: list[asyncio.StreamWriter] = []

        async def accept_and_say_nothing(_reader: asyncio.StreamReader, writer: asyncio.StreamWriter) -> None:
            held.append(writer)

        server = await asyncio.start_server(accept_and_say_nothing, "127.0.0.1", 0)
        try:
            yield "127.0.0.1", int(server.sockets[0].getsockname()[1])
        finally:
            for writer in held:
                writer.close()
            server.close()
            await server.wait_closed()
    else:
        yield UNROUTABLE, 5432


def api_app(settings: Settings) -> tuple[FastAPI, AsyncEngine]:
    engine = make_engine(DbTarget("clinic_app", settings.db_schema, MADE_UP), settings)
    install_context_guard(engine)
    return create_app(settings, session_factory=make_session_factory(engine)), engine


def gateway_app(settings: Settings) -> tuple[FastAPI, AsyncEngine]:
    engine = make_engine(DbTarget("clinic_gateway", settings.db_schema, MADE_UP), settings)
    return create_gateway_app(readiness=database_probe(engine)), engine


def health_port_app(settings: Settings) -> tuple[FastAPI, AsyncEngine]:
    engine = make_engine(DbTarget("clinic_app", settings.db_schema, MADE_UP), settings)
    return health_app(Drain(), database_probe(engine)), engine


PROCESSES: dict[str, AppFactory] = {
    "api": api_app,
    "gateway": gateway_app,
    "worker_and_scheduler": health_port_app,
}


async def timed_readyz(app: FastAPI) -> tuple[httpx.Response, float]:
    transport = httpx.ASGITransport(app=app)
    async with httpx.AsyncClient(transport=transport, base_url="http://readiness.test", timeout=30) as client:
        started = time.perf_counter()
        response = await client.get("/readyz")
        return response, time.perf_counter() - started


async def dispose(engine: AsyncEngine) -> None:
    async with asyncio.timeout(10):
        await engine.dispose()


@pytest.mark.parametrize("unreachable", ["closed_port", "silent_listener", "unroutable"])
@pytest.mark.parametrize("process", sorted(PROCESSES))
async def test_readyz_is_503_within_the_budget_when_the_database_is_unreachable(
    settings: Settings, process: str, unreachable: str
) -> None:
    async with database_at(unreachable) as (host, port):
        unreachable_settings = settings.model_copy(
            update={"db_host": host, "db_port": port, "supabase_project_ref": ""}
        )
        app, engine = PROCESSES[process](unreachable_settings)
        try:
            response, elapsed = await timed_readyz(app)
        finally:
            await dispose(engine)
    assert (response.status_code, response.json()) == (503, {"status": "unavailable"})
    assert elapsed < READINESS_TIMEOUT_S + RESPONSE_OVERHEAD_S, f"503 after {elapsed:.3f} s"
    if unreachable == "silent_listener":
        # The timeout path itself: the probe waited out the budget instead of failing fast.
        assert elapsed >= READINESS_TIMEOUT_S - 0.1, f"503 after {elapsed:.3f} s"


async def ready_or_not(app: FastAPI) -> httpx.Response:
    response, _ = await timed_readyz(app)
    return response


@pytest.mark.parametrize("process", ["api", "worker_and_scheduler"])
async def test_readyz_is_200_when_the_database_answers(settings: Settings, process: str) -> None:
    """As the test schema set's app role. The gateway's role has no password provisioned yet (report)."""
    engine = make_engine(DbTarget.test(settings), settings)
    if process == "api":
        install_context_guard(engine)
        app = create_app(settings, session_factory=make_session_factory(engine))
    else:
        app = health_app(Drain(), database_probe(engine))
    try:
        response = await ready_or_not(app)
    finally:
        await dispose(engine)
    assert (response.status_code, response.json()) == (200, {"status": "ready"})
