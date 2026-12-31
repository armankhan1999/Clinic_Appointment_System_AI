"""The operations API, mounted at /api/ops/v1 (backend LLD 7.1, 7.5; P3-S08-T03).

An app of its own inside the api process, as the patient API: its own OpenAPI description, and every error,
its own 404 and 405 included, answered as problem details. Request ids, security headers and the access log
come from the outer app. It reaches the database only through the operator roles of D-71, never the app role,
so nothing here can read tenant data.
"""

from collections.abc import Awaitable, Callable
from typing import Final

import structlog
from fastapi import FastAPI, Request, Response
from fastapi.exceptions import RequestValidationError
from starlette.exceptions import HTTPException
from starlette.requests import ClientDisconnect

from clinic.agent.rate_limit import RateLimiter
from clinic.identity.api import operator
from clinic.identity.api.operator import (
    OPS_SESSION_COOKIE,
    SESSION_ENDED,
    SIGN_IN_ATTEMPTS_PER_MINUTE,
    OpsApiServices,
    clear_session_cookie,
)
from clinic.identity.app.operator_access import OperatorAccess
from clinic.shared.api.validation import rejected_fields
from clinic.shared.db import is_database_unreachable
from clinic.shared.errors import (
    InternalServerError,
    MethodNotAllowedError,
    NotFound,
    ProblemError,
    ServiceUnavailableError,
    ValidationProblem,
)
from clinic.shared.observability import safe_exception_fields
from clinic.shared.problems import answer_problem, problem_response, shown_path

log = structlog.get_logger(__name__)

OPS_API_PATH: Final = "/api/ops/v1"
_TRY_AGAIN: Final = "Something went wrong. Please try again."


async def _problem(request: Request, exc: Exception) -> Response:
    if not isinstance(exc, ProblemError):
        raise exc
    response = answer_problem(request, exc)
    # A dead session's cookie goes, so the browser stops sending it and the console shows the sign-in page.
    if exc.extensions.get("reason") == SESSION_ENDED and OPS_SESSION_COOKIE in request.cookies:
        clear_session_cookie(response)
    return response


async def _not_routed(request: Request, exc: Exception) -> Response:
    if not isinstance(exc, HTTPException) or exc.status_code not in (404, 405):
        raise exc
    response = problem_response(request, NotFound() if exc.status_code == 404 else MethodNotAllowedError())
    response.headers.update(exc.headers or {})  # Allow
    return response


async def _invalid(request: Request, exc: Exception) -> Response:
    if not isinstance(exc, RequestValidationError):
        raise exc
    errors = [field.problem for field in rejected_fields(exc.errors())]
    return problem_response(request, ValidationProblem("Please check the highlighted fields.", errors))


async def _client_left(_: Request, __: Exception) -> Response:
    return Response(status_code=400)


async def _unexpected(request: Request, call_next: Callable[[Request], Awaitable[Response]]) -> Response:
    try:
        return await call_next(request)
    except Exception as exc:
        fields = safe_exception_fields(exc)
        log.error("http_unhandled_error", method=request.method, path=shown_path(request), **fields)
        unavailable = is_database_unreachable(exc)
        return problem_response(
            request, ServiceUnavailableError(_TRY_AGAIN) if unavailable else InternalServerError(_TRY_AGAIN)
        )


def create_ops_app(access: OperatorAccess | None, *, development: bool) -> FastAPI:
    app = FastAPI(
        title="Operations API",
        version="0.1.0",
        docs_url="/docs" if development else None,
        redoc_url=None,
        openapi_url="/openapi.json" if development else None,
        redirect_slashes=False,  # the redirect would be built from the caller's Host header
    )
    app.state.services = OpsApiServices(
        access=access, limiter=RateLimiter(max_messages=SIGN_IN_ATTEMPTS_PER_MINUTE)
    )
    app.add_exception_handler(HTTPException, _not_routed)
    app.add_exception_handler(RequestValidationError, _invalid)
    app.add_exception_handler(ProblemError, _problem)
    app.add_exception_handler(ClientDisconnect, _client_left)
    app.middleware("http")(_unexpected)
    app.include_router(operator.router)
    return app
