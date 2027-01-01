"""P7-S10-T01 (P7-S10-AC1, CTL-21): every request model in the route table is strict.

Walks the routes of every HTTP app and every model a request can fill: JSON bodies, query-parameter models,
nested models, unions and lists, and path, header and cookie values. It fails with a message naming the route
and the field when a model does not inherit the strict base, or when a text, list, number or date has no
bounds. CI runs it with the unit tests, so a lax request model fails the build.

Provider webhooks (Telegram, WhatsApp, payment gateways) are not our contract: providers add fields at any
time, and a rejected payload would be lost. Their routes are not `StrictRoute`s; each one is listed in
NOT_STRICT_ROUTES with the reason, and P7-S10-T02 (P7-S10-AC2) checks its payload against the provider's
schema.
"""

import dataclasses
import datetime as dt
import enum
import types
import uuid
from collections.abc import Iterable, Iterator
from typing import Annotated, Any, Literal, TypeAliasType, TypedDict, Union, get_args, get_origin

import pytest
from annotated_types import Ge, GroupedMetadata, Gt, Le, Lt, MaxLen
from fastapi import APIRouter, Body, Depends, FastAPI, Path, Query, Request
from fastapi.dependencies.models import Dependant
from fastapi.routing import APIRoute, RouteContext, iter_route_contexts
from pydantic import AwareDatetime, BaseModel, ConfigDict, Field
from pydantic.fields import FieldInfo
from starlette.routing import Mount

from clinic.api.app import create_app
from clinic.entrypoints.gateway import create_gateway_app
from clinic.entrypoints.lifecycle import Drain, health_app
from clinic.shared.api.routing import StrictRoute
from clinic.shared.api.schemas import Identifier, IsoDate, PlainText, QueryParams, RequestBody, StrictModel

from .test_config import make_settings

_HEALTH = "health check for the load balancer: takes no input"
_DOCS = "FastAPI's own documentation page, served only in development: takes no input"
# Routes outside the strict rules, as "<app> <path>", each with its reason. A provider webhook route goes here
# with "provider payload: ..." when P4-S04-T02 adds it; there is none yet.
NOT_STRICT_ROUTES: dict[str, str] = {
    "api /healthz": _HEALTH,
    "api /readyz": _HEALTH,
    "api /api/v1/openapi.json": _DOCS,
    "api /api/v1/docs": _DOCS,
    "api /docs/oauth2-redirect": _DOCS,
    "api /api/patient/v1/openapi.json": _DOCS,
    "api /api/patient/v1/docs": _DOCS,
    "api /api/patient/v1/docs/oauth2-redirect": _DOCS,
    "api /api/ops/v1/openapi.json": _DOCS,
    "api /api/ops/v1/docs": _DOCS,
    "api /api/ops/v1/docs/oauth2-redirect": _DOCS,
    "api /api/patient/v1/csp-reports": (
        "browser payload: the CSP and Reporting API standards define the body, and browsers add members; "
        "tests/unit/test_csp_reports.py covers what it accepts"
    ),
    "gateway /healthz": _HEALTH,
    "gateway /readyz": _HEALTH,
    "health port /healthz": _HEALTH,
    "health port /readyz": _HEALTH,
}


async def _ready() -> bool:
    return True


def all_apps() -> dict[str, FastAPI]:
    return {
        "api": create_app(make_settings(env="development"), readiness=_ready),
        "gateway": create_gateway_app(readiness=_ready),
        "health port": health_app(Drain(), _ready),
    }


# --- the walk ---

_NEEDS_NO_BOUNDS = (bool, uuid.UUID, dt.time, type(None))
_NUMBERS = {int: "int", float: "float"}
_MOMENTS = {dt.date: "date", dt.datetime: "datetime", AwareDatetime: "datetime"}


def _constraints(metadata: Iterable[Any]) -> Iterator[Any]:
    for item in metadata:
        if isinstance(item, FieldInfo):
            yield from _constraints(item.metadata)
        elif isinstance(item, GroupedMetadata):
            yield from _constraints(item)
        else:
            yield item


