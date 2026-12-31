"""Staff API (FastAPI). M1 provides health, readiness and the shared request conventions."""

import re
import time
from collections.abc import AsyncIterator, Awaitable, Callable
from contextlib import asynccontextmanager
from datetime import datetime, timedelta
from http import HTTPStatus

import structlog
from fastapi import Depends, FastAPI, Request, Response
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse
from sqlalchemy import text
from sqlalchemy.exc import DBAPIError
from sqlalchemy.ext.asyncio import AsyncEngine, AsyncSession, async_sessionmaker
from starlette.exceptions import HTTPException as StarletteHTTPException

from clinic.agent.rate_limit import RateLimiter
from clinic.api import routes_admin, routes_staff
from clinic.api.deps import ApiServices, tenant_one_request
from clinic.api.errors import (
    ApiError,
    api_error_handler,
    error_response,
    refused_handler,
    staff_problem_handler,
    validation_error_handler,
)
from clinic.api.ops_app import OPS_API_PATH, create_ops_app
from clinic.api.patient_app import PATIENT_API_PATH, create_patient_app
from clinic.assistant.api import staff as assistant_staff
from clinic.assistant.contracts import AiTasks
from clinic.assistant.wiring import staff_assistant
from clinic.care.api import document_settings as care_document_settings
from clinic.care.wiring import document_settings
from clinic.channels.api import staff as channels_staff
from clinic.channels.app.outbound import Outbound
from clinic.channels.wiring import staff_channels
from clinic.compliance.api import staff as compliance_staff
from clinic.compliance.infra.audit_log import SqlAuditWriter
from clinic.compliance.infra.consents import SqlConsents
from clinic.compliance.wiring import staff_compliance
from clinic.config import DbTarget, Settings, get_settings
from clinic.db.session import make_engine, make_session_factory
from clinic.estimates.api import staff as estimates_staff
from clinic.estimates.wiring import estimate_services
from clinic.identity.api import staff as routes_auth
from clinic.identity.api import staff_accounts, staff_members
from clinic.identity.app.operator_access import OperatorAccess
from clinic.identity.app.patient_ports import NotConnectedOtpSender, OtpSender
from clinic.identity.app.patient_sessions import PatientSessions
from clinic.identity.app.staff_auth import StaffAuth
from clinic.identity.infra.local_identity import LocalIdentityProvider
from clinic.identity.infra.operator_sign_in import SqlOperatorSignIn
from clinic.identity.wiring import account_services
from clinic.observability import bind_request_id, new_request_id, safe_exception_fields
from clinic.org.api import fees as routes_fees
from clinic.org.api import holidays as routes_holidays
from clinic.org.api import profiles as routes_profiles
from clinic.org.api import rosters as routes_rosters
from clinic.org.api import staff as org_staff
from clinic.org.api.deps import DoctorServices, build_doctor_services
from clinic.org.app.branches import Branches
from clinic.org.app.departments import Departments
from clinic.org.app.directory import Directory
from clinic.org.app.fee_master import FeeMaster
from clinic.patients.api import staff as patients_staff
from clinic.patients.api.deps import PatientsServices
from clinic.patients.app.chain_record import PersonRecord
from clinic.patients.app.change_requests import ChangeRequests
from clinic.patients.app.children_report import ChildrenConsents
from clinic.patients.app.claim_review import ClaimReview
from clinic.patients.app.claim_window import ClaimCompletion, ClaimNotices
from clinic.patients.app.claims import ProfileClaims
from clinic.patients.app.family import FamilyLinks
from clinic.patients.app.family_edits import FamilyEdits
from clinic.patients.app.family_settings import FamilySettings
from clinic.patients.app.phone_index import PhoneIndex
from clinic.patients.app.registry import PersonDirectory, Registry
from clinic.payments.api import staff as payments_staff
from clinic.payments.contracts import PaymentHolds
from clinic.payments.wiring import payment_services
from clinic.platform.api import settings as settings_api
from clinic.platform.app.entitlements import Entitlements
from clinic.platform.app.patient_site import PatientSites
from clinic.platform.app.tenant_settings import TenantSettings
from clinic.platform.infra.entitlements import SqlEntitlementStore
from clinic.platform.infra.patient_site import SqlHostedTenants, SqlPublicProfiles
from clinic.platform.infra.queued_messages import SqlQueuedMessages
from clinic.scheduling.api import displays as routes_displays
from clinic.scheduling.api import queue as routes_queue
from clinic.scheduling.api import staff as routes_scheduling
from clinic.scheduling.api.deps import SchedulingServices, build_scheduling
from clinic.scheduling.app.patient_booking import PatientBooking
from clinic.scheduling.contracts import last_completed_visit
from clinic.scheduling.infra.display_lookup import SqlDisplayLookup
from clinic.services.admin import AdminService
from clinic.services.availability import AvailabilityService, utc_now
from clinic.services.booking import BookingService
from clinic.services.clinic_settings import ClinicSettingsService
from clinic.services.staff_auth import StaffAuthService
from clinic.services.staff_ops import OperationRefusedError, StaffOpsService
from clinic.shared.api.pagination import Cursors
from clinic.shared.crypto import Crypto, build_crypto
from clinic.shared.db import install_context_guard, tenant_session
from clinic.shared.errors import ProblemError
from clinic.shared.health import Readiness, is_ready
from clinic.shared.mail import MailSender, mail_sender
from clinic.shared.problems import database_error_handler, shown_path

