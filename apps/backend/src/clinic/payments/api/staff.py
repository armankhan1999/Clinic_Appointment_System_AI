"""Staff endpoints of the payments context (E19-S01, S02, S04, S07, S08, S09; backend LLD 7.3
payment-gateways, payment-rules, payment-intents, refund-requests, reconciliation).

Every route names its permission, and the use case checks it again with the caller's branch reach, so another
branch's or tenant's record is 404. Tokens and webhook secrets never leave the service. Writes that start
something take an Idempotency-Key; writes to a record that has a version take If-Match.

The OAuth callback is a browser redirect: it never answers with a problem, only with a redirect to the
payments settings page carrying the outcome (`connected`, `failed` or `try_again`).
"""

import asyncio
import json
import unicodedata
import uuid
from collections.abc import AsyncIterator
from dataclasses import dataclass
from datetime import datetime
from typing import Annotated, Final, Literal

import structlog
from fastapi import APIRouter, Depends, Query, Request, Response
from fastapi.responses import RedirectResponse, StreamingResponse
from pydantic import Field, SecretStr, field_validator

from clinic.identity.api.deps import requires
from clinic.identity.app.access import StaffPrincipal
from clinic.identity.domain.permissions import Permission
from clinic.payments.app.gateway_accounts import GatewayAccountView
from clinic.payments.app.intents import IntentDetail, IntentFilter, IntentView
from clinic.payments.app.reconciliation import ItemFilter, ItemView, RunView
from clinic.payments.app.refunds import QuoteView, RefundFilter, RefundView
from clinic.payments.app.rules import DepartmentChange, PaymentRulesView, RulesChange
from clinic.payments.domain.reconciliation import Category
from clinic.payments.domain.rules import FallbackMode, RefundTier
from clinic.payments.infra.qr import qr_svg
from clinic.payments.wiring import PaymentServices
from clinic.shared.api.concurrency import ExpectedVersion, etag
from clinic.shared.api.endpoint import endpoint
from clinic.shared.api.idempotency import REPLAYED_HEADER, IdempotencyKeyHeader
from clinic.shared.api.pagination import CursorQuery
from clinic.shared.api.routing import StrictRoute
from clinic.shared.api.schemas import Identifier, QueryParams, RequestBody
from clinic.shared.observability import safe_exception_fields
from clinic.shared.tenancy import current_tenant, tenant_scope

log = structlog.get_logger(__name__)

router = APIRouter(tags=["payments"], route_class=StrictRoute)

FEATURE: Final = "F19"
SETTINGS_PAGE: Final = "/settings/payments"
REASON_CODE: Final = r"^[a-z0-9_]{1,40}$"
# A HIS receipt number as hospitals print them: letters, digits and / - _ . (payments CHECK: 1 to 100).
HIS_RECEIPT: Final = r"^[A-Za-z0-9][A-Za-z0-9/._-]{0,99}$"
# OAuth parameters as the gateway sends them: URL-safe text, bounded.
OAUTH_VALUE: Final = r"^[A-Za-z0-9._~-]{1,512}$"
# The counter's live status stream (E19-S05-T03): how often it looks, how often it says it is alive, and how
# long one stream lasts before the browser reconnects with its cookie (a lost permission stops it then).
STATUS_POLL_S: Final = 2.0
STATUS_PING_S: Final = 15.0
STATUS_STREAM_S: Final = 300.0
STATUS_EVENT: Final = "payment.status_changed"

GatewayManager = Annotated[StaffPrincipal, requires(Permission.PAYMENTS_GATEWAYS_MANAGE)]
RulesReader = Annotated[StaffPrincipal, requires(Permission.PAYMENTS_RULES_READ)]
RulesManager = Annotated[StaffPrincipal, requires(Permission.PAYMENTS_RULES_MANAGE)]
PaymentReader = Annotated[StaffPrincipal, requires(Permission.PAYMENTS_READ)]
Collector = Annotated[StaffPrincipal, requires(Permission.PAYMENTS_COLLECT)]
Cashier = Annotated[StaffPrincipal, requires(Permission.PAYMENTS_COUNTER)]
RefundReader = Annotated[StaffPrincipal, requires(Permission.REFUNDS_READ)]
RefundRequester = Annotated[StaffPrincipal, requires(Permission.REFUNDS_REQUEST)]
RefundApprover = Annotated[StaffPrincipal, requires(Permission.REFUNDS_APPROVE)]
Reconciler = Annotated[StaffPrincipal, requires(Permission.RECONCILIATION_MANAGE)]