def problems_of(annotation: Any, where: str, metadata: tuple[Any, ...] = ()) -> Iterator[str]:
    """What is not strict about a value of this type, one message per field."""
    origin, args = get_origin(annotation), get_args(annotation)
    bounds = tuple(type(c) for c in _constraints(metadata))
    if isinstance(annotation, TypeAliasType):
        yield from problems_of(annotation.__value__, where, metadata)
    elif origin is Annotated:
        yield from problems_of(args[0], where, (*metadata, *args[1:]))
    elif origin in (Union, types.UnionType):
        for arg in args:
            yield from problems_of(arg, where, metadata)
    elif origin is Literal:
        return
    elif origin is list:
        if MaxLen not in bounds:
            yield f"{where}: a list without max_length"
        yield from problems_of(args[0], f"{where}[]")
    elif isinstance(annotation, type) and issubclass(annotation, BaseModel):
        yield from _model_problems(annotation, where)
    elif annotation in _NEEDS_NO_BOUNDS or (
        isinstance(annotation, type) and issubclass(annotation, enum.Enum)
    ):
        return
    elif annotation is str:
        if MaxLen not in bounds:
            yield f"{where}: text without max_length"
    elif kind := (_NUMBERS | _MOMENTS).get(annotation):
        if not {Ge, Gt} & set(bounds) or not {Le, Lt} & set(bounds):
            yield f"{where}: {kind} without a lower and an upper bound"
    else:
        yield f"{where}: {annotation!r} is not a strict request model or a bounded value"


def _model_problems(model: type[BaseModel], where: str) -> Iterator[str]:
    name = model.__name__
    if not issubclass(model, StrictModel):
        yield f"{where}: {name} does not inherit RequestBody or QueryParams (clinic.shared.api.schemas)"
    elif model.model_config.get("extra") != "forbid":
        yield f"{where}: {name} turns extra='forbid' off"
    for field_name, field in model.model_fields.items():
        yield from problems_of(field.annotation, f"{where} {name}.{field_name}", tuple(field.metadata))


def _flat(dependant: Dependant) -> Iterator[Dependant]:
    yield dependant
    for child in dependant.dependencies:
        yield from _flat(child)


def _model_in(annotation: Any) -> list[type[BaseModel]]:
    parts = get_args(annotation) if get_origin(annotation) in (Union, types.UnionType) else (annotation,)
    return [p for p in parts if isinstance(p, type) and issubclass(p, BaseModel)]


def _route_problems(route: APIRoute, dependant: Dependant, label: str) -> Iterator[str]:
    parts = list(_flat(dependant))
    bodies = [f for d in parts for f in d.body_params]
    queries = [f for d in parts for f in d.query_params]
    if len(queries) != 1 or not any(
        issubclass(m, QueryParams) for m in _model_in(queries[0].field_info.annotation)
    ):
        yield (f"{label} query: declare one QueryParams model, so unknown parameters are rejected")
    if set(route.methods or ()) - {"GET", "HEAD", "OPTIONS"} and not bodies:
        yield f"{label} body: an unsafe method without a body rule would ignore a body"
    for field in bodies:
        models = _model_in(field.field_info.annotation)
        if not models or any(not m.model_config.get("strict") for m in models if issubclass(m, StrictModel)):
            yield f"{label} body: {field.field_info.annotation!r} is not a RequestBody"
    for kind in ("body", "query", "path", "header", "cookie"):
        for d in parts:
            for field in getattr(d, f"{kind}_params"):
                info = field.field_info
                yield from problems_of(info.annotation, f"{label} {kind} {field.name}", tuple(info.metadata))


def _routes(app: FastAPI, prefix: str = "") -> Iterator[tuple[str, RouteContext]]:
    """Every route with its full path, those of mounted apps included."""
    for context in iter_route_contexts(app.routes):
        path = f"{prefix}{context.path}"
        route = context.original_route
        if isinstance(route, Mount) and isinstance(route.app, FastAPI):
            yield from _routes(route.app, path)
        else:
            yield path, context


def not_strict(app_name: str, app: FastAPI) -> dict[str, list[str]]:
    """{"<app> <path>": problems} for every route of the app that breaks a rule."""
    found: dict[str, list[str]] = {}
    for path, context in _routes(app):
        key = f"{app_name} {path}"
        route = context.original_route
        if not isinstance(route, StrictRoute):
            found.setdefault(key, []).append(f"{key}: not a StrictRoute, so unknown input is ignored")
            continue
        label = f"{app_name} {'/'.join(sorted(route.methods or ()))} {path}"
        found.setdefault(key, []).extend(_route_problems(route, context.dependant, label))
    return {key: messages for key, messages in found.items() if messages}


