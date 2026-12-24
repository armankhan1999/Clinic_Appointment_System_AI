"""A data rights request from the signed-in account holder in the patient app, and the holder's own requests
with their reference and due date (E02-S04-T02, T05, E02-S04-AC1; backend LLD 7.4). Rate class P to ask, R to
read.

The session signed in with an OTP on the holder's own number (P8-S03), so the request starts `verified`. It is
about the holder or a person on their family; any other person is 404, the same as one that does not exist.
"""

from datetime import datetime
from uuid import UUID

from fastapi import APIRouter, Request, Response

from clinic.compliance.api.staff import Compliance
from clinic.compliance.app.rights import RightsKind, RightsView
from clinic.identity.api.patient import PatientSession, rate_class
from clinic.services.availability import utc_now
from clinic.shared.api.client import origin_of
from clinic.shared.api.endpoint import endpoint
from clinic.shared.api.idempotency import REPLAYED_HEADER, IdempotencyKeyHeader
from clinic.shared.api.routing import StrictRoute
from clinic.shared.api.schemas import RequestBody

router = APIRouter(route_class=StrictRoute, tags=["data rights"])


class PatientRightsIn(RequestBody):
    kind: RightsKind
    person_id: UUID | None = None  # a person on the holder's family; none: the holder themselves


class PatientRightsOut(RequestBody):
    """What the holder needs to follow the request up: its reference and the date the answer is due."""

    reference: str
    kind: str
    status: str
    received_at: datetime
    due_at: datetime


class PatientRightsListOut(RequestBody):
    items: list[PatientRightsOut]
    server_time: datetime


@router.get("/rights-requests", openapi_extra=rate_class("R"))
@endpoint(auth="patient", entitlement=None, idempotency="none", rate_limit="R")
async def my_rights_requests(principal: PatientSession, compliance: Compliance) -> PatientRightsListOut:
    views = await compliance.rights.list_for_holder(principal.account_holder_id)
    return PatientRightsListOut(
        items=[_out(view) for view in views],
        server_time=utc_now(),
    )


@router.post("/rights-requests", status_code=201, openapi_extra=rate_class("P"))
@endpoint(auth="patient", entitlement=None, idempotency="key", rate_limit="P")
async def request_rights(
    body: PatientRightsIn,
    key: IdempotencyKeyHeader,
    request: Request,
    response: Response,
    principal: PatientSession,
    compliance: Compliance,
) -> PatientRightsOut:
    view = await compliance.rights.log_by_holder(
        principal.account_holder_id,
        body.kind,
        "web",
        body.person_id,
        origin_of(request),
        signed_in_with_otp=True,
        idempotency_key=key,
    )
    if view.replayed:
        response.headers[REPLAYED_HEADER] = "true"
    return _out(view)


def _out(view: RightsView) -> PatientRightsOut:
    return PatientRightsOut(
        reference=view.reference,
        kind=view.kind,
        status=view.status,
        received_at=view.received_at,
        due_at=view.due_at,
    )
