"""Tells an unreachable database from a failed statement (P2-S07-AC5).

Only the first may be answered from a cache or with a fallback. A wrong statement, a missing grant, refused
credentials or a missing tenant context is a bug or a misconfiguration and must surface.
"""

from typing import Final

from sqlalchemy.exc import DBAPIError
from sqlalchemy.exc import TimeoutError as PoolTimeoutError

# PostgreSQL error classes and codes (PostgreSQL documentation, appendix A): connection exception;
# insufficient resources, such as too many connections; shutdown, crash and "cannot connect now"; and a
# statement cancelled by statement_timeout.
_UNREACHABLE_PREFIXES: Final = ("08", "53", "57P", "57014")
# Supavisor reports its own failures, such as "max clients reached" or a checkout timeout, as a FATAL
# internal_error (supabase/supavisor, lib/supavisor/error.ex). From PostgreSQL itself the code comes with
# ERROR and is a server bug to look at, not an outage.
_INTERNAL_ERROR: Final = "XX000"


def database_sqlstate(exc: BaseException) -> str | None:
    """The SQLSTATE behind a SQLAlchemy error; None when there is none."""
    sqlstate = getattr(exc.orig, "sqlstate", None) if isinstance(exc, DBAPIError) else None
    return sqlstate if isinstance(sqlstate, str) else None


def is_database_unreachable(exc: BaseException) -> bool:
    """True when no connection could be made or kept, or the server did not answer in time."""
    # OSError is every socket, DNS and TLS failure and, as TimeoutError, every asyncio and driver timeout.
    if isinstance(exc, (OSError, PoolTimeoutError)):
        return True
    if not isinstance(exc, DBAPIError):
        return False
    if exc.connection_invalidated:
        return True
    sqlstate = database_sqlstate(exc)
    if sqlstate is None:
        return False
    if sqlstate == _INTERNAL_ERROR:
        return getattr(exc.driver_exception, "severity_en", None) == "FATAL"
    return sqlstate.startswith(_UNREACHABLE_PREFIXES)