def payment_services(request: Request) -> PaymentServices:
    services: PaymentServices = request.app.state.payments
    return services


Payments = Annotated[PaymentServices, Depends(payment_services)]


# --- gateway accounts -------------------------------------------------------------------------------------


@dataclass(frozen=True)
class ConnectOut:
    authorize_url: str


class CallbackParams(QueryParams):
    state: str | None = Field(default=None, max_length=512, pattern=OAUTH_VALUE)
    code: str | None = Field(default=None, max_length=512, pattern=OAUTH_VALUE)
    error: str | None = Field(default=None, max_length=200)
    error_description: str | None = Field(default=None, max_length=500)


@router.get("/payment-gateways")
@endpoint(auth="staff", entitlement=FEATURE, idempotency="none", rate_limit="R")
async def list_gateways(principal: GatewayManager, payments: Payments) -> list[GatewayAccountView]:
    return await payments.accounts.list(principal)


@router.post("/payment-gateways/razorpay/connect")
@endpoint(auth="staff", entitlement=FEATURE, idempotency="key", rate_limit="M")
async def connect_razorpay(
    key: IdempotencyKeyHeader, principal: GatewayManager, payments: Payments
) -> ConnectOut:
    started = await payments.accounts.connect(principal, key)
    return ConnectOut(started.authorize_url)


# A sign-in-like step (LLD 7.2 blank): the single-use OAuth state already makes a repeat a no-op `try_again`.
@router.get("/payment-gateways/razorpay/callback", response_class=RedirectResponse, status_code=303)
@endpoint(auth="staff", entitlement=FEATURE, idempotency="none", rate_limit="A")
async def razorpay_callback(
    query: Annotated[CallbackParams, Query()], principal: GatewayManager, payments: Payments
) -> RedirectResponse:
    code = None if query.error or query.code is None else SecretStr(query.code)
    outcome = await payments.accounts.callback(principal, query.state, code)
    return RedirectResponse(f"{SETTINGS_PAGE}?gateway={outcome}", status_code=303)


@router.post("/payment-gateways/{gateway_account_id}/disconnect")
@endpoint(auth="staff", entitlement=FEATURE, idempotency="state", rate_limit="M")
async def disconnect_gateway(
    gateway_account_id: uuid.UUID,
    version: ExpectedVersion,
    response: Response,
    principal: GatewayManager,
    payments: Payments,
) -> GatewayAccountView:
    view = await payments.accounts.disconnect(principal, gateway_account_id, version)
    response.headers["ETag"] = etag(view.version)
    return view


# --- payment rules ----------------------------------------------------------------------------------------


class TierIn(RequestBody):
    min_hours_before: int = Field(ge=0, le=24 * 365)
    percent: int = Field(ge=0, le=100)


class DepartmentRuleIn(RequestBody):
    branch_id: Identifier
    department_id: Identifier
    pay_to_confirm: bool
    hold_minutes: int | None = Field(default=None, ge=1, le=24 * 60)


class RulesIn(RequestBody):
    hold_minutes: int = Field(ge=1, le=24 * 60)
    refund_tiers: list[TierIn] = Field(max_length=10)
    fallback_mode: FallbackMode
    counter_qr_expiry_minutes: int = Field(ge=1, le=24 * 60)
    departments: list[DepartmentRuleIn] = Field(max_length=2000)


@router.get("/payment-rules")
@endpoint(auth="staff", entitlement=FEATURE, idempotency="none", rate_limit="R")
async def get_payment_rules(
    response: Response, principal: RulesReader, payments: Payments
) -> PaymentRulesView:
    view = await payments.rules.get(principal)
    response.headers["ETag"] = etag(view.version)
    return view


