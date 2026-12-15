"""P2-S02-AC3 at the API edge: a missing tenant context, found in process or by the database, is a 500
problem+json with code TENANT_CONTEXT_MISSING, no data, and a log line naming the route (backend LLD 6.3-6.5,
11.1). The database side against real Postgres is in tests/integration/test_unit_of_work_tenancy.py.
"""

import json

import httpx
import pytest
from fastapi import FastAPI
from sqlalchemy.exc import DBAPIError, ProgrammingError

from clinic.api.app import create_app
from clinic.observability import configure_logging
from clinic.shared.db.tenant_context import MISSING_CONTEXT_MESSAGE
from clinic.shared.tenancy import current_tenant

from .test_config import make_settings

PROBLEM_KEYS = {"type", "title", "status", "detail", "instance", "code", "request_id", "retryable"}
ROW_DATA = "+12025550150"  # synthetic phone that must never reach the response or the logs
STATEMENT = "select * from patients where phone = '+12025550150'"


class DriverError(Exception):
    """Stands in for the asyncpg error SQLAlchemy adapts (see tests/unit/test_unit_of_work.py)."""

    def __init__(self, message: str, sqlstate: str) -> None:
        super().__init__(message)
        self.sqlstate = sqlstate


def db_error(message: str, sqlstate: str = "42501") -> DBAPIError:
    return ProgrammingError(STATEMENT, None, DriverError(message, sqlstate))


async def ready() -> bool:
    return True


def app_with_probe_routes() -> FastAPI:
    app = create_app(make_settings(), readiness=ready)

    @app.get("/probe/in-process/{item_id}")
    async def in_process(item_id: str) -> dict[str, str]:
        return {"tenant": str(current_tenant().tenant_id), "item": item_id, "phone": ROW_DATA}

    @app.get("/probe/database/{item_id}")
    async def database(item_id: str) -> dict[str, str]:
        raise db_error(MISSING_CONTEXT_MESSAGE)

    @app.get("/probe/rls-violation")
    async def rls_violation() -> None:
        raise db_error('new row violates row-level security policy for table "patients"')

    return app


def client(app: FastAPI) -> httpx.AsyncClient:
    return httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://testserver")


def log_events(captured: str) -> list[dict[str, object]]:
    return [json.loads(line) for line in captured.splitlines() if line.strip().startswith("{")]


@pytest.mark.parametrize(
    ("path", "route", "source", "function"),
    [
        ("/probe/in-process/0193f6c2", "/probe/in-process/{item_id}", "process", "in_process"),
        ("/probe/database/0193f6c2", "/probe/database/{item_id}", "database", "database"),
    ],
)
async def test_missing_tenant_context_is_a_500_problem_without_data_logged_with_the_route(
    capsys: pytest.CaptureFixture[str], path: str, route: str, source: str, function: str
) -> None:
    configure_logging("INFO")
    async with client(app_with_probe_routes()) as c:
        response = await c.get(path, headers={"X-Request-ID": "req-tenant-0001"})

    assert response.status_code == 500
    assert response.headers["content-type"] == "application/problem+json"
    body = response.json()
    assert set(body) == PROBLEM_KEYS
    assert body["code"] == "TENANT_CONTEXT_MISSING"
    assert body["type"] == "urn:slotsense:problem:tenant-context-missing"
    assert (body["status"], body["retryable"], body["instance"]) == (500, False, path)
    assert body["request_id"] == response.headers["X-Request-ID"] == "req-tenant-0001"
    assert ROW_DATA not in response.text
    assert "select" not in response.text.lower()
    # Phase 1 response conventions still apply.
    assert response.headers["Cache-Control"] == "no-store"

    captured = capsys.readouterr().out
    events = log_events(captured)
    [missing] = [e for e in events if e["event"] == "tenant_context_missing"]
    assert missing["level"] == "error"
    assert (missing["route"], missing["method"], missing["source"]) == (route, "GET", source)
    assert missing["request_id"] == "req-tenant-0001"
    # The code location that ran without a context, never the exception message or SQL.
    where = missing["where"]
    assert isinstance(where, list)
    assert any(f"in {function}" in frame for frame in where), where
    [access] = [e for e in events if e["event"] == "http_request"]
    assert access["status"] == 500
    assert ROW_DATA not in captured


async def test_other_permission_errors_keep_the_phase1_500_envelope(
    capsys: pytest.CaptureFixture[str],
) -> None:
    configure_logging("INFO")
    async with client(app_with_probe_routes()) as c:
        response = await c.get("/probe/rls-violation")

    assert response.status_code == 500
    assert response.json()["error"]["code"] == "ERROR"
    assert "row-level security" not in response.text
    events = log_events(capsys.readouterr().out)
    assert not [e for e in events if e["event"] == "tenant_context_missing"]
    [unhandled] = [e for e in events if e["event"] == "http_unhandled_error"]
    assert unhandled["error"] == "ProgrammingError"
