"""LangGraph checkpoints in the agent_state schema, bound to the tenant (E10-S01-T02, E10-S08; ADR-214;
data LLD 2.5 template T4, revision 0028).

`TenantCheckpointer` is LangGraph's `AsyncPostgresSaver` with one change: every cursor it opens first sets
`app.tenant_id` from the tenant in context and the schema's search path, so the row-level policy of revision
0028 binds each thread to the tenant in its `<tenant_id>:<conversation_id>` prefix. No tenant in context
fails closed before any SQL runs. The tables come from revision 0028: `setup()` is never called.

The role is clinic_agent_state (its own password, DB_AGENT_STATE_PASSWORD). Without that password a
process outside production keeps checkpoints in memory, as Phase 1 kept its conversation memory; production
refuses to start without it.
"""

from __future__ import annotations

from collections.abc import AsyncIterator, Callable, Coroutine
from contextlib import asynccontextmanager
from dataclasses import dataclass
from typing import Any, Final

import structlog
from langgraph.checkpoint.base import BaseCheckpointSaver
from langgraph.checkpoint.memory import InMemorySaver
from langgraph.checkpoint.postgres.aio import AsyncPostgresSaver
from psycopg import AsyncCursor
from psycopg.conninfo import make_conninfo
from psycopg.rows import DictRow, dict_row
from psycopg_pool import AsyncConnectionPool
from pydantic import SecretStr

from clinic.config import DatabaseSettings
from clinic.db.session import CONNECT_TIMEOUT_S, database_ssl
from clinic.shared.tenancy import current_tenant

log = structlog.get_logger(__name__)

AGENT_STATE_ROLE: Final = "clinic_agent_state"
POOL_MAX: Final = 4
STATEMENT_TIMEOUT_MS: Final = 5_000


def thread_id(tenant_id: object, conversation_id: object) -> str:
    """The thread of one conversation: the tenant first, as the policy of revision 0028 reads it."""
    return f"{tenant_id}:{conversation_id}"


class TenantCheckpointer(AsyncPostgresSaver):
    def __init__(self, pool: AsyncConnectionPool[Any], schema: str) -> None:
        super().__init__(pool)
        self._pool = pool
        self._schema = schema

    @asynccontextmanager
    async def _cursor(self, *, pipeline: bool = False) -> AsyncIterator[AsyncCursor[DictRow]]:
        tenant = str(current_tenant().tenant_id)  # raises before any SQL when no tenant is in context
        await self._pool.open()  # a no-op once open; the pool opens on the first turn, inside the event loop
        async with super()._cursor(pipeline=pipeline) as cur:
            await cur.execute(
                "SELECT set_config('app.tenant_id', %s, false), set_config('search_path', %s, false)",
                (tenant, self._schema),
            )
            yield cur


async def _reset(conn: Any) -> None:
    """A pooled connection forgets the tenant before another call takes it."""
    await conn.execute("RESET app.tenant_id")


def agent_state_conninfo(settings: DatabaseSettings, role: str, password: SecretStr) -> str:
    ssl = database_ssl(settings)  # production refuses unverified TLS here, as for every other role
    options: dict[str, Any] = {
        "host": settings.db_host,
        "port": settings.db_port,
        "dbname": settings.db_name,
        "user": f"{role}.{settings.supabase_project_ref}" if settings.supabase_project_ref else role,
        "password": password.get_secret_value(),
        "sslmode": "disable" if ssl is False else ("verify-full" if settings.db_ssl_root_cert else "require"),
        "application_name": f"clinic-{role}",
        "connect_timeout": CONNECT_TIMEOUT_S,
        "options": f"-c statement_timeout={STATEMENT_TIMEOUT_MS}",
    }
    if settings.db_ssl_root_cert is not None:
        options["sslrootcert"] = str(settings.db_ssl_root_cert)
    return make_conninfo(**options)


@dataclass(frozen=True, slots=True)
class Checkpoints:
    saver: BaseCheckpointSaver[Any]
    closers: tuple[Callable[[], Coroutine[Any, Any, None]], ...]


def build_checkpointer(
    settings: DatabaseSettings,
    password: SecretStr | None,
    *,
    schema: str,
    role: str = AGENT_STATE_ROLE,
) -> Checkpoints:
    """The process's saver. Its pool connects on the first turn; close it with `closers` at shutdown."""
    if password is None or not password.get_secret_value():
        if settings.env == "production":
            raise RuntimeError("DB_AGENT_STATE_PASSWORD is not set: production keeps no chat in memory")
        log.warning("checkpoints_in_memory", reason="no_agent_state_password")
        return Checkpoints(InMemorySaver(), ())
    pool: AsyncConnectionPool[Any] = AsyncConnectionPool(
        agent_state_conninfo(settings, role, password),
        min_size=1,
        max_size=POOL_MAX,
        open=False,
        reset=_reset,
        kwargs={"autocommit": True, "prepare_threshold": 0, "row_factory": dict_row},
    )
    return Checkpoints(TenantCheckpointer(pool, schema), (pool.close,))