@router.put("/payment-rules")
@endpoint(auth="staff", entitlement=FEATURE, idempotency="natural", rate_limit="W")
async def replace_payment_rules(
    body: RulesIn, version: ExpectedVersion, response: Response, principal: RulesManager, payments: Payments
) -> PaymentRulesView:
    change = RulesChange(
        hold_minutes=body.hold_minutes,
        refund_tiers=tuple(RefundTier(each.min_hours_before, each.percent) for each in body.refund_tiers),
        fallback_mode=body.fallback_mode,
        counter_qr_expiry_minutes=body.counter_qr_expiry_minutes,
        departments=tuple(
            DepartmentChange(each.branch_id, each.department_id, each.pay_to_confirm, each.hold_minutes)
            for each in body.departments
        ),
    )
    view = await payments.rules.replace(principal, change, version)
    response.headers["ETag"] = etag(view.version)
    return view


# --- payment intents --------------------------------------------------------------------------------------


class IntentIn(RequestBody):
    appointment_id: Identifier


class IntentListParams(CursorQuery):
    status: Literal["open", "paid", "closed", "all"] = "open"


@dataclass(frozen=True)
class IntentPageOut:
    items: list[IntentView]
    next_cursor: str | None


@router.post("/payment-intents", status_code=201)
@endpoint(auth="staff", entitlement=FEATURE, idempotency="key", rate_limit="M")
async def create_intent(
    body: IntentIn, key: IdempotencyKeyHeader, response: Response, principal: Collector, payments: Payments
) -> IntentView:
    created = await payments.intents.create(principal, body.appointment_id, key)
    response.headers["ETag"] = etag(created.intent.version)
    if created.replayed:
        response.headers[REPLAYED_HEADER] = "true"
    return created.intent


@router.get("/payment-intents")
@endpoint(auth="staff", entitlement=FEATURE, idempotency="none", rate_limit="R")
async def list_intents(
    query: Annotated[IntentListParams, Query()], principal: PaymentReader, payments: Payments
) -> IntentPageOut:
    which: IntentFilter = query.status
    page = await payments.intents.list(principal, which, query.cursor, query.limit)
    return IntentPageOut(list(page.items), page.next_cursor)


@router.get("/payment-intents/{intent_id}")
@endpoint(auth="staff", entitlement=FEATURE, idempotency="none", rate_limit="R")
async def intent_detail(
    intent_id: uuid.UUID, response: Response, principal: PaymentReader, payments: Payments
) -> IntentDetail:
    detail = await payments.intents.detail(principal, intent_id)
    response.headers["ETag"] = etag(detail.intent.version)
    return detail


@router.get("/payment-intents/{intent_id}/events", response_class=StreamingResponse)
@endpoint(auth="staff", entitlement=FEATURE, idempotency="none", rate_limit="R", activity=False)
async def intent_events(
    intent_id: uuid.UUID, request: Request, principal: PaymentReader, payments: Payments
) -> StreamingResponse:
    """`event: payment.status_changed` with the intent's id and version whenever it changes (backend LLD 8.6);
    the counter then reads the intent through the REST API. Outside the caller's reach it is 404 before any
    stream starts. The counter polls every 5 s whenever the stream is down."""
    ctx = current_tenant()
    first = await payments.intents.version_of(principal, intent_id)

    async def stream() -> AsyncIterator[str]:
        yield "retry: 5000\n\n"
        loop = asyncio.get_running_loop()
        started = pinged = loop.time()
        seen: int | None = None
        current = first
        while loop.time() - started < STATUS_STREAM_S and not await request.is_disconnected():
            if current != seen:
                data = json.dumps({"intent_id": str(intent_id), "version": current})
                yield f"event: {STATUS_EVENT}\ndata: {data}\n\n"
                seen, pinged = current, loop.time()
            elif loop.time() - pinged >= STATUS_PING_S:
                yield ": ping\n\n"
                pinged = loop.time()
            await asyncio.sleep(STATUS_POLL_S)
            try:
                with tenant_scope(ctx):
                    current = await payments.intents.version_of(principal, intent_id)
            except Exception as exc:  # the browser reconnects; the counter polls meanwhile
                log.warning("payment_status_stream_failed", **safe_exception_fields(exc))
                return

    return StreamingResponse(
        stream(),
        media_type="text/event-stream",
        headers={"Cache-Control": "no-store", "X-Accel-Buffering": "no"},
    )


