"""Compatibility import: logging moved to `clinic.shared.observability` (backend LLD 6.10).

Phase 1 modules import from here until they move into their bounded contexts. New code imports
`clinic.shared.observability`. The names below are the same objects, so the request id ContextVar is shared.
"""

from clinic.shared.observability import (
    QUIET_LOGGERS,
    SENSITIVE_KEYS,
    bind_request_id,
    configure_logging,
    new_request_id,
    request_id_var,
    safe_exception_fields,
    tag_current_span,
)

__all__ = [
    "QUIET_LOGGERS",
    "SENSITIVE_KEYS",
    "bind_request_id",
    "configure_logging",
    "new_request_id",
    "request_id_var",
    "safe_exception_fields",
    "tag_current_span",
]
