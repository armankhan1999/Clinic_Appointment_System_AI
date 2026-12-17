"""Async engine and session factory for one DbTarget (role + schema)."""

import ssl
from typing import Any

import structlog
from sqlalchemy.ext.asyncio import AsyncEngine, AsyncSession, async_sessionmaker, create_async_engine
from sqlalchemy.pool import NullPool

from clinic.config import DatabaseSettings, DbTarget
from clinic.db.registry import load_models

log = structlog.get_logger(__name__)


class InsecureDatabaseTlsError(RuntimeError):
    """Production must verify the database certificate (CA and hostname)."""


def database_ssl(settings: DatabaseSettings) -> ssl.SSLContext | str | bool:
    """verify-full with the Supabase CA; unverified or disabled TLS is allowed only outside production."""
    if settings.db_ssl == "disable":
        if settings.env == "production":
            raise InsecureDatabaseTlsError("DB_SSL=disable is not allowed in production")
        return False
    if settings.db_ssl_root_cert is not None:
        context = ssl.create_default_context(cafile=str(settings.db_ssl_root_cert))
        context.minimum_version = ssl.TLSVersion.TLSv1_2
        return context
    if settings.env == "production":
        raise InsecureDatabaseTlsError(
            "DB_SSL_ROOT_CERT must point to the Supabase CA certificate in production"
        )
    log.warning("db_tls_unverified", hint="set DB_SSL_ROOT_CERT to enable certificate verification")
    return "require"


CONNECT_TIMEOUT_S = 10
# Longer than the app roles' statement_timeout (10 s, bootstrap.sql) so Postgres cancels first; this bound
# catches a half-open pooler connection that would otherwise hang a handler indefinitely.
COMMAND_TIMEOUT_S = 15
POOL_TIMEOUT_S = 10


def connect_args(
    target: DbTarget,
    settings: DatabaseSettings,
    *,
    statement_cache_size: int | None = None,
    command_timeout: float | None = COMMAND_TIMEOUT_S,
) -> dict[str, Any]:
    """`command_timeout` is asyncpg's client-side limit for every statement; None means no limit."""
    args: dict[str, Any] = {
        "ssl": database_ssl(settings),
        "timeout": CONNECT_TIMEOUT_S,
        "command_timeout": command_timeout,
        "server_settings": {"application_name": f"clinic-{target.role}"},
    }
    if statement_cache_size is not None:
        # asyncpg's cache and SQLAlchemy's asyncpg adapter cache are separate. With both at 0, asyncpg also
        # prepares unnamed statements, which a transaction-mode pooler can serve (backend LLD 6.4).
        args["statement_cache_size"] = statement_cache_size
        args["prepared_statement_cache_size"] = statement_cache_size
    return args


def make_engine(
    target: DbTarget,
    settings: DatabaseSettings,
    *,
    null_pool: bool = False,
    statement_cache_size: int | None = None,
    command_timeout: float | None = COMMAND_TIMEOUT_S,
) -> AsyncEngine:
    """`statement_cache_size=None` keeps the drivers' defaults, as every Phase 1 engine does."""
    load_models()
    options: dict[str, Any] = {
        "pool_pre_ping": True,
        # SQL errors must never carry bound values such as phone numbers into logs.
        "hide_parameters": True,
        "connect_args": connect_args(
            target, settings, statement_cache_size=statement_cache_size, command_timeout=command_timeout
        ),
        "execution_options": {"schema_translate_map": {None: target.schema}},
    }
    if null_pool:
        options["poolclass"] = NullPool
    else:
        options.update(pool_size=5, max_overflow=5, pool_recycle=1800, pool_timeout=POOL_TIMEOUT_S)
    return create_async_engine(target.url(settings), **options)


def make_session_factory(engine: AsyncEngine) -> async_sessionmaker[AsyncSession]:
    return async_sessionmaker(engine, expire_on_commit=False)
