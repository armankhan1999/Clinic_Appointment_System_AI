"""Renders `ProblemError` as RFC 9457 `application/problem+json` (backend LLD 6.5, catalogue 11.1).

Every body has `type` (urn:slotsense:problem:<code in kebab case>), `title`, `status`, `detail`, `instance`
and the extensions `code`, `request_id` and `retryable`, plus the ones the error itself declares, such as
`feature` or a VALIDATION_ERROR's `errors`; nothing else, so no data, SQL or stack trace can reach a client.
Phase 1 endpoints (`Phase1Route`) keep their `{"error": ...}` envelope until they move (frontend 12.13): a
problem they answer, their 422 included, carries both shapes.
"""

from collections.abc import Collection
from typing import Any, Final

import structlog
from starlette.requests import Request
from starlette.responses import JSONResponse, Response

from clinic.shared.db.tenant_context import is_missing_tenant_context
from clinic.shared.errors import MissingContextSource, MissingTenantContext, ProblemError
from clinic.shared.observability import request_id_var, safe_exception_fields

log = structlog.get_logger(__name__)

PROBLEM_MEDIA_TYPE: Final = "application/problem+json"
PROBLEM_TYPE_PREFIX: Final = "urn:slotsense:problem:"
# An extension in whole seconds that is also sent as the Retry-After header (429 and 503 answers).
RETRY_AFTER_EXTENSION: Final = "retry_after_seconds"


def problem_response(request: Request, problem: ProblemError, **phase1: Any) -> JSONResponse:
    """`phase1` adds the members that clients of the Phase 1 envelope still read."""
    body: dict[str, Any] = {
        **problem.extensions,  # first, so no extension replaces a standard member
        "type": PROBLEM_TYPE_PREFIX + problem.code.lower().replace("_", "-"),
        "title": problem.title,
        "status": problem.status,
    }
    if problem.detail is not None:
        body["detail"] = problem.detail
    body.update(
        instance=shown_path(request),
        code=problem.code,
        request_id=request_id_var.get(),
        retryable=problem.retryable,
        **phase1,
    )
    headers = {}
    retry_after = problem.extensions.get(RETRY_AFTER_EXTENSION)
    if isinstance(retry_after, int) and retry_after >= 0:  # RFC 9110 10.2.3, in seconds
        headers["Retry-After"] = str(retry_after)
    return JSONResponse(body, status_code=problem.status, media_type=PROBLEM_MEDIA_TYPE, headers=headers)


async def problem_handler(request: Request, exc: Exception) -> Response:
    if not isinstance(exc, ProblemError):
        raise exc
    return answer_problem(request, exc)


def answer_problem(request: Request, problem: ProblemError, **phase1: Any) -> JSONResponse:
    """The answer to a raised problem; a missing tenant context is also logged, as the code bug it is."""
    if isinstance(problem, MissingTenantContext):
        _log_missing_context(request, problem.source, problem)
    return problem_response(request, problem, **phase1)


async def database_error_handler(request: Request, exc: Exception) -> Response:
    """Answers the tenant helper's error as TENANT_CONTEXT_MISSING (P2-S02-AC3).

    Any other database error is raised again unchanged, so the HTTP middleware still answers it with the
    generic 500 and logs it as before.
    """
    if not is_missing_tenant_context(exc):
        raise exc
    _log_missing_context(request, "database", exc)
    return problem_response(request, MissingTenantContext(source="database"))


def _log_missing_context(request: Request, source: MissingContextSource, cause: BaseException) -> None:
    # A code bug: operators alert on this event, and release gate G2 counts it (data LLD 4.2, 4.5). The code
    # locations of the cause show which path ran without a context; messages and SQL are never logged.
    log.error(
        "tenant_context_missing",
        method=request.method,
        route=route_label(request),
        source=source,
        **safe_exception_fields(cause),
    )


def route_label(request: Request) -> str:
    """The matched route's path template (ids stay out of the log line); the raw path before routing."""
    template = getattr(request.scope.get("route"), "path", None)
    return template if isinstance(template, str) else request.url.path


def shown_path(request: Request) -> str:
    """The request path as responses and logs show it: without the values `withhold_path_values` was given."""
    shown = getattr(request.state, "shown_path", None)
    return shown if isinstance(shown, str) else request.url.path


def withhold_path_values(request: Request, names: Collection[str]) -> None:
    """Show these path parameters as `{name}`: a rejected one can be anything, for example a phone number."""
    path = request.url.path.split("/")
    # From the right: the template has no /api/v1 prefix.
    for position, part in enumerate(reversed(route_label(request).split("/")), start=1):
        if part.startswith("{") and part[1:-1] in names:
            path[-position] = part
    request.state.shown_path = "/".join(path)
