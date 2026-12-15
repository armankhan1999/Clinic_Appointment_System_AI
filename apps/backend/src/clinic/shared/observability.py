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
import traceback
import uuid
from collections.abc import Iterator, MutableMapping
from contextlib import contextmanager
from contextvars import ContextVar
from dataclasses import dataclass
from pathlib import Path
from typing import Any, TextIO
from uuid import UUID

import structlog
from opentelemetry import trace

request_id_var: ContextVar[str | None] = ContextVar("request_id", default=None)
# The route template, bot handler, job or script being run; `tenant_context_missing` lines name it (gate G2).
entry_point_var: ContextVar[str | None] = ContextVar("entry_point", default=None)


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
        "db_app_password",
        "db_gateway_password",
        "db_migrator_password",
        "db_test_app_password",
        "gemini_api_key",
        "meta_app_secrets",
        "razorpay_webhook_secrets",
        "telegram_bot_token",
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
    _tag_current_span(request_id=request_id)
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
    _tag_current_span(tenant_id=tenant, request_id=request_id)
    try:
        yield
    finally:
        structlog.contextvars.reset_contextvars(**tokens)


def _tag_current_span(**attributes: str) -> None:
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
    handler.setFormatter(logging.Formatter("%(message)s"))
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
            structlog.processors.format_exc_info,
            structlog.processors.JSONRenderer(),
        ],
        wrapper_class=structlog.make_filtering_bound_logger(numeric_level),
        logger_factory=structlog.PrintLoggerFactory(),  # resolves sys.stdout per logger
        cache_logger_on_first_use=False,
    )