# --- the real route table ---


def test_every_request_model_in_the_route_table_inherits_the_strict_base() -> None:
    failures = [
        message
        for name, app in all_apps().items()
        for key, messages in not_strict(name, app).items()
        if key not in NOT_STRICT_ROUTES
        for message in messages
    ]
    assert failures == [], "\n" + "\n".join(failures)


def test_every_route_outside_the_strict_rules_is_listed_with_a_reason_and_still_exists() -> None:
    present = {key for name, app in all_apps().items() for key in not_strict(name, app)}
    assert set(NOT_STRICT_ROUTES) - present == set(), "an entry no route uses any more"
    assert all(reason.strip() for reason in NOT_STRICT_ROUTES.values())


# Added next to the 35 Phase 1 endpoints (backend LLD 7.8): each path and method.
PHASE2_ENDPOINTS = {
    "POST /api/v1/auth/login/resend",
    "POST /api/v1/auth/login/verify",
    "POST /api/v1/auth/session/tenant",
    "GET /api/v1/roles",
    "GET /api/v1/staff",
    "GET /api/v1/staff/{staff_id}",
    "PUT /api/v1/staff/{staff_id}/roles",
    # P2-S06: settings with branch overrides
    "GET /api/v1/tenant/settings",
    "PATCH /api/v1/tenant/settings",
    "GET /api/v1/branches/{branch_id}/settings",
    "PATCH /api/v1/branches/{branch_id}/settings",
    # E01-S01, E01-S02: branches
    "GET /api/v1/branches",
    "GET /api/v1/branches/{branch_id}",
    "PATCH /api/v1/branches/{branch_id}",
    "POST /api/v1/branches",
    "POST /api/v1/branches/{branch_id}/activate",
    "POST /api/v1/branches/{branch_id}/deactivate",
    # E01-S03: departments
    "GET /api/v1/departments",
    "GET /api/v1/departments/mapping-review",
    "POST /api/v1/departments",
    "PATCH /api/v1/departments/{department_id}",
    "DELETE /api/v1/departments/{department_id}",
    "POST /api/v1/departments/{department_id}/doctors",
    "GET /api/v1/availability/earliest",
    # E01-S04: the roster routes replace the Phase 1 week on the same paths and add the preview
    "POST /api/v1/doctors/{doctor_id}/schedule/preview",
    # E01-S01: holidays of a branch or of every branch
    "GET /api/v1/holidays",
    "POST /api/v1/holidays",
    "DELETE /api/v1/holidays/{holiday_id}",
    "GET /api/v1/fee-items",
    "POST /api/v1/fee-items",
    "PATCH /api/v1/fee-items/{fee_item_id}",
    "GET /api/v1/account-holders/{holder_id}/persons",
    "POST /api/v1/account-holders/{holder_id}/persons",
    "GET /api/v1/tenant/settings/family",
    "PATCH /api/v1/tenant/settings/family",
    "GET /api/v1/compliance/consents/report",
    "POST /api/v1/persons/search",
    "GET /api/v1/persons/{person_id}",
    "PATCH /api/v1/persons/{person_id}",
    "DELETE /api/v1/family-links/{link_id}",
    "GET /api/v1/patient-change-requests",
    "POST /api/v1/patient-change-requests/{request_id}/approve",
    "POST /api/v1/patient-change-requests/{request_id}/reject",
    "GET /api/v1/profile-claims",
    "POST /api/v1/profile-claims/{claim_id}/uphold",
    "POST /api/v1/profile-claims/{claim_id}/reject",
    "POST /api/v1/tickets/{ticket_id}/move",
    "GET /api/v1/attention/events",
    "GET /api/v1/tickets/{ticket_id}/move-targets",
    "GET /api/v1/doctors/{doctor_id}/profile",
    "PATCH /api/v1/doctors/{doctor_id}/profile",
    "POST /api/v1/doctors/{doctor_id}/profile/publish",
    "POST /api/v1/doctors/{doctor_id}/profile/bio-drafts",
    "POST /api/v1/appointments/{appointment_id}/arrive",
    "POST /api/v1/queue/tokens",
    "GET /api/v1/queue",
    "POST /api/v1/queue/doctors/{doctor_id}/call-next",
    "POST /api/v1/queue/tokens/{token_id}/start",
    "POST /api/v1/queue/tokens/{token_id}/status",
    "POST /api/v1/queue/doctors/{doctor_id}/pause",
    "POST /api/v1/queue/doctors/{doctor_id}/resume",
    "POST /api/v1/queue/tokens/{token_id}/priority",
    "POST /api/v1/queue/tokens/{token_id}/transfer",
    # E13-S04: waiting-hall screens for branch admins, and the doctor's room the screens show (D-96)
    "POST /api/v1/display-devices",
    "GET /api/v1/display-devices",
    "POST /api/v1/display-devices/{device_id}/pair",
    "DELETE /api/v1/display-devices/{device_id}",
    "PUT /api/v1/doctors/{doctor_id}/branches/{branch_id}/room",
    # E13-S04: the TV's own calls, with no staff session
    "POST /api/v1/display-devices/{device_id}/pairing-codes",
    "GET /api/v1/queue/display",
    "GET /api/v1/queue/display/events",
    "POST /api/v1/doctors/{doctor_id}/registration-check",
    "POST /api/v1/account-holders/{holder_id}/consent-codes",
    "GET /api/v1/auth/sessions",
    "DELETE /api/v1/auth/sessions/{session_id}",
    "POST /api/v1/auth/sessions/revoke-all",
    "POST /api/v1/auth/invitations/look",
    "POST /api/v1/auth/invitations/accept",
    "POST /api/v1/staff/invitations",
    "POST /api/v1/staff/{staff_id}/invitations/resend",
    "GET /api/v1/staff/{staff_id}/sessions",
    "DELETE /api/v1/staff/{staff_id}/sessions",
    "POST /api/v1/staff/{staff_id}/mfa-reset",
    "POST /api/v1/staff/{staff_id}/deactivate",
    # E03-S01, E03-S08, E03-S11: channel accounts
    "GET /api/v1/channel-accounts",
    "GET /api/v1/channel-accounts/{account_id}",
    "POST /api/v1/channel-accounts/telegram",
    "POST /api/v1/channel-accounts/whatsapp",
    "PATCH /api/v1/channel-accounts/{account_id}",
    # E10-S07: the staff inbox
    "GET /api/v1/inbox",
    "GET /api/v1/conversations/{conversation_id}",
    "POST /api/v1/conversations/{conversation_id}/claim",
    "POST /api/v1/conversations/{conversation_id}/release",
    "POST /api/v1/conversations/{conversation_id}/messages",
    # E03-S04: message templates per purpose and language
    "GET /api/v1/message-templates",
    "GET /api/v1/message-templates/{template_id}",
    "POST /api/v1/message-templates",
    "PATCH /api/v1/message-templates/{template_id}",
    "POST /api/v1/message-templates/{template_id}/submit",
    # E10-S07-T04: the inbox's live updates
    "GET /api/v1/events",
    # E10-S12, P6-S08, E10-S11, E10-S09: assistant settings, the AI switch, usage and reply drafts
    "GET /api/v1/assistant/settings",
    "PATCH /api/v1/assistant/settings",
    "GET /api/v1/assistant/kill-switch",
    "POST /api/v1/assistant/kill-switch",
    "GET /api/v1/assistant/usage",
    "POST /api/v1/conversations/{conversation_id}/reply-drafts",
    # E10-S12-T03: approved answers change only after a second staff member approves
    "GET /api/v1/answers",
    "PATCH /api/v1/answers/{answer_id}",
    "DELETE /api/v1/answers/{answer_id}/draft",
    "POST /api/v1/answers/{answer_id}/approve",
    "GET /api/v1/answers/{answer_id}/versions",
    "POST /api/v1/answers/{answer_id}/approve-change",
    "DELETE /api/v1/answers/{answer_id}/change",
    # E10-S04-AC4: a retired knowledge document leaves retrieval at once
    "GET /api/v1/knowledge/documents",
    "POST /api/v1/knowledge/documents/{document_id}/retire",
    # E10-S05-T02: a hospital's own wording of the fixed texts, per language, approved by a second person
    "GET /api/v1/tenant/texts",
    "POST /api/v1/tenant/texts",
    "POST /api/v1/tenant/texts/{text_id}/approve",
    # E02-S01: privacy settings (notice wording, retention periods, privacy contacts)
    "GET /api/v1/consent-notices",
    "POST /api/v1/consent-notices",
    "POST /api/v1/consent-notices/{notice_id}/publish",
    "GET /api/v1/retention-policies",
    "PUT /api/v1/retention-policies",
    "GET /api/v1/privacy-contacts",
    "PUT /api/v1/privacy-contacts",
    # E02-S02-T04: consent recorded at the desk, and a person's consent ledger
    "POST /api/v1/persons/{person_id}/consents",
    "GET /api/v1/consents",
    # E02-S04-T02: rights requests with their 90-day clock
    "POST /api/v1/rights-requests",
    "GET /api/v1/rights-requests",
    "GET /api/v1/rights-requests/{request_id}",
    "POST /api/v1/rights-requests/{request_id}/verify-identity",
    "POST /api/v1/rights-requests/{request_id}/decide",
    # E02-S05-T02: dry run, enabling a rule, run reports and legal holds
    "POST /api/v1/retention-policies/dry-run",
    "POST /api/v1/retention-policies/{data_category}/enable",
    "POST /api/v1/retention-policies/{data_category}/disable",
    "GET /api/v1/retention-runs",
    "GET /api/v1/legal-holds",
    "POST /api/v1/legal-holds",
    "DELETE /api/v1/legal-holds/{hold_id}",
    # E19: gateway accounts, payment rules, payment requests, the counter QR and refunds
    "GET /api/v1/payment-gateways",
    "POST /api/v1/payment-gateways/razorpay/connect",
    "GET /api/v1/payment-gateways/razorpay/callback",
    "POST /api/v1/payment-gateways/{gateway_account_id}/disconnect",
    "GET /api/v1/payment-rules",
    "PUT /api/v1/payment-rules",
    "POST /api/v1/payment-intents",
    "GET /api/v1/payment-intents",
    "GET /api/v1/payment-intents/{intent_id}",
    "GET /api/v1/payment-intents/{intent_id}/events",
    "POST /api/v1/payment-intents/{intent_id}/links",
    "POST /api/v1/payment-intents/{intent_id}/cancel",
    "POST /api/v1/counter-qr",
    "POST /api/v1/payment-intents/{intent_id}/external",
    "GET /api/v1/payments/{payment_id}/refund-quote",
    "GET /api/v1/refund-requests",
    "POST /api/v1/refund-requests",
    "POST /api/v1/refund-requests/{refund_id}/approve",
    "POST /api/v1/refund-requests/{refund_id}/reject",
    # E19-S08: daily reconciliation and its gaps
    "GET /api/v1/reconciliation/runs",
    "GET /api/v1/reconciliation/runs/{run_id}/items",
    "GET /api/v1/reconciliation/runs/{run_id}/items.csv",
    "POST /api/v1/reconciliation/items/{item_id}/resolve",
    # E20-S09, E20-S06: payers, estimate validity and cashless cases with their IRDAI clocks
    "GET /api/v1/payers",
    "POST /api/v1/payers",
    "PATCH /api/v1/payers/{payer_id}",
    "GET /api/v1/insurance-settings",
    "PUT /api/v1/insurance-settings",
    "GET /api/v1/insurance-cases",
    "POST /api/v1/insurance-cases",
    "GET /api/v1/insurance-cases/{case_id}",
    "POST /api/v1/insurance-cases/{case_id}/events",
    "GET /api/v1/insurance-cases/{case_id}/timeline.pdf",
}