log = structlog.get_logger(__name__)

REQUEST_ID_PATTERN = re.compile(r"^[A-Za-z0-9-]{8,64}$")
LOGIN_ATTEMPTS_PER_MINUTE = 10
SECURITY_HEADERS = {
    "X-Content-Type-Options": "nosniff",
    "Referrer-Policy": "no-referrer",
    "Content-Security-Policy": "default-src 'none'; frame-ancestors 'none'",
    "Cache-Control": "no-store",
}
STATUS_CODES = {
    400: "VALIDATION_ERROR",
    401: "UNAUTHENTICATED",
    403: "FORBIDDEN",
    404: "NOT_FOUND",
    405: "METHOD_NOT_ALLOWED",
    422: "VALIDATION_ERROR",
    423: "ACCOUNT_LOCKED",
    429: "RATE_LIMITED",
}


async def _http_error(_: Request, exc: Exception) -> Response:
    if not isinstance(exc, StarletteHTTPException):
        raise exc
    message = exc.detail if isinstance(exc.detail, str) else HTTPStatus(exc.status_code).phrase
    return error_response(exc.status_code, STATUS_CODES.get(exc.status_code, "ERROR"), message)


def _probe(session_factory: async_sessionmaker[AsyncSession]) -> Readiness:
    async def probe() -> bool:
        async with tenant_session(session_factory) as session:
            await session.execute(text("select 1"))
        return True

    return probe


def _services(
    settings: Settings,
    session_factory: async_sessionmaker[AsyncSession],
    clock: Callable[[], datetime],
    mail: MailSender,
    phones: PhoneIndex,
) -> ApiServices:
    clinic_settings = ClinicSettingsService(session_factory)
    booking = BookingService(session_factory, clinic_settings, clock=clock)
    availability = AvailabilityService(session_factory, clinic_settings, clock=clock)
    secret = settings.auth_secret.get_secret_value().encode()
    platform_schema = settings.db_platform_schema
    people = account_services(settings, session_factory, mail)
    auth = StaffAuthService(session_factory, secret=secret, clock=clock, accounts=people.accounts)
    entitlements = Entitlements(SqlEntitlementStore(session_factory, platform_schema))
    return ApiServices(
        settings=settings,
        session_factory=session_factory,
        auth=auth,
        staff=StaffAuth(
            session_factory,
            LocalIdentityProvider(session_factory, platform_schema, secret=secret, mail=mail),
            people.store,
            people.accounts,
        ),
        directory=people.directory,
        lifecycle=people.lifecycle,
        invitations=people.invitations,
        entitlements=entitlements,
        ops=StaffOpsService(
            session_factory, clinic_settings, booking, availability, clock=clock, phones=phones
        ),
        admin=AdminService(session_factory, clinic_settings, auth, people.store, clock=clock, phones=phones),
        login_limiter=RateLimiter(max_messages=LOGIN_ATTEMPTS_PER_MINUTE),
        tenant_settings=TenantSettings(
            session_factory, clinic_settings, entitlements, SqlQueuedMessages(), key_service=phones.sealing
        ),
        branches=Branches(session_factory, clinic_settings, entitlements, clock=clock),
        departments=Departments(session_factory, clinic_settings, entitlements, platform_schema),
    )


