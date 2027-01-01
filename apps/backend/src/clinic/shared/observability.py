"""Structured JSON logging with a per-request correlation id and tenant (NFR-11, IMP-11; NFR-OBS-1).

Moved from clinic/observability.py, which re-exports it for Phase 1 callers (backend LLD 6.10).

Every line logged for a request carries `request_id`, and `tenant_id` once a tenant context is bound with
`clinic.shared.tenancy.tenant_scope` (P2-S02-AC5). The same attributes go on the current OpenTelemetry span;
spans are recorded only once an OpenTelemetry SDK is configured (P5-S01-T02), and until then the current
span is a non-recording one on which setting attributes does nothing.

Log events must never carry chat text, names, phone numbers or secrets (NFR-06). The redaction
processor is a safety net for mistakes, not a licence to pass such values.
"""

from __future__ import annotations

import logging
import sys
import textwrap
import traceback
import uuid
from collections.abc import Iterator, MutableMapping
from contextlib import contextmanager
from contextvars import ContextVar
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Protocol, TextIO
from uuid import UUID

import structlog
from opentelemetry import trace
from sqlalchemy.exc import DBAPIError

request_id_var: ContextVar[str | None] = ContextVar("request_id", default=None)
# The route template, bot handler, job or script being run; `tenant_context_missing` lines name it (gate G2).
entry_point_var: ContextVar[str | None] = ContextVar("entry_point", default=None)


class Counter(Protocol):
    """The part of an OpenTelemetry counter that our code uses; tests count with their own."""

    def add(self, amount: int, attributes: dict[str, str]) -> None: ...


@dataclass(slots=True)
class _RequestScope:
    """What the lines of one request learn while it runs; one object per `bind_request_id` block.

    Mutable on purpose: Starlette runs the route in a child task, so a tenant bound there never reaches the
    HTTP middleware's own lines (the access log) through a ContextVar. The child task shares this object.
    """

    tenant_id: str | None = None


_request_scope: ContextVar[_RequestScope | None] = ContextVar("request_scope", default=None)

SENSITIVE_KEYS = frozenset(
    {
        "phone",
        "full_name",
        "name",
        "text",
        "message",
        "token",
        "password",
        "api_key",
        "authorization",
        "cookie",
        # The secret settings by field name (backend LLD 6.11, 11.2); a unit test keeps this in step with
        # every SecretStr field in clinic.config.
        "auth_secret",
        "db_agent_state_password",
        "db_app_password",
        "db_gateway_password",
        "db_maintenance_password",
        "db_migrator_password",
        "db_ops_signin_password",
        "db_platform_ops_password",
        "db_test_app_password",
        "db_test_maintenance_password",
        "db_test_ops_signin_password",
        "db_test_platform_ops_password",
        "gemini_api_key",
        "local_kms_key",
        "meta_app_secrets",
        "meta_webhook_verify_token",
        "razorpay_webhook_secrets",
        "smtp_password",
        "telegram_bot_token",
        "telegram_webhook_keys",
    }
)
# httpx logs full request URLs at INFO; Telegram URLs embed the bot token.
QUIET_LOGGERS = ("httpx", "httpcore")


def safe_exception_fields(exc: BaseException) -> dict[str, Any]:
    """Exception type and code locations only. Messages and SQL parameters can carry personal data."""
    frames = traceback.extract_tb(exc.__traceback__)
    return {
        "error": type(exc).__name__,
        "where": [f"{Path(f.filename).name}:{f.lineno} in {f.name}" for f in frames][-10:],
    }


# asyncpg's own errors and SQLAlchemy's asyncpg adapter; DBAPIError covers what SQLAlchemy raises.
_DATABASE_ERROR_MODULES = ("asyncpg", "sqlalchemy.dialects", "sqlalchemy.connectors")


def _is_database_error(exc: BaseException) -> bool:
    return isinstance(exc, DBAPIError) or type(exc).__module__.startswith(_DATABASE_ERROR_MODULES)


