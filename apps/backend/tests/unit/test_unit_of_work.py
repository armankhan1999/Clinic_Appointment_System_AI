"""Tenant-bound unit of work, database router and the missing-context error (backend LLD 6.4; data LLD
2.4, 2.6).

These run without a database. The behaviour against Postgres with forced RLS (P2-S02-AC2, AC3) is in
tests/integration/test_unit_of_work_tenancy.py.
"""

import re
from collections.abc import AsyncIterator
from typing import Any
from uuid import UUID

import pytest
from pydantic import ValidationError
from sqlalchemy import event
from sqlalchemy.engine.interfaces import Dialect
from sqlalchemy.exc import DBAPIError, OperationalError, ProgrammingError
from sqlalchemy.ext.asyncio import AsyncEngine

from clinic.config import DbTarget
from clinic.db.session import connect_args
from clinic.shared.db.router import POOLED_ROUTE, DbRouter, UnknownDbRouteError
from clinic.shared.db.tenant_context import (
    MISSING_CONTEXT_MESSAGE,
    SET_CONTEXT,
    TRANSACTION_TIMEOUT,
    context_parameters,
    is_missing_tenant_context,
)
from clinic.shared.db.unit_of_work import UnitOfWork
from clinic.shared.tenancy import Actor, TenantContext

from .test_config import make_settings

TENANT_A = UUID("00000000-0000-7000-8000-00000000000a")
STAFF = Actor(kind="staff", audit_id="0193f6c2-7d1e-7000-8000-000000000001")


def context(db_route: str = POOLED_ROUTE) -> TenantContext:
    return TenantContext(
        tenant_id=TENANT_A, actor=STAFF, source="staff", request_id="req-12345678", db_route=db_route
    )


class DriverError(Exception):
    """Stands in for the asyncpg error SQLAlchemy adapts: `sqlstate` plus the server message as args[0].

    The real chain (asyncpg InsufficientPrivilegeError -> SQLAlchemy's adapted ProgrammingError ->
    sqlalchemy.exc.ProgrammingError) is exercised against Postgres in the integration suite.
    """

    def __init__(self, message: str, sqlstate: str | None) -> None:
        super().__init__(message)
        self.sqlstate = sqlstate


def db_error(message: str, sqlstate: str | None) -> DBAPIError:
    return ProgrammingError("select 1", None, DriverError(message, sqlstate))


class ConnectAttemptedError(Exception):
    """Raised by the do_connect listener so no network connection is ever opened."""


type Captured = tuple[list[dict[str, Any]], DbRouter]


@pytest.fixture
async def router() -> AsyncIterator[DbRouter]:
    settings = make_settings(db_ssl="disable")
    router = DbRouter.from_settings(settings, DbTarget.test(settings))
    yield router
    await router.dispose()


@pytest.fixture
def captured_connects(router: DbRouter) -> Captured:
    """Records the driver arguments of every connection attempt and stops it before any network I/O."""
    attempts: list[dict[str, Any]] = []

    def capture(_dialect: Dialect, _record: object, _cargs: list[Any], cparams: dict[str, Any]) -> None:
        attempts.append(dict(cparams))
        raise ConnectAttemptedError

    event.listen(router.engine_for(POOLED_ROUTE).sync_engine, "do_connect", capture)
    return attempts, router


# --- the context statement (P2-S02-AC2: the first statement sets the tenant for this transaction only) ---


def test_set_context_sets_three_transaction_local_settings_from_bound_parameters() -> None:
    sql = " ".join(str(SET_CONTEXT).split())
    calls = re.findall(r"set_config\('([a-z_.]+)',\s*:(\w+),\s*(\w+)\)", sql)
    assert calls == [
        ("app.tenant_id", "tenant_id", "true"),
        ("app.actor", "actor", "true"),
        ("app.request_id", "request_id", "true"),
    ]
    assert sql.startswith("select ")
    assert set(SET_CONTEXT.compile().params) == {"tenant_id", "actor", "request_id"}


def test_the_context_statement_also_limits_the_transaction_to_transaction_timeout() -> None:
    # The audit sealer's margin relies on it (compliance/app/audit_chain.py).
    sql = " ".join(str(SET_CONTEXT).split())
    assert f"set_config('transaction_timeout', '{TRANSACTION_TIMEOUT.seconds}s', true)" in sql