def _scheduling(
    settings: Settings,
    session_factory: async_sessionmaker[AsyncSession],
    clock: Callable[[], datetime],
    payments: PaymentHolds,
    outbound: Outbound,
) -> SchedulingServices:
    audit = SqlAuditWriter(settings.auth_secret.get_secret_value().encode())
    fees = FeeMaster(last_visit=last_completed_visit)
    entitlements = Entitlements(SqlEntitlementStore(session_factory, settings.db_platform_schema))
    return build_scheduling(
        session_factory,
        ClinicSettingsService(session_factory),
        fees,
        audit,
        entitlements=entitlements,
        clock=clock,
        payments=payments,
        outbound=outbound,
        display_lookup=SqlDisplayLookup(session_factory, settings.db_schema),
    )


def _doctor_services(
    settings: Settings,
    session_factory: async_sessionmaker[AsyncSession],
    clock: Callable[[], datetime],
    tasks: AiTasks,
) -> DoctorServices:
    secret = settings.auth_secret.get_secret_value().encode()
    return build_doctor_services(
        session_factory,
        ClinicSettingsService(session_factory),
        SqlAuditWriter(secret),
        secret,
        clock=clock,
        tasks=tasks,
    )


def create_app(
    settings: Settings | None = None,
    *,
    readiness: Readiness | None = None,
    session_factory: async_sessionmaker[AsyncSession] | None = None,
    clock: Callable[[], datetime] = utc_now,
    mail: MailSender | None = None,
    crypto: Crypto | None = None,
    otp_sender: OtpSender | None = None,
    operators: OperatorAccess | None = None,
) -> FastAPI:
    settings = settings or get_settings()
    dispose: Callable[[], Awaitable[None]] | None = None
    if session_factory is None:
        engine = make_engine(DbTarget.app(settings), settings)
        install_context_guard(engine)
        session_factory = make_session_factory(engine)
        dispose = engine.dispose
    probe = readiness or _probe(session_factory)
    development = settings.env == "development"
    sites = PatientSites(
        SqlHostedTenants(session_factory, settings.db_platform_schema), SqlPublicProfiles(session_factory)
    )
    secret = settings.auth_secret.get_secret_value().encode()
    audit = SqlAuditWriter(secret)
    crypto = crypto or build_crypto(settings, session_factory, settings.db_platform_schema)
    patient_sessions = PatientSessions(
        session_factory,
        crypto=crypto,
        sender=otp_sender or NotConnectedOtpSender(),
        holders=Registry(),
        audit=audit,
        secret=secret,
    )
    claim_notices = ClaimNotices(
        Outbound(crypto, SqlConsents(), ClinicSettingsService(session_factory), clock=clock)
    )
    claim_completion = ClaimCompletion(SqlConsents(), audit, crypto, claim_notices)
    patients = PatientsServices(
        family=FamilyLinks(session_factory, SqlConsents(), audit, codes=patient_sessions, crypto=crypto),
        edits=FamilyEdits(session_factory, audit, codes=patient_sessions, crypto=crypto),
        change_requests=ChangeRequests(
            session_factory,
            audit,
            crypto,
            Cursors(secret, "patient-change-requests"),
            outbound=Outbound(crypto, SqlConsents(), ClinicSettingsService(session_factory), clock=clock),
        ),
        family_settings=FamilySettings(session_factory, audit),
        directory=PersonDirectory(session_factory, crypto, audit),
        record=PersonRecord(session_factory, audit),
        children_consents=ChildrenConsents(session_factory),
        claims=ProfileClaims(
            session_factory,
            SqlConsents(),
            audit,
            codes=patient_sessions,
            crypto=crypto,
            completion=claim_completion,
            notices=claim_notices,
            window=timedelta(hours=settings.profile_claim_dispute_hours),
        ),
        claim_review=ClaimReview(session_factory, audit, Cursors(secret, "profile-claims"), claim_completion),
    )
    clinic_settings = ClinicSettingsService(session_factory)
    payments = payment_services(
        settings,
        session_factory,
        crypto,
        audit,
        Outbound(crypto, SqlConsents(), clinic_settings, clock=clock),
        secret,
        step_up_max_age=timedelta(seconds=settings.step_up_max_age_seconds),
        clock=clock,
    )
    scheduling = _scheduling(
        settings,
        session_factory,
        clock,
        PaymentHolds(payments.runner, audit, payments.intents),
        Outbound(crypto, SqlConsents(), clinic_settings, clock=clock),
    )
    directory = Directory(
        session_factory,
        clinic_settings,
        FeeMaster(last_visit=last_completed_visit),
        scheduling.availability.next_free,
        Cursors(secret, "doctor-directory"),
    )
    sender = mail or mail_sender(settings)
    # The operations API signs in and serves operators through their own roles only (D-71).
    operator_engines: list[AsyncEngine] = []
    if operators is None and (targets := DbTarget.operator_roles(settings)) is not None:
        signin_target, ops_target = targets
        signin_engine, ops_engine = make_engine(signin_target, settings), make_engine(ops_target, settings)
        operator_engines = [signin_engine, ops_engine]
        store = SqlOperatorSignIn(signin_engine, ops_engine, settings.db_platform_schema)
        operators = OperatorAccess(store, secret=secret, mail=sender)
    ops_app = create_ops_app(operators, development=development)
    compliance = staff_compliance(
        settings,
        session_factory,
        audit,
        sender,
        Outbound(crypto, SqlConsents(), clinic_settings, clock=clock),
        patients.edits,
    )
    patient_app = create_patient_app(
        sites,
        patient_sessions=patient_sessions,
        patients=patients,
        directory=directory,
        booking=PatientBooking(
            directory,
            scheduling.availability,
            scheduling.booking,
            patients.family,
            clinic_settings,
            scheduling.holds,
        ),
        compliance=compliance,
        development=development,
    )
    channels = staff_channels(settings, session_factory, crypto, audit, secret, clock=clock)
    assistant = staff_assistant(
        settings,
        session_factory,
        crypto,
        audit,
        settings.gemini_api_key,
        step_up_max_age=timedelta(seconds=settings.step_up_max_age_seconds),
        timeout_override=settings.llm_timeout_seconds,
        clock=clock,
    )

    @asynccontextmanager
    async def lifespan(_: FastAPI) -> AsyncIterator[None]:
        # Starlette does not run the lifespan of a mounted app.
        async with patient_app.router.lifespan_context(patient_app):
            yield
        for close in (*channels.closers, *assistant.closers):
            await close()
        for engine in operator_engines:
            await engine.dispose()
        if dispose is not None:
            await dispose()

    app = FastAPI(
        title="Clinic staff API",
        version="0.1.0",
        docs_url="/api/v1/docs" if development else None,
        redoc_url=None,
        openapi_url="/api/v1/openapi.json" if development else None,
        lifespan=lifespan,
    )
    app.state.services = _services(settings, session_factory, clock, sender, PhoneIndex(crypto))
    app.state.scheduling = scheduling
    app.state.doctor_services = _doctor_services(settings, session_factory, clock, assistant.tasks)
    app.state.patients = patients
    app.state.channels = channels
    app.state.assistant = assistant
    app.state.compliance = compliance
    app.state.payments = payments
    app.state.estimates = estimate_services(settings, session_factory, crypto, audit, secret, clock=clock)
    app.state.document_settings = document_settings(settings, session_factory, audit)
    app.add_exception_handler(StarletteHTTPException, _http_error)
    app.add_exception_handler(RequestValidationError, validation_error_handler)
    app.add_exception_handler(ApiError, api_error_handler)
    app.add_exception_handler(OperationRefusedError, refused_handler)
    # Phase 2 problem details (backend LLD 6.5). Only a missing tenant context turns a database error into a
    # problem; every other database error still reaches the generic 500 in request_context below.
    app.add_exception_handler(ProblemError, staff_problem_handler)
    app.add_exception_handler(DBAPIError, database_error_handler)
    # The tenant of each request comes from its session (current_staff); without one these fail closed.
    app.include_router(routes_auth.router, prefix="/api/v1")
    app.include_router(staff_accounts.router, prefix="/api/v1")
    app.include_router(staff_members.router, prefix="/api/v1")
    app.include_router(routes_staff.router, prefix="/api/v1")
    app.include_router(routes_admin.router, prefix="/api/v1")
    app.include_router(settings_api.router, prefix="/api/v1")
    app.include_router(org_staff.router, prefix="/api/v1")
    app.include_router(routes_scheduling.router, prefix="/api/v1")
    app.include_router(routes_queue.router, prefix="/api/v1")
    app.include_router(routes_displays.router, prefix="/api/v1")
    app.include_router(routes_fees.router, prefix="/api/v1")
    app.include_router(routes_rosters.router, prefix="/api/v1")
    app.include_router(routes_profiles.router, prefix="/api/v1")
    app.include_router(routes_holidays.router, prefix="/api/v1")
    app.include_router(patients_staff.router, prefix="/api/v1")
    app.include_router(channels_staff.router, prefix="/api/v1")
    app.include_router(assistant_staff.router, prefix="/api/v1")
    app.include_router(compliance_staff.router, prefix="/api/v1")
    app.include_router(payments_staff.router, prefix="/api/v1")
    app.include_router(estimates_staff.router, prefix="/api/v1")
    app.include_router(care_document_settings.router, prefix="/api/v1")
    app.mount(PATIENT_API_PATH, patient_app)
    app.mount(OPS_API_PATH, ops_app)

    @app.middleware("http")
    async def request_context(
        request: Request, call_next: Callable[[Request], Awaitable[Response]]
    ) -> Response:
        incoming = request.headers.get("X-Request-ID", "")
        request_id = incoming if REQUEST_ID_PATTERN.fullmatch(incoming) else new_request_id()
        started = time.perf_counter()
        with bind_request_id(request_id):
            try:
                response = await call_next(request)
            except Exception as exc:
                log.error(
                    "http_unhandled_error",
                    method=request.method,
                    path=shown_path(request),
                    **safe_exception_fields(exc),
                )
                response = error_response(500, "ERROR", "Something went wrong. Please try again.")
            response.headers["X-Request-ID"] = request_id
            response.headers.update(SECURITY_HEADERS)
            # Path only: query strings can carry personal data such as a phone lookup.
            log.info(
                "http_request",
                method=request.method,
                path=shown_path(request),
                status=response.status_code,
                latency_ms=int((time.perf_counter() - started) * 1000),
            )
            return response

    @app.get("/healthz", include_in_schema=False)
    async def healthz() -> dict[str, str]:
        return {"status": "ok"}

    @app.get("/readyz", include_in_schema=False, dependencies=[Depends(tenant_one_request)])
    async def readyz() -> JSONResponse:
        # The 5 s budget every process shares (clinic.shared.health.READINESS_TIMEOUT_S).
        if await is_ready(probe):
            return JSONResponse({"status": "ready"})
        return JSONResponse({"status": "unavailable"}, status_code=503)

    return app
