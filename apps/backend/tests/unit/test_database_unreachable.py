"""Which database errors mean "unreachable" (P2-S07-AC5) and which are bugs that must surface.

The server errors are built by asyncpg and wrapped by SQLAlchemy's adapter classes, as at run time.
"""

import importlib
import socket
import ssl
from typing import Any

import pytest
from sqlalchemy import text
from sqlalchemy.exc import DBAPIError, InvalidRequestError
from sqlalchemy.exc import TimeoutError as PoolTimeoutError

from clinic.config import DbTarget
from clinic.db.session import make_engine
from clinic.shared.db.unreachable import database_sqlstate, is_database_unreachable

from .test_config import make_settings

asyncpg: Any = importlib.import_module("asyncpg")
adapter: Any = importlib.import_module("sqlalchemy.dialects.postgresql.asyncpg").AsyncAdapt_asyncpg_dbapi


def server_error(sqlstate: str, *, severity: str = "ERROR") -> DBAPIError:
    fields = {"S": severity, "V": severity, "C": sqlstate, "M": "as the server words it"}
    driver_error = asyncpg.PostgresError.new(fields)
    adapted = adapter.Error("as the server words it", driver_error)
    return DBAPIError("select 1", None, adapted)


@pytest.mark.parametrize(
    "error",
    [
        ConnectionRefusedError("refused"),
        ConnectionResetError("reset"),
        OSError("Multiple exceptions: [Errno 111] refused, [Errno 101] unreachable"),
        socket.gaierror(11001, "getaddrinfo failed"),
        ssl.SSLError("handshake failure"),
        TimeoutError(),
        PoolTimeoutError("QueuePool limit of size 5 overflow 5 reached"),
        DBAPIError("select 1", None, Exception("connection is closed"), connection_invalidated=True),
        server_error("08006"),
        server_error("53300", severity="FATAL"),
        server_error("57014"),
        server_error("57P01", severity="FATAL"),
        server_error("57P03", severity="FATAL"),
        server_error("XX000", severity="FATAL"),
    ],
    ids=lambda error: f"{type(error).__name__}-{database_sqlstate(error)}",
)
def test_connection_and_timeout_errors_mean_the_database_is_unreachable(error: Exception) -> None:
    assert is_database_unreachable(error)


@pytest.mark.parametrize(
    "error",
    [
        server_error("42703"),  # undefined column
        server_error("42501"),  # missing grant or missing tenant context
        server_error("22P02"),
        server_error("55P03"),
        server_error("28P01", severity="FATAL"),  # wrong password
        server_error("3D000", severity="FATAL"),  # no such database
        server_error("XX000"),  # PostgreSQL's own internal error
        DBAPIError("select 1", None, Exception("another operation is in progress")),
        InvalidRequestError("misused session"),
        RuntimeError("connection is closed"),
        KeyError("F11"),
    ],
    ids=lambda error: f"{type(error).__name__}-{database_sqlstate(error)}",
)
def test_bugs_and_misconfiguration_are_not_an_outage(error: Exception) -> None:
    assert not is_database_unreachable(error)


async def test_a_refused_connection_through_the_real_driver_is_unreachable() -> None:
    with socket.socket() as probe:
        probe.bind(("127.0.0.1", 0))
        closed_port = probe.getsockname()[1]
    settings = make_settings(db_host="127.0.0.1", db_port=closed_port, db_ssl="disable")
    engine = make_engine(DbTarget.test(settings), settings)
    try:
        with pytest.raises(OSError, match=r".") as caught:
            async with engine.connect() as conn:
                await conn.execute(text("select 1"))
    finally:
        await engine.dispose()
    assert is_database_unreachable(caught.value)