# The patient API (backend LLD 7.4), mounted at /api/patient/v1; the CSP report route is not strict.
PATIENT_PATHS = {
    "/tenant",
    "/otp/challenges",
    "/otp/challenges/{challenge_id}/verify",
    "/session",
    "/session/logout",
    "/family",
    "/family/{person_id}",
    "/family/{link_id}",
    "/family/claims",
    "/family/claims/{claim_id}/verify",
    "/family/claims/{claim_id}/cancel",
    "/family/claims/{claim_id}/dispute",
    "/doctors",
    "/doctors/{slug}",
    "/availability",
    "/slot-holds",
    "/slot-holds/{hold_id}",
    "/appointments",
    "/rights-requests",
}


# The operations API's sign-in (backend LLD 7.5, P3-S08-T03), mounted at /api/ops/v1.
OPS_ENDPOINTS = {
    "POST /auth/login",
    "POST /auth/login/resend",
    "POST /auth/login/verify",
    "POST /auth/logout",
    "GET /auth/me",
}


def test_the_walk_sees_all_35_phase1_endpoints_the_new_ones_and_the_mounted_patient_api() -> None:
    strict = [(p, c) for p, c in _routes(all_apps()["api"]) if isinstance(c.original_route, StrictRoute)]
    staff = {f"{m} {path}" for path, c in strict if path.startswith("/api/v1/") for m in c.methods or ()}
    assert staff >= PHASE2_ENDPOINTS
    assert len(staff - PHASE2_ENDPOINTS) == 35  # backend LLD 7.8
    patient = {path for path, _ in strict if path.startswith("/api/patient/v1/")}
    assert patient == {f"/api/patient/v1{path}" for path in PATIENT_PATHS}
    ops = {f"{m} {path}" for path, c in strict if path.startswith("/api/ops/v1/") for m in c.methods or ()}
    assert ops == {f"{m} /api/ops/v1{path}" for m, path in (e.split(" ") for e in OPS_ENDPOINTS)}
    assert all(path.startswith(("/api/v1/", "/api/patient/v1/", "/api/ops/v1/")) for path, _ in strict)