def test_context_parameters_come_from_the_tenant_context_only() -> None:
    assert context_parameters(context()) == {
        "tenant_id": str(TENANT_A),
        "actor": "staff:0193f6c2-7d1e-7000-8000-000000000001",
        "request_id": "req-12345678",
    }


# --- the database's missing-context error (data LLD 2.4) ---


def test_the_helpers_42501_is_recognised_as_a_missing_tenant_context() -> None:
    assert is_missing_tenant_context(db_error(MISSING_CONTEXT_MESSAGE, "42501"))


@pytest.mark.parametrize(
    ("message", "sqlstate"),
    [
        # Same SQLSTATE, different causes: a write into another tenant, a missing grant, the audit trigger.
        ('new row violates row-level security policy for table "appointments"', "42501"),
        ("permission denied for table appointments", "42501"),
        ("audit_log is append-only", "42501"),
        (MISSING_CONTEXT_MESSAGE, "P0001"),
        (MISSING_CONTEXT_MESSAGE, None),
    ],
)
def test_other_errors_are_not_a_missing_tenant_context(message: str, sqlstate: str | None) -> None:
    assert not is_missing_tenant_context(db_error(message, sqlstate))


def test_non_database_errors_are_not_a_missing_tenant_context() -> None:
    assert not is_missing_tenant_context(RuntimeError(MISSING_CONTEXT_MESSAGE))
    assert not is_missing_tenant_context(OperationalError("select 1", None, ConnectionError("down")))


# --- the router (data LLD 2.7: the catalog picks the cluster; unknown routes fail closed) ---


def test_router_serves_the_pooled_engine(router: DbRouter) -> None:
    engine = router.engine_for(POOLED_ROUTE)
    assert isinstance(engine, AsyncEngine)
    assert engine.url.username == f"clinic_test_app.{make_settings().supabase_project_ref}"
    assert engine.sync_engine.hide_parameters is True


def test_router_refuses_an_unknown_route_instead_of_using_the_pooled_database(router: DbRouter) -> None:
    with pytest.raises(UnknownDbRouteError):
        router.engine_for("dedicated:chain-0001")


# --- statement cache (P2-S02-T03; backend LLD 6.4, data LLD 2.6) ---


def test_statement_cache_is_off_by_default_and_bounded() -> None:
    assert make_settings().db_statement_cache_size == 0
    assert make_settings(db_statement_cache_size=100).db_statement_cache_size == 100
    with pytest.raises(ValidationError, match="db_statement_cache_size"):
        make_settings(db_statement_cache_size=-1)


async def test_router_connections_turn_off_both_prepared_statement_caches(
    captured_connects: Captured,
) -> None:
    attempts, router = captured_connects
    with pytest.raises(ConnectAttemptedError):
        async with router.engine_for(POOLED_ROUTE).connect():
            pass
    [params] = attempts
    # asyncpg's own cache and SQLAlchemy's asyncpg adapter cache are separate; both must be off behind a
    # transaction pooler, which also makes asyncpg use unnamed statements.
    assert params["statement_cache_size"] == 0
    assert params["prepared_statement_cache_size"] == 0
    # Phase 1 bounds are kept (db/session.py).
    assert (params["timeout"], params["command_timeout"]) == (10, 15)
    assert params["server_settings"] == {"application_name": "clinic-clinic_test_app"}


def test_phase1_connect_arguments_are_unchanged() -> None:
    settings = make_settings(db_ssl="disable")
    assert set(connect_args(DbTarget.test(settings), settings)) == {
        "ssl",
        "timeout",
        "command_timeout",
        "server_settings",
    }


# --- the unit of work ---


async def test_unit_of_work_for_an_unknown_route_fails_before_opening_a_connection(
    captured_connects: Captured,
) -> None:
    attempts, router = captured_connects
    with pytest.raises(UnknownDbRouteError):
        async with UnitOfWork(router, context(db_route="dedicated:chain-0001")):
            pytest.fail("the block must not run")
    assert attempts == []


def test_unit_of_work_session_is_unavailable_outside_the_block(router: DbRouter) -> None:
    with pytest.raises(RuntimeError, match="not open"):
        _ = UnitOfWork(router, context()).session


def test_unit_of_work_carries_the_context_its_repositories_filter_by(router: DbRouter) -> None:
    ctx = context()
    assert UnitOfWork(router, ctx).context is ctx