@router.post("/payment-intents/{intent_id}/links")
@endpoint(auth="staff", entitlement=FEATURE, idempotency="key", rate_limit="M")
async def send_intent_link(
    intent_id: uuid.UUID, key: IdempotencyKeyHeader, principal: Collector, payments: Payments
) -> IntentView:
    return await payments.intents.resend(principal, intent_id, key)


@router.post("/payment-intents/{intent_id}/cancel")
@endpoint(auth="staff", entitlement=FEATURE, idempotency="state", rate_limit="M")
async def cancel_intent(intent_id: uuid.UUID, principal: Collector, payments: Payments) -> IntentView:
    return await payments.intents.cancel(principal, intent_id)


# --- the counter ----------------------------------------------------------------------------------------


class CounterQrIn(RequestBody):
    appointment_id: Identifier


class ExternalIn(RequestBody):
    # Cash is recorded as `other`; the HIS receipt number is the proof (E19-S05-AC3).
    method: Literal["card", "other"]
    his_receipt_ref: str = Field(max_length=100, pattern=HIS_RECEIPT)


@dataclass(frozen=True)
class CounterQrOut:
    """`qr_svg`: the QR as an SVG document for an <img>, never the UPI string; None on a replay, whose QR was
    already shown (the gateway makes each QR once)."""

    intent: IntentView
    qr_svg: str | None
    closes_at: datetime
    replayed: bool


@router.post("/counter-qr", status_code=201)
@endpoint(auth="staff", entitlement=FEATURE, idempotency="key", rate_limit="M")
async def show_counter_qr(
    body: CounterQrIn, key: IdempotencyKeyHeader, response: Response, principal: Cashier, payments: Payments
) -> CounterQrOut:
    shown = await payments.intents.show_qr(principal, body.appointment_id, key)
    response.headers["ETag"] = etag(shown.intent.version)
    response.headers["Cache-Control"] = "no-store"
    if shown.replayed:
        response.headers[REPLAYED_HEADER] = "true"
    svg = None if shown.upi_payload is None else qr_svg(shown.upi_payload)
    return CounterQrOut(shown.intent, svg, shown.closes_at, shown.replayed)


@router.post("/payment-intents/{intent_id}/external")
@endpoint(auth="staff", entitlement=FEATURE, idempotency="key", rate_limit="M")
async def record_external_payment(
    intent_id: uuid.UUID, body: ExternalIn, key: IdempotencyKeyHeader, principal: Cashier, payments: Payments
) -> IntentView:
    return await payments.intents.record_external(
        principal, intent_id, body.his_receipt_ref, body.method, key
    )


# --- refunds ----------------------------------------------------------------------------------------------


class RefundIn(RequestBody):
    payment_id: Identifier
    reason_code: str = Field(max_length=40, pattern=REASON_CODE)
    # None: what the hospital's refund rule allows now.
    amount_paise: int | None = Field(default=None, ge=1, le=100_000_000_00)


class RejectIn(RequestBody):
    reason_code: str = Field(max_length=40, pattern=REASON_CODE)


class RefundListParams(CursorQuery):
    status: Literal["pending_approval", "open", "done", "all"] = "pending_approval"


@dataclass(frozen=True)
class RefundPageOut:
    items: list[RefundView]
    next_cursor: str | None


@router.get("/payments/{payment_id}/refund-quote")
@endpoint(auth="staff", entitlement=FEATURE, idempotency="none", rate_limit="R")
async def refund_quote(payment_id: uuid.UUID, principal: RefundRequester, payments: Payments) -> QuoteView:
    return await payments.refunds.quote(principal, payment_id)


@router.get("/refund-requests")
@endpoint(auth="staff", entitlement=FEATURE, idempotency="none", rate_limit="R")
async def list_refunds(
    query: Annotated[RefundListParams, Query()], principal: RefundReader, payments: Payments
) -> RefundPageOut:
    which: RefundFilter = query.status
    page = await payments.refunds.list(principal, which, query.cursor, query.limit)
    return RefundPageOut(list(page.items), page.next_cursor)


@router.post("/refund-requests", status_code=201)
@endpoint(auth="staff", entitlement=FEATURE, idempotency="key", rate_limit="M")
async def request_refund(
    body: RefundIn,
    key: IdempotencyKeyHeader,
    response: Response,
    principal: RefundRequester,
    payments: Payments,
) -> RefundView:
    asked = await payments.refunds.request(
        principal, body.payment_id, body.reason_code, body.amount_paise, key
    )
    response.headers["ETag"] = etag(asked.refund.version)
    if asked.replayed:
        response.headers[REPLAYED_HEADER] = "true"
    return asked.refund