async def test_every_endpoint_rejects_an_unknown_query_parameter_and_an_unknown_body_field() -> None:
    from .strict_api import ANY_ID, strict_api

    api = strict_api()
    checked = 0
    for context in iter_route_contexts(api.app.routes):
        if not isinstance(context.original_route, StrictRoute):
            continue
        path = "/".join(ANY_ID if part.startswith("{") else part for part in (context.path or "").split("/"))
        for method in context.methods or ():
            # Well-formed preconditions, so the answer is about the unknown field alone.
            headers = {"If-Match": '"1"', "Idempotency-Key": "strict-probe-0001"}
            answers = [await api.client.request(method, path, params={"nope": "1"}, headers=headers)]
            if method != "GET":
                answers.append(await api.client.request(method, path, json={"nope": 1}, headers=headers))
            for answer in answers:
                assert answer.status_code == 422, f"{method} {context.path}: {answer.text}"
                errors = {e["pointer"]: e["code"] for e in answer.json()["errors"]}
                assert errors["/nope"] == "unknown_field", f"{method} {context.path}"
            checked += len(answers)
    new_writes = sum(not endpoint.startswith("GET ") for endpoint in PHASE2_ENDPOINTS)
    # Every endpoint, and a body on the 22 Phase 1 ones and the new ones that are not a GET.
    assert checked == 35 + 22 + len(PHASE2_ENDPOINTS) + new_writes
    assert api.calls == [], "nothing is written: no service method ran"


