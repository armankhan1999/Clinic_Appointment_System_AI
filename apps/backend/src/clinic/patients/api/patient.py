"""The family of the signed-in account holder in the patient app (E06-S02; backend LLD 7.4). Rate class P."""

from fastapi import APIRouter, Request, Response

from clinic.identity.api.patient import PatientSession, client_of, rate_class
from clinic.patients.api.deps import Patients
from clinic.patients.api.schemas import FamilyOut, Locale, MemberBody, MemberOut, family_out, member_out
from clinic.shared.api.endpoint import endpoint
from clinic.shared.api.idempotency import REPLAYED_HEADER, IdempotencyKeyHeader
from clinic.shared.api.routing import StrictRoute
from clinic.shared.tenancy import current_tenant

router = APIRouter(route_class=StrictRoute, tags=["family"])


@router.get("/family", openapi_extra=rate_class("P"))
@endpoint(auth="patient", entitlement=None, idempotency="none", rate_limit="P")
async def get_family(query: Locale, principal: PatientSession, patients: Patients) -> FamilyOut:
    family = await patients.family.family(
        principal.account_holder_id, query.locale or current_tenant().locale
    )
    return family_out(family)


@router.post("/family", status_code=201, openapi_extra=rate_class("P"))
@endpoint(auth="patient", entitlement=None, idempotency="key", rate_limit="P")
async def add_member(
    body: MemberBody,
    key: IdempotencyKeyHeader,
    request: Request,
    response: Response,
    principal: PatientSession,
    patients: Patients,
) -> MemberOut:
    added = await patients.family.add_for_patient(
        principal.account_holder_id, body.member(), client_of(request), idempotency_key=key
    )
    if added.replayed:
        response.headers[REPLAYED_HEADER] = "true"
    return member_out(added.member)