@router.post("/refund-requests/{refund_id}/approve")
@endpoint(auth="staff", entitlement=FEATURE, idempotency="state", rate_limit="M")
async def approve_refund(
    refund_id: uuid.UUID,
    version: ExpectedVersion,
    response: Response,
    principal: RefundApprover,
    payments: Payments,
) -> RefundView:
    view = await payments.refunds.approve(principal, refund_id, version)
    response.headers["ETag"] = etag(view.version)
    return view


@router.post("/refund-requests/{refund_id}/reject")
@endpoint(auth="staff", entitlement=FEATURE, idempotency="state", rate_limit="W")
async def reject_refund(
    refund_id: uuid.UUID,
    body: RejectIn,
    version: ExpectedVersion,
    response: Response,
    principal: RefundApprover,
    payments: Payments,
) -> RefundView:
    view = await payments.refunds.reject(principal, refund_id, version, body.reason_code)
    response.headers["ETag"] = etag(view.version)
    return view


# --- reconciliation ---------------------------------------------------------------------------------------


@dataclass(frozen=True)
class RunPageOut:
    items: list[RunView]
    next_cursor: str | None


class ItemListParams(CursorQuery):
    status: Literal["open", "resolved", "all"] = "open"
    category: Category | None = None


@dataclass(frozen=True)
class ItemPageOut:
    items: list[ItemView]
    next_cursor: str | None


class ResolveIn(RequestBody):
    owner_staff_user_id: Identifier
    note: str = Field(min_length=1, max_length=2000)

    @field_validator("note")
    @classmethod
    def _visible(cls, value: str) -> str:
        """No control, format or other invisible characters: they hide text from the next reader."""
        text = value.strip()
        if not text or any(
            unicodedata.category(c) in ("Cc", "Cf", "Co", "Cn", "Cs") and c not in "\n\t" for c in text
        ):
            raise ValueError("note_not_plain_text")
        return text


@router.get("/reconciliation/runs")
@endpoint(auth="staff", entitlement=FEATURE, idempotency="none", rate_limit="R")
async def reconciliation_runs(
    query: Annotated[CursorQuery, Query()], principal: Reconciler, payments: Payments
) -> RunPageOut:
    page = await payments.reconciliation.runs(principal, query.cursor, query.limit)
    return RunPageOut(list(page.items), page.next_cursor)


@router.get("/reconciliation/runs/{run_id}/items")
@endpoint(auth="staff", entitlement=FEATURE, idempotency="none", rate_limit="R")
async def reconciliation_items(
    run_id: uuid.UUID, query: Annotated[ItemListParams, Query()], principal: Reconciler, payments: Payments
) -> ItemPageOut:
    which: ItemFilter = query.status
    page = await payments.reconciliation.items(
        principal, run_id, which, query.category, query.cursor, query.limit
    )
    return ItemPageOut(list(page.items), page.next_cursor)


@router.get("/reconciliation/runs/{run_id}/items.csv")
@endpoint(auth="staff", entitlement=FEATURE, idempotency="none", rate_limit="X")
async def export_reconciliation(run_id: uuid.UUID, principal: Reconciler, payments: Payments) -> Response:
    body = await payments.reconciliation.export_csv(principal, run_id)
    return Response(
        body,
        media_type="text/csv; charset=utf-8",
        headers={"Content-Disposition": f'attachment; filename="reconciliation-{run_id}.csv"'},
    )


@router.post("/reconciliation/items/{item_id}/resolve")
@endpoint(auth="staff", entitlement=FEATURE, idempotency="state", rate_limit="W")
async def resolve_reconciliation_item(
    item_id: uuid.UUID,
    body: ResolveIn,
    version: ExpectedVersion,
    response: Response,
    principal: Reconciler,
    payments: Payments,
) -> ItemView:
    view = await payments.reconciliation.resolve(
        principal, item_id, version, body.owner_staff_user_id, body.note
    )
    response.headers["ETag"] = etag(view.version)
    return view
