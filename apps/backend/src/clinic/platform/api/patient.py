"""Public reads of the patient API (backend LLD 7.4): no session, one hospital per host (P8-S01-T02)."""

from collections.abc import AsyncIterator
from dataclasses import dataclass
from typing import Annotated, Final

from fastapi import APIRouter, Depends, Request
from pydantic import BaseModel

from clinic.identity.app.patient_sessions import PatientSessions
from clinic.platform.api.csp_reports import CspViolations
from clinic.platform.app.patient_site import PatientSites
from clinic.platform.domain.patient_site import HostedTenant
from clinic.shared.api.endpoint import endpoint
from clinic.shared.api.routing import StrictRoute
from clinic.shared.observability import bind_entry_point, new_request_id, request_id_var
from clinic.shared.problems import route_label
from clinic.shared.tenancy import Actor, TenantContext, tenant_scope

# Who acts for a visitor who has not signed in.
PATIENT_API: Final = Actor(kind="system", audit_id="patient-api")


@dataclass(frozen=True)
class PatientApiServices:
    sites: PatientSites
    violations: CspViolations
    patient_sessions: PatientSessions


def services(request: Request) -> PatientApiServices:
    api_services: PatientApiServices = request.app.state.services
    return api_services


Api = Annotated[PatientApiServices, Depends(services)]


async def patient_tenant(request: Request, api: Api) -> AsyncIterator[HostedTenant]:
    """Runs the request as the tenant of its `Host` header.

    Nothing else is read for it. `X-Forwarded-Host` in particular is text any client can send, and uvicorn
    does not apply it either, whatever FORWARDED_ALLOW_IPS says: that setting is about the client's address
    and the scheme. CloudFront and the load balancer pass the browser's Host on unchanged.
    """
    tenant = await api.sites.tenant_for(request.headers.getlist("host"))
    ctx = TenantContext(
        tenant_id=tenant.tenant_id,
        actor=PATIENT_API,
        source="patient",
        request_id=request_id_var.get() or new_request_id(),
        locale=tenant.default_locale,
        db_route=tenant.db_route,
    )
    with bind_entry_point(route_label(request)), tenant_scope(ctx):
        yield tenant


Tenant = Annotated[HostedTenant, Depends(patient_tenant)]

router = APIRouter(route_class=StrictRoute)


class TenantView(BaseModel):
    """Branding, enabled languages, branches, departments and opening hours join when their tables exist."""

    name: str
    phone: str
    address: str
    front_desk_hours: str
    timezone: str
    default_locale: str


@router.get("/tenant")
@endpoint(auth="public", entitlement=None, idempotency="none", rate_limit="P")
async def get_tenant(tenant: Tenant, api: Api) -> TenantView:
    profile = await api.sites.profile()
    return TenantView(
        name=profile.name,
        phone=profile.phone,
        address=profile.address,
        front_desk_hours=profile.front_desk_hours,
        timezone=profile.timezone,
        default_locale=tenant.default_locale,
    )