# traceback.TracebackException's own limits for exception groups.
_MAX_GROUP_DEPTH = 10
_MAX_GROUP_WIDTH = 15


def _contains_database_error(exc: BaseException) -> bool:
    """Searches every cause, context and exception-group member; an exception seen before ends that path.

    asyncio.TaskGroup and anyio raise exception groups, and Python prints each member's text.
    """
    seen: set[int] = set()
    pending = [exc]
    while pending:
        current = pending.pop()
        if id(current) in seen:
            continue
        seen.add(id(current))
        if _is_database_error(current):
            return True
        pending.extend(linked for linked in (current.__cause__, current.__context__) if linked is not None)
        if isinstance(current, BaseExceptionGroup):
            pending.extend(current.exceptions)
    return False


def _chain(exc: BaseException, seen: set[int]) -> list[BaseException]:
    """`exc` and the causes Python prints before it, root cause first, skipping exceptions already shown."""
    chain: list[BaseException] = []
    current: BaseException | None = exc
    while current is not None and id(current) not in seen:
        seen.add(id(current))
        chain.append(current)
        current = current.__cause__ or (None if current.__suppress_context__ else current.__context__)
    return chain[::-1]


def _safe_description(exc: BaseException) -> str:
    """A database error without its message, DETAIL or SQL: those can quote a stored row (review M3)."""
    if not _is_database_error(exc):
        return "".join(traceback.format_exception_only(exc)).rstrip()
    orig = getattr(exc, "orig", None)
    found = {
        "sqlstate": getattr(exc, "sqlstate", None) or getattr(orig, "sqlstate", None),
        "constraint": getattr(exc, "constraint_name", None) or getattr(orig, "constraint_name", None),
    }
    known = " ".join(f"{name}={value}" for name, value in found.items() if value)
    return f"{type(exc).__module__}.{type(exc).__qualname__}: database error text removed {known}".rstrip()


def _safe_blocks(exc: BaseException, seen: set[int], depth: int) -> list[str]:
    blocks = []
    for each in _chain(exc, seen):
        block = (
            "Traceback (most recent call last):\n"
            + "".join(traceback.format_tb(each.__traceback__))
            + _safe_description(each)
        )
        if isinstance(each, BaseExceptionGroup):
            block += _safe_members(each, seen, depth + 1)
        blocks.append(block)
    return blocks


def _safe_members(group: BaseExceptionGroup[BaseException], seen: set[int], depth: int) -> str:
    """A group's members, numbered and indented as Python prints them, each rendered by the same rule."""
    if depth > _MAX_GROUP_DEPTH:
        return "\n| ... (max_group_depth is 10)"
    parts = [
        f"+---------------- {number} ----------------\n"
        + textwrap.indent("\n\n".join(_safe_blocks(member, seen, depth)), "| ", lambda _: True)
        for number, member in enumerate(group.exceptions[:_MAX_GROUP_WIDTH], start=1)
    ]
    if len(group.exceptions) > _MAX_GROUP_WIDTH:
        parts.append(
            f"+---------------- ... ----------------\nand {len(group.exceptions) - _MAX_GROUP_WIDTH} more"
        )
    return "\n" + "\n".join(parts)


def safe_format_exception(exc: BaseException) -> str:
    """A traceback in which database errors keep only their SQLSTATE and constraint name, groups included."""
    return "\n\n".join(_safe_blocks(exc, set(), 0))


def _logged_exception(exc_info: object) -> BaseException | None:
    if exc_info is True:
        return sys.exc_info()[1]
    if isinstance(exc_info, BaseException):
        return exc_info
    if isinstance(exc_info, tuple) and len(exc_info) == 3 and isinstance(exc_info[1], BaseException):
        return exc_info[1]
    return None


def _drop_database_error_detail(_: Any, __: str, event: MutableMapping[str, Any]) -> MutableMapping[str, Any]:
    """Runs before format_exc_info, which would print each error's text, DETAIL included."""
    exc = _logged_exception(event.get("exc_info"))
    if exc is not None and _contains_database_error(exc):
        del event["exc_info"]
        event["exception"] = safe_format_exception(exc)
    return event


