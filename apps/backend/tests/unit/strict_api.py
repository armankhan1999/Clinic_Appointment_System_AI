"""The real staff API app with a signed-in admin and services that only record calls (no database)."""

import uuid
from dataclasses import dataclass, replace
from typing import Any, cast

import httpx
from fastapi import FastAPI
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from clinic.api.app import create_app
from clinic.api.deps import SESSION_COOKIE, ApiServices
from clinic.identity.app.access import Access, RoleGrant
from clinic.identity.app.staff_auth import StaffAuth, Workplace
from clinic.identity.domain.permissions import Permission
from clinic.platform.app.entitlements import Entitlements
from clinic.services.admin import AdminService
from clinic.services.staff_auth import Role, StaffAuthService, StaffPrincipal, csrf_token_for
from clinic.services.staff_ops import StaffOpsService
from clinic.shared.tenancy import TENANT_1_ID

from ..phase1_roles import phase1_access
from .test_config import make_settings

TOKEN = "session-token-for-unit-test"
ANY_ID = "0193f6c2-7d1e-7000-8000-0000000000aa"


class ReachedServiceError(Exception):
    """Raised by a recorded call: the request passed validation and would have read or written data."""


type Call = tuple[str, tuple[Any, ...], dict[str, Any]]


class RecordingService:
    """Every method call is recorded and stopped, so an empty `calls` proves that nothing was written.

    `answers` lets a method return instead.
    """

    def __init__(self) -> None:
        self.calls: list[Call] = []
        self.answers: dict[str, Any] = {}

    def __getattr__(self, name: str) -> Any:
        async def call(*args: Any, **kwargs: Any) -> Any:
            self.calls.append((name, args, kwargs))
            if name in self.answers:
                return self.answers[name]
            raise ReachedServiceError(name)

        return call


class RecordingSessions(RecordingService):
    """In place of the session factory, for the routes that read the database themselves."""

    def __call__(self) -> AsyncSession:
        self.calls.append(("database", (), {}))
        raise ReachedServiceError("database")


class RecordingAuth(RecordingService):
    def __init__(self, role: Role) -> None:
        super().__init__()
        # An admin holds every permission hospital-wide, so permission checks pass and the request's own
        # rules decide the answer; other roles hold what revision p006 seeds for their template.
        access = Access([RoleGrant(role, frozenset(Permission))]) if role == "admin" else phase1_access(role)
        self.principal = StaffPrincipal(uuid.UUID(ANY_ID), "asha", "Asha", role, uuid.uuid4(), access=access)

    async def authenticate(self, token: str, *, touch: bool) -> StaffPrincipal | None:
        return self.principal if token == TOKEN else None


@dataclass(frozen=True)
class StrictApi:
    app: FastAPI
    client: httpx.AsyncClient
    auth: RecordingAuth
    staff: RecordingService
    ops: RecordingService
    admin: RecordingService
    sessions: RecordingSessions

    @property
    def calls(self) -> list[Call]:
        return [*self.auth.calls, *self.staff.calls, *self.ops.calls, *self.admin.calls, *self.sessions.calls]


async def _ready() -> bool:
    return True


def strict_api(*, role: Role = "admin", signed_in: bool = True, real_services: bool = False) -> StrictApi:
    """`real_services` keeps the real daily and admin services, which check before they open a session."""
    sessions = RecordingSessions()
    factory = cast(async_sessionmaker[AsyncSession], sessions)
    app = create_app(make_settings(), readiness=_ready, session_factory=factory)
    auth, staff, ops, admin = RecordingAuth(role), RecordingService(), RecordingService(), RecordingService()
    entitlements = RecordingService()
    staff.answers["workplace"] = Workplace(TENANT_1_ID, "Demo Family Clinic", (), ())
    entitlements.answers["enabled"] = []
    services: ApiServices = app.state.services
    services = replace(
        services,
        auth=cast(StaffAuthService, auth),
        staff=cast(StaffAuth, staff),
        entitlements=cast(Entitlements, entitlements),
    )
    if not real_services:
        services = replace(services, ops=cast(StaffOpsService, ops), admin=cast(AdminService, admin))
    app.state.services = services
    client = httpx.AsyncClient(
        transport=httpx.ASGITransport(app=app),
        base_url="http://testserver",
        cookies={SESSION_COOKIE: TOKEN} if signed_in else {},
        headers={"X-CSRF-Token": csrf_token_for(TOKEN), "If-Match": '"1"'},
    )
    return StrictApi(app, client, auth, staff, ops, admin, sessions)