# --- probes: each way a request could be lax is reported, with the route and the field in the message ---


class LaxBody(BaseModel):
    name: str = Field(max_length=10)


class LaxButForbidding(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)
    name: str = Field(max_length=10)


class Opened(RequestBody):
    model_config = ConfigDict(extra="ignore")
    name: str = Field(max_length=10)


class Good(RequestBody):
    name: PlainText = Field(min_length=1, max_length=10)
    day: IsoDate | None = None
    ids: list[Identifier] = Field(default_factory=list, max_length=5)


class NestedLax(RequestBody):
    item: LaxBody


class ListOfLax(RequestBody):
    items: list[LaxBody] = Field(max_length=5)


class UnionWithLax(RequestBody):
    who: Good | LaxBody | None = None


class Unbounded(RequestBody):
    note: PlainText
    tags: list[Annotated[PlainText, Field(max_length=5)]]
    labels: list[PlainText] = Field(max_length=5)
    count: int = Field(ge=0)
    day: dt.date
    at: AwareDatetime


class FreeForm(RequestBody):
    extra: dict[str, str]
    anything: Any


class GoodQuery(QueryParams):
    day: IsoDate


class LaxQuery(BaseModel):
    day: IsoDate


class Typed(TypedDict):
    name: str


@dataclasses.dataclass
class Plain:
    name: str


