"""Reports a connection used without a tenant context (release N0, data LLD 4.5; gate G2).

Before revision 0008 dropped the permissive policy, a statement without `app.tenant_id` still ran, so nothing
failed and nobody would notice; since then a tenant table refuses it (SQLSTATE 42501). The guard watches
every transaction on the engines of Phase 1 processes: the unit of work's first statement (`SET_CONTEXT`,
marked with `TENANT_CONTEXT_OPTION`) marks the transaction, and the first other statement of an unmarked
transaction logs `tenant_context_missing` with the entry point that ran it. Gate G2 needs seven days without
one before R0.2. The lookup that finds a
request's tenant (lookup.py) runs before there is one and is the only other statement the guard lets pass.

The mark lives in the connection's `info`, which a pooled connection keeps between borrowers, so every
BEGIN, COMMIT and ROLLBACK clears it. The line names the route only: the async caller's frames are not on the
stack of the greenlet that runs the statement, and SQL text and parameters are never logged.
"""

from collections.abc import Callable
from typing import Any, Final
from weakref import WeakSet

import structlog
from sqlalchemy import event
from sqlalchemy.engine import Connection, Engine, ExecutionContext
from sqlalchemy.ext.asyncio import AsyncEngine

from clinic.shared.db.tenant_context import TENANT_CONTEXT_OPTION, TENANT_LOOKUP_OPTION
from clinic.shared.observability import entry_point_var

log = structlog.get_logger(__name__)

type MissHandler = Callable[[str], None]

UNKNOWN_ENTRY_POINT: Final = "unknown"
_CONTEXT_SET: Final = "clinic.tenant_context_set"
_REPORTED: Final = "clinic.tenant_context_reported"

_guarded: WeakSet[Engine] = WeakSet()


def _sync(engine: Engine | AsyncEngine) -> Engine:
    return engine.sync_engine if isinstance(engine, AsyncEngine) else engine


def is_guarded(engine: Engine | AsyncEngine) -> bool:
    return _sync(engine) in _guarded


def install_context_guard(engine: Engine | AsyncEngine, *, on_miss: MissHandler | None = None) -> None:
    """Watch `engine`. `on_miss` also gets the route of each report; the integration suite fails on one."""
    sync_engine = _sync(engine)
    if sync_engine in _guarded:
        raise RuntimeError("this engine already has a tenant context guard")
    _guarded.add(sync_engine)

    def forget(conn: Connection) -> None:
        # A lost connection took its `info` along. Asking for it would raise PendingRollbackError, and the
        # caller would see that instead of the outage.
        if conn.invalidated:
            return
        conn.info.pop(_CONTEXT_SET, None)
        conn.info.pop(_REPORTED, None)

    def check(
        conn: Connection,
        _cursor: Any,
        _statement: str,
        _parameters: Any,
        context: ExecutionContext | None,
        _many: bool,
    ) -> None:
        if context is not None and context.execution_options.get(TENANT_CONTEXT_OPTION):
            conn.info[_CONTEXT_SET] = True
            return
        if context is not None and context.execution_options.get(TENANT_LOOKUP_OPTION):
            return
        if conn.info.get(_CONTEXT_SET) or conn.info.get(_REPORTED):
            return
        conn.info[_REPORTED] = True  # one line per transaction, however many statements it runs
        route = entry_point_var.get() or UNKNOWN_ENTRY_POINT
        log.error("tenant_context_missing", route=route, source="connection")
        if on_miss is not None:
            on_miss(route)

    for name in ("begin", "commit", "rollback"):
        event.listen(sync_engine, name, forget)
    event.listen(sync_engine, "before_cursor_execute", check)
