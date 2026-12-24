"""The patient API, mounted at /api/patient/v1 (backend LLD 7.1, 7.4; P8-S01-T02).

An app of its own inside the api process: it has its own OpenAPI description and answers every error, its own
404 and 405 included, as problem details, while the Phase 1 endpoints keep their envelope. Request ids,
security headers (`Cache-Control: no-store` among them) and the access log come from the outer app.
"""

from collections.abc import AsyncIterator, Awaitable, Callable
from contextlib import asynccontextmanager
from typing import Final

import structlog
from fastapi import FastAPI, Request, Response
from fastapi.exceptions import RequestValidationError
from sqlalchemy.exc import DBAPIError
from starlette.exceptions import HTTPException
from starlette.requests import ClientDisconnect

from clinic.compliance.api import patient as patient_rights
from clinic.compliance.wiring import ComplianceServices
from clinic.identity.api import patient as patient_session
from clinic.identity.app.patient_sessions import PatientSessions
from clinic.org.api import patient_directory
from clinic.org.app.directory import Directory
from clinic.patients.api import patient as patient_family
from clinic.patients.api.deps import PatientsServices
from clinic.platform.api import csp_reports, patient
from clinic.platform.api.csp_reports import CspViolations
from clinic.platform.api.patient import PatientApiServices
from clinic.platform.app.patient_site import PatientSites
from clinic.scheduling.api import patient as patient_booking
from clinic.scheduling.app.patient_booking import PatientBooking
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
from clinic.shared.problems import database_error_handler, problem_handler, problem_response, shown_path

log = structlog.get_logger(__name__)

PATIENT_API_PATH: Final = "/api/patient/v1"
_TRY_AGAIN: Final = "Something went wrong. Please try again."


async def _not_routed(request: Request, exc: Exception) -> Response:
    """No route for the path, or not with this method."""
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
    """The browser closed the connection while sending: nobody reads the answer, and nothing is wrong here."""
    return Response(status_code=400)


async def _unexpected(request: Request, call_next: Callable[[Request], Awaitable[Response]]) -> Response:
    try:
        return await call_next(request)
    except Exception as exc:
        log.error(
            "http_unhandled_error",
            method=request.method,
            path=shown_path(request),
            **safe_exception_fields(exc),
        )
        unavailable = is_database_unreachable(exc)
        return problem_response(
            request, ServiceUnavailableError(_TRY_AGAIN) if unavailable else InternalServerError(_TRY_AGAIN)
        )


def create_patient_app(
    sites: PatientSites,
    *,
    patient_sessions: PatientSessions,
    patients: PatientsServices,
    directory: Directory,
    booking: PatientBooking,
    compliance: ComplianceServices,
    development: bool,
) -> FastAPI:
    violations = CspViolations()

    @asynccontextmanager
    async def lifespan(_: FastAPI) -> AsyncIterator[None]:
        yield
        violations.flush()

    app = FastAPI(
        title="Patient API",
        version="0.1.0",
        docs_url="/docs" if development else None,
        redoc_url=None,
        openapi_url="/openapi.json" if development else None,
        redirect_slashes=False,  # the redirect would be built from the caller's Host header
        lifespan=lifespan,
    )
    app.state.services = PatientApiServices(
        sites=sites, violations=violations, patient_sessions=patient_sessions
    )
    app.state.patients = patients
    app.state.directory = directory
    app.state.booking = booking
    app.state.compliance = compliance
    app.add_exception_handler(HTTPException, _not_routed)
    app.add_exception_handler(RequestValidationError, _invalid)
    app.add_exception_handler(ProblemError, problem_handler)
    app.add_exception_handler(DBAPIError, database_error_handler)
    app.add_exception_handler(ClientDisconnect, _client_left)
    app.middleware("http")(_unexpected)
    app.include_router(patient.router)
    app.include_router(patient_session.router)
    app.include_router(patient_family.router)
    app.include_router(patient_directory.router)
    app.include_router(patient_booking.router)
    app.include_router(patient_rights.router)
    app.include_router(csp_reports.router)
    return app