class _SafeFormatter(logging.Formatter):
    """The same rule for standard-library loggers, such as uvicorn's unhandled-error log."""

    def formatException(self, ei: Any) -> str:  # noqa: N802  # logging.Formatter's method name
        exc = ei[1]
        if isinstance(exc, BaseException) and _contains_database_error(exc):
            return safe_format_exception(exc)
        return super().formatException(ei)


class _CurrentStdoutHandler(logging.StreamHandler[TextIO]):
    """Writes to whatever sys.stdout is at emit time, so a replaced stream never goes stale."""

    def emit(self, record: logging.LogRecord) -> None:
        self.stream = sys.stdout
        super().emit(record)


def new_request_id() -> str:
    return uuid.uuid4().hex


@contextmanager
def bind_request_id(request_id: str) -> Iterator[str]:
    token = request_id_var.set(request_id)
    scope_token = _request_scope.set(_RequestScope())
    tag_current_span(request_id=request_id)
    try:
        yield request_id
    finally:
        _request_scope.reset(scope_token)
        request_id_var.reset(token)


@contextmanager
def bind_entry_point(name: str) -> Iterator[str]:
    token = entry_point_var.set(name)
    try:
        yield name
    finally:
        entry_point_var.reset(token)


@contextmanager
def bind_tenant(tenant_id: UUID, request_id: str) -> Iterator[None]:
    """Put `tenant_id` and `request_id` on every log line inside the block and on the current span.

    Called by `clinic.shared.tenancy.tenant_scope`; the tenant comes from a TenantContext, never from input.
    The request being handled also keeps the first tenant it ran as, for the lines it logs after the block.
    """
    tenant = str(tenant_id)
    tokens = structlog.contextvars.bind_contextvars(tenant_id=tenant, request_id=request_id)
    request_scope = _request_scope.get()
    if request_scope is not None and request_scope.tenant_id is None:
        request_scope.tenant_id = tenant
    tag_current_span(tenant_id=tenant, request_id=request_id)
    try:
        yield
    finally:
        structlog.contextvars.reset_contextvars(**tokens)


def tag_current_span(**attributes: str) -> None:
    """Identifiers and codes only: a span leaves the process once an exporter is configured (P5-S01-T02)."""
    trace.get_current_span().set_attributes(attributes)


def _add_request_context(_: Any, __: str, event: MutableMapping[str, Any]) -> MutableMapping[str, Any]:
    request_id = request_id_var.get()
    if request_id is not None:
        event.setdefault("request_id", request_id)
    request_scope = _request_scope.get()
    if request_scope is not None and request_scope.tenant_id is not None:
        event.setdefault("tenant_id", request_scope.tenant_id)
    return event


def _redact(_: Any, __: str, event: MutableMapping[str, Any]) -> MutableMapping[str, Any]:
    for key in SENSITIVE_KEYS.intersection(event):
        event[key] = "[redacted]"
    return event


def configure_logging(level: str) -> None:
    numeric_level = logging.getLevelNamesMapping()[level.upper()]
    handler = _CurrentStdoutHandler()
    handler.setFormatter(_SafeFormatter("%(message)s"))
    logging.basicConfig(level=numeric_level, handlers=[handler], force=True)
    for name in QUIET_LOGGERS:
        logging.getLogger(name).setLevel(max(numeric_level, logging.WARNING))
    structlog.configure(
        processors=[
            structlog.contextvars.merge_contextvars,
            _add_request_context,
            structlog.processors.add_log_level,
            structlog.processors.TimeStamper(fmt="iso", utc=True),
            _redact,
            _drop_database_error_detail,
            structlog.processors.format_exc_info,
            structlog.processors.JSONRenderer(),
        ],
        wrapper_class=structlog.make_filtering_bound_logger(numeric_level),
        logger_factory=structlog.PrintLoggerFactory(),  # resolves sys.stdout per logger
        cache_logger_on_first_use=False,
    )