def probe(
    method: str, endpoint: Any, *, path: str = "/probe", route_class: type[APIRoute] = StrictRoute
) -> list[str]:
    router = APIRouter(route_class=route_class)
    router.add_api_route(path, endpoint, methods=[method])
    app = FastAPI(openapi_url=None)
    app.include_router(router, prefix="/api/v1")
    return [message for messages in not_strict("probe", app).values() for message in messages]


def _endpoint(body: Any) -> Any:
    async def endpoint(body: Any) -> None: ...

    endpoint.__annotations__["body"] = body
    return endpoint


def test_probe_a_strict_route_passes() -> None:
    async def endpoint(item_id: uuid.UUID, body: Good, query: Annotated[GoodQuery, Query()]) -> None: ...

    async def without_input() -> None: ...

    assert probe("PUT", endpoint, path="/probe/{item_id}") == []
    assert probe("POST", without_input) == []
    assert probe("GET", without_input) == []


@pytest.mark.parametrize(
    ("body", "expected"),
    [
        (LaxBody, ["LaxBody does not inherit"]),
        (LaxButForbidding, ["LaxButForbidding does not inherit"]),
        (Opened, ["Opened turns extra='forbid' off"]),
        (NestedLax, ["NestedLax.item: LaxBody does not inherit"]),
        (ListOfLax, ["ListOfLax.items[]: LaxBody does not inherit"]),
        (UnionWithLax, ["UnionWithLax.who: LaxBody does not inherit"]),
        (Good | LaxBody, ["LaxBody does not inherit"]),
        (
            Unbounded,
            [
                "Unbounded.note: text without max_length",
                "Unbounded.tags: a list without max_length",
                "Unbounded.labels[]: text without max_length",
                "Unbounded.count: int without a lower and an upper bound",
                "Unbounded.day: date without a lower and an upper bound",
                "Unbounded.at: datetime without a lower and an upper bound",
            ],
        ),
        (FreeForm, ["FreeForm.extra: dict[str, str]", "FreeForm.anything: typing.Any"]),
        (dict[str, Any], ["dict[str, typing.Any] is not a RequestBody", "is not a strict request model"]),
        (Annotated[Typed, Body()], ["is not a RequestBody", "is not a strict request model"]),
        (Annotated[Plain, Body()], ["is not a RequestBody", "is not a strict request model"]),
        (Annotated[GoodQuery, Body()], ["is not a RequestBody"]),
    ],
)
def test_probe_a_lax_body_is_reported_with_the_route_and_the_field(body: Any, expected: list[str]) -> None:
    messages = probe("POST", _endpoint(body))
    assert len(messages) == len(expected), messages
    for message, part in zip(messages, expected, strict=True):
        assert message.startswith("probe POST /api/v1/probe body"), message
        assert part in message


def test_probe_lax_query_and_path_parameters_are_reported() -> None:
    async def lax_model(query: Annotated[LaxQuery, Query()]) -> None: ...

    async def loose(page: int = 1, q: Annotated[str, Query(max_length=10)] = "") -> None: ...

    async def through_a_dependency(_: Annotated[None, Depends(loose)]) -> None: ...

    async def text_path(name: Annotated[str, Path()]) -> None: ...

    one_model = "declare one QueryParams model"
    [not_one_model, lax] = probe("GET", lax_model)
    assert one_model in not_one_model
    assert "LaxQuery does not inherit" in lax
    for endpoint in (loose, through_a_dependency):
        [not_one_model, unbounded] = probe("GET", endpoint)
        assert one_model in not_one_model
        assert "query page: int without a lower and an upper bound" in unbounded
    [unbounded] = probe("GET", text_path, path="/probe/{name}")
    assert "path name: text without max_length" in unbounded


def test_probe_a_lax_route_of_a_mounted_app_is_reported_with_its_full_path() -> None:
    async def webhook(request: Request) -> None: ...

    mounted = FastAPI(openapi_url=None)
    mounted.add_api_route("/hook", webhook, methods=["POST"])
    app = FastAPI(openapi_url=None)
    app.mount("/api/other/v1", mounted)
    assert list(not_strict("probe", app)) == ["probe /api/other/v1/hook"]


def test_probe_a_route_outside_the_strict_rules_must_be_listed() -> None:
    async def webhook(request: Request) -> None: ...

    assert probe("POST", webhook, route_class=APIRoute) == [
        "probe /api/v1/probe: not a StrictRoute, so unknown input is ignored"
    ]
