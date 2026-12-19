"""The error envelope (docs/api/staff-api.md): `{"error": {code, message, request_id, details?}}`.

A 422 VALIDATION_ERROR is also RFC 9457 problem details with `errors[]` (P7-S10-AC1). It keeps `error` in the
same body because the dashboard reads only that until it moves (frontend LLD 12.13).
"""

from collections.abc import Mapping, Sequence
from typing import Any

import structlog
from fastapi import Request, Response
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse

from clinic.domain.results import ResultCode
from clinic.observability import request_id_var
from clinic.services.staff_ops import OperationRefusedError
from clinic.shared.api.client import client_key
from clinic.shared.api.routing import Phase1Route
from clinic.shared.api.validation import rejected_fields
from clinic.shared.errors import FieldProblem, ProblemError, ValidationProblem
from clinic.shared.problems import answer_problem, problem_response, route_label, withhold_path_values

log = structlog.get_logger(__name__)

STATUS_FOR_CODE = {
    ResultCode.VALIDATION_ERROR: 422,
    ResultCode.UNAUTHENTICATED: 401,
    ResultCode.FORBIDDEN: 403,
    ResultCode.NOT_FOUND: 404,
    ResultCode.SLOT_TAKEN: 409,
    ResultCode.SLOT_UNAVAILABLE: 409,
    ResultCode.LIMIT_REACHED: 409,
    ResultCode.ALREADY_CANCELLED: 409,
    "CONFLICT": 409,
    ResultCode.ACCOUNT_LOCKED: 423,
    ResultCode.RATE_LIMITED: 429,
}


class ApiError(Exception):
    def __init__(
        self,
        status: int,
        code: str,
        message: str,
        details: dict[str, Any] | None = None,
        *,
        headers: Mapping[str, str] | None = None,
    ) -> None:
        super().__init__(message)
        self.status, self.code, self.message, self.details = status, str(code), message, details or {}
        self.headers = headers


def _envelope(code: str, message: str, details: dict[str, Any] | None) -> dict[str, Any]:
    body: dict[str, Any] = {"code": code, "message": message, "request_id": request_id_var.get()}
    if details:
        body["details"] = details
    return body


def error_response(
    status: int,
    code: str,
    message: str,
    details: dict[str, Any] | None = None,
    headers: Mapping[str, str] | None = None,
) -> JSONResponse:
    return JSONResponse({"error": _envelope(code, message, details)}, status_code=status, headers=headers)


def _validation_response(
    request: Request, message: str, errors: Sequence[FieldProblem], details: dict[str, Any]
) -> JSONResponse:
    problem = ValidationProblem(message, errors)
    return problem_response(request, problem, error=_envelope(problem.code, message, details))


async def validation_error_handler(request: Request, exc: Exception) -> Response:
    """A request that breaks its model: the answer and the access log name the fields, never their values."""
    if not isinstance(exc, RequestValidationError):
        raise exc
    rejected = rejected_fields(exc.errors())
    withhold_path_values(request, {str(field.path[0]) for field in rejected if field.source == "path"})
    names = sorted({field.name for field in rejected})
    if any(field.path[-1:] == ("tenant_id",) and field.code == "unknown_field" for field in rejected):
        # A body never names the tenant: the session does (P2-S02-AC1).
        log.warning("tenant_override_attempt", route=route_label(request), client_ip=client_key(request))
    message = f"Please check these fields: {', '.join(names)}"
    return _validation_response(request, message, [field.problem for field in rejected], {"fields": names})


async def staff_problem_handler(request: Request, exc: Exception) -> Response:
    """Problem details; on a Phase 1 endpoint with the envelope beside them, as its 422 has."""
    if not isinstance(exc, ProblemError):
        raise exc
    if isinstance(request.scope.get("route"), Phase1Route):
        return answer_problem(request, exc, error=_envelope(exc.code, exc.detail or exc.title, None))
    return answer_problem(request, exc)


async def api_error_handler(_: Request, exc: Exception) -> Response:
    if not isinstance(exc, ApiError):
        raise exc
    return error_response(exc.status, exc.code, exc.message, exc.details, exc.headers)


async def refused_handler(request: Request, exc: Exception) -> Response:
    if not isinstance(exc, OperationRefusedError):
        raise exc
    if exc.code == ResultCode.VALIDATION_ERROR:
        errors = [FieldProblem(pointer, "invalid_value", exc.message) for pointer in exc.pointers]
        return _validation_response(request, exc.message, errors, exc.details)
    return error_response(STATUS_FOR_CODE.get(exc.code, 409), exc.code, exc.message, exc.details)
