"""Refunds: by the hospital's rule, only to the original payment, with a finance manager for exceptions
(E19-S07-T01, T02; backend LLD 7.3 refund-requests, 10.9).

A request names the payment and a reason; there is no field for another account, UPI ID or card, so the
money can only go back the way it came (RBI PA Direction para 10(f)). The rule decides what is allowed: the
tenant's refund tiers against the time from cancellation (or now) to the slot's start, less what earlier
refunds of the payment already took. Asking for more than that waits as Pending approval for a finance
manager, who must not be the requester (`ck_refunds_two_person`), signs in again and approves the version
they read (If-Match). `needs_approval` is decided here once, from those inputs, and audited with them; the
database keeps it as inserted (`refunds_request_guard`).

The total of a payment's live refunds never exceeds the capture: checked here first, and by the database's
`refunds_total_guard`, which locks the payment, so two parallel requests are checked one after the other
(REFUND_EXCEEDS_CAPTURED). The Idempotency-Key makes a double click or a retry one request; the refund's own
id is the gateway's idempotency key, so a retried gateway call is one refund there too. A gateway call that
times out leaves the refund Pending; the poller asks again every 15 minutes for 24 hours, and the verified
refund webhook sets Processed. No assistant tool or voice route reaches this module.
"""

import uuid
from collections.abc import Callable
from dataclasses import dataclass
from datetime import datetime, timedelta
from functools import partial
from typing import Final, Literal

import structlog
from sqlalchemy import ColumnElement, func, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from clinic.db.models import Appointment, ClinicSettings
from clinic.identity.app.access import Place, Reach, StaffPrincipal
from clinic.identity.domain.permissions import Permission
from clinic.identity.infra.scoping import within
from clinic.payments.app.common import GatewayRunner, actor_of, require_fresh_sign_in
from clinic.payments.app.ports import GatewayCallFailed, GatewayRefund
from clinic.payments.domain.errors import PaymentUnavailable, RefundExceedsCaptured
from clinic.payments.domain.rules import RefundQuote, needs_approval, refund_quote, rules_of
from clinic.payments.domain.state_machine import payment_status_after_refunds
from clinic.payments.infra.models import Payment, PaymentEvent, PaymentGatewayAccount, PaymentIntent, Refund
from clinic.platform.app.entitlements import Entitlements
from clinic.services.availability import utc_now
from clinic.services.booking import constraint_name
from clinic.shared.api.idempotency import claim, complete
from clinic.shared.api.pagination import CursorPage, Cursors
from clinic.shared.db.unit_of_work import SessionSource, UnitOfWork
from clinic.shared.errors import (
    Conflict,
    FieldProblem,
    Forbidden,
    NotFound,
    PreconditionFailed,
    ValidationProblem,
)
from clinic.shared.ports import AuditEntry, AuditWriter
from clinic.shared.tenancy import TenantContext, current_tenant

log = structlog.get_logger(__name__)

FEATURE: Final = "F19"
REQUEST_SCOPE: Final = "POST /refund-requests"
LIVE: Final = ("requested", "approved", "processing", "processed")
REFUNDABLE: Final = ("captured", "partially_refunded")
POLL_FOR: Final = timedelta(hours=24)
TOTAL_GUARD: Final = "refunds_total_guard"
PAYMENT_GUARD: Final = "payments_refund_guard"

type RefundFilter = Literal["pending_approval", "open", "done", "all"]


@dataclass(frozen=True, slots=True)
class QuoteView:
    payment_id: uuid.UUID
    provider_payment_id: str
    captured_paise: int
    already_refunded_paise: int
    allowed_paise: int
    percent: int
    hours_before: float | None
    tier_min_hours: int | None


@dataclass(frozen=True, slots=True)
class RefundView:
    id: uuid.UUID
    payment_id: uuid.UUID
    provider_payment_id: str
    amount_paise: int
    rule: str
    reason_code: str
    status: str
    needs_approval: bool
    requested_by: uuid.UUID | None
    approved_by: uuid.UUID | None
    requested_by_you: bool
    provider_refund_id: str | None
    created_at: datetime
    processed_at: datetime | None
    version: int


@dataclass(frozen=True, slots=True)
class RefundAsked:
    refund: RefundView
    replayed: bool


class Refunds:
    def __init__(
        self,
        router: SessionSource,
        runner: GatewayRunner,
        entitlements: Entitlements,
        audit: AuditWriter,
        cursors: Cursors,
        *,
        step_up_max_age: timedelta,
        clock: Callable[[], datetime] = utc_now,
    ) -> None:
        self._router = router
        self._runner = runner
        self._entitlements = entitlements
        self._audit = audit
        self._cursors = cursors
        self._step_up_max_age = step_up_max_age
        self._clock = clock

    async def quote(self, principal: StaffPrincipal, payment_id: uuid.UUID) -> QuoteView:
        """What the rule allows now, for the refund dialog (E19-S07-AC1)."""
        await self._entitlements.require(FEATURE)
        reach = principal.access.authorize(Permission.REFUNDS_REQUEST)
        async with UnitOfWork(self._router, current_tenant()) as uow:
            payment, appointment = await _payment_within(uow.session, payment_id, reach)
            refunded = await _refunded(uow.session, payment.id)
            quote = await self._rule(uow.session, payment, appointment)
            return _quote_view(payment, refunded, quote)

    async def request(
        self,
        principal: StaffPrincipal,
        payment_id: uuid.UUID,
        reason_code: str,
        amount_paise: int | None,
        idempotency_key: str,
    ) -> RefundAsked:
        await self._entitlements.require(FEATURE)
        reach = principal.access.authorize(Permission.REFUNDS_REQUEST)
        ctx = current_tenant()
        actor = actor_of(principal)
        body = {"payment_id": payment_id, "reason_code": reason_code, "amount_paise": amount_paise}
        try:
            async with UnitOfWork(self._router, ctx) as uow:
                session = uow.session
                replay = await claim(
                    session, scope=f"{actor}:{REQUEST_SCOPE}", key=idempotency_key, actor=actor, body=body
                )
                if replay is not None and replay.resource_id is not None:
                    return RefundAsked(await _view(session, replay.resource_id, principal), replayed=True)
                payment, appointment = await _payment_within(session, payment_id, reach, lock=True)
                principal.access.authorize(
                    Permission.REFUNDS_REQUEST,
                    Place(appointment.branch_id, appointment.department_id) if appointment else None,
                )
                if payment.verified_via == "external" or payment.status not in REFUNDABLE:
                    raise Conflict(
                        "This payment cannot be refunded here. A payment taken on the hospital system is "
                        "refunded there.",
                        reason="not_refundable",
                    )
                refunded = await _refunded(session, payment.id)
                quote = await self._rule(session, payment, appointment)
                remaining = payment.amount_paise - refunded
                allowed = max(0, min(quote.allowed_paise - refunded, remaining))
                wanted = allowed if amount_paise is None else amount_paise
                if wanted <= 0:
                    raise ValidationProblem(
                        "The hospital's refund rule allows no refund now. Enter the amount to ask finance.",
                        [FieldProblem("/amount_paise", "amount_required", "Enter the amount to refund.")],
                    )
                if wanted > remaining:
                    raise RefundExceedsCaptured(
                        "This is more than is left to refund on this payment.", refundable_paise=remaining
                    )
                approval = needs_approval(wanted, _left(quote, allowed))
                refund = Refund(
                    id=uuid.uuid7(),
                    payment_id=payment.id,
                    amount_paise=wanted,
                    rule="staff_request",
                    reason_code=reason_code,
                    requested_by=principal.user_id,
                    needs_approval=approval,
                    status="requested",
                    idempotency_key=f"staff:{idempotency_key}",
                    created_by=principal.user_id,
                    updated_by=principal.user_id,
                )
                session.add(refund)
                await session.flush()
                self._audit.write(session, _requested(refund, payment, appointment, quote, refunded, allowed))
                await complete(
                    session,
                    scope=f"{actor}:{REQUEST_SCOPE}",
                    key=idempotency_key,
                    status=201,
                    resource_type="refund",
                    resource_id=refund.id,
                )
                refund_id = refund.id
        except IntegrityError as error:
            _raise_if_over(error)
            raise
        if not approval:
            await self.dispatch(ctx, refund_id)
        async with UnitOfWork(self._router, ctx) as uow:
            return RefundAsked(await _view(uow.session, refund_id, principal), replayed=False)

    async def approve(
        self, principal: StaffPrincipal, refund_id: uuid.UUID, expected_version: int
    ) -> RefundView:
        await self._entitlements.require(FEATURE)
        reach = principal.access.authorize(Permission.REFUNDS_APPROVE)
        ctx = current_tenant()
        async with UnitOfWork(self._router, ctx) as uow:
            await require_fresh_sign_in(
                uow, principal, self._step_up_max_age, "Please sign in again to approve a refund."
            )
            refund = await _refund_within(uow.session, refund_id, reach, lock=True)
            if refund.version != expected_version:
                raise PreconditionFailed("This refund changed meanwhile. Reload it and check it again.")
            if refund.requested_by == principal.user_id:
                raise Forbidden("You asked for this refund, so another finance manager must approve it.")
            if refund.status != "requested" or not refund.needs_approval:
                raise Conflict("This refund is not waiting for approval.", reason="not_pending_approval")
            refund.approved_by = principal.user_id
            refund.status = "approved"
            refund.updated_by = principal.user_id
            refund.version += 1
            await uow.session.flush()
            self._audit.write(uow.session, _decided(refund, "refund.approve", None))
        await self.dispatch(ctx, refund_id)
        async with UnitOfWork(self._router, ctx) as uow:
            return await _view(uow.session, refund_id, principal)

    async def reject(
        self, principal: StaffPrincipal, refund_id: uuid.UUID, expected_version: int, reason_code: str
    ) -> RefundView:
        await self._entitlements.require(FEATURE)
        reach = principal.access.authorize(Permission.REFUNDS_APPROVE)
        async with UnitOfWork(self._router, current_tenant()) as uow:
            refund = await _refund_within(uow.session, refund_id, reach, lock=True)
            if refund.version != expected_version:
                raise PreconditionFailed("This refund changed meanwhile. Reload it and check it again.")
            if refund.status != "requested" or not refund.needs_approval:
                raise Conflict("This refund is not waiting for approval.", reason="not_pending_approval")
            refund.status = "rejected"
            refund.updated_by = principal.user_id
            refund.version += 1
            await uow.session.flush()
            self._audit.write(uow.session, _decided(refund, "refund.reject", reason_code))
            return await _view(uow.session, refund.id, principal)

    async def list(
        self, principal: StaffPrincipal, which: RefundFilter, cursor: str | None, limit: int
    ) -> CursorPage[RefundView]:
        await self._entitlements.require(FEATURE)
        reach = principal.access.authorize(Permission.REFUNDS_READ)
        after = self._cursors.decode(cursor) if cursor else None
        async with UnitOfWork(self._router, current_tenant()) as uow:
            query = (
                select(Refund.id)
                .join(Payment, Payment.id == Refund.payment_id)
                .join(PaymentIntent, PaymentIntent.id == Payment.payment_intent_id)
                .outerjoin(Appointment, Appointment.id == PaymentIntent.appointment_id)
                .where(_reached(reach))
                .order_by(Refund.id.desc())
                .limit(limit + 1)
            )
            if which == "pending_approval":
                query = query.where(Refund.status == "requested", Refund.needs_approval)
            elif which == "open":
                query = query.where(Refund.status.in_(("requested", "approved", "processing")))
            elif which == "done":
                query = query.where(Refund.status.in_(("processed", "failed", "rejected")))
            if after is not None:
                query = query.where(Refund.id < after)
            ids = list(await uow.session.scalars(query))
            items = [await _view(uow.session, each, principal) for each in ids]
            return self._cursors.page(items, limit, ids)

    # --- the gateway -----------------------------------------------------------------------------------

    async def dispatch(self, ctx: TenantContext, refund_id: uuid.UUID) -> None:
        """Ask the gateway for the refund: to the original payment, keyed by the refund's id. A timeout leaves
        it Pending for the poller; a refusal fails it."""
        async with UnitOfWork(self._router, ctx) as uow:
            refund = await uow.session.get(Refund, refund_id)
            if refund is None or not _dispatchable(refund):
                return
            payment = await uow.session.get(Payment, refund.payment_id)
            account = (
                await uow.session.get(PaymentGatewayAccount, payment.gateway_account_id) if payment else None
            )
            if payment is None or account is None or account.access_token_ct is None:
                log.warning("refund_not_dispatched", refund_id=str(refund_id), reason="gateway_not_connected")
                return
            call = await self._runner.call_for(uow, account)
            payment_ref, amount, account_id = payment.provider_payment_id, refund.amount_paise, account.id
        outcome: GatewayRefund | None = None
        failed = False
        try:
            outcome = await self._runner.run(
                ctx.tenant_id,
                account_id,
                "refund",
                partial(
                    self._runner.gateway.refund, call, payment_ref, amount, idempotency_key=str(refund_id)
                ),
            )
        except GatewayCallFailed as error:
            failed = error.rejected
        except PaymentUnavailable:
            failed = False  # the breaker is open: no call was made; the poller sends it again
        async with UnitOfWork(self._router, ctx) as uow:
            refund = await uow.session.scalar(select(Refund).where(Refund.id == refund_id).with_for_update())
            if refund is None or not _dispatchable(refund):
                return
            if failed:
                await settle_refund(uow, refund, "failed", None, self._audit, source="api_response")
            elif outcome is not None and outcome.state != "pending":
                await settle_refund(
                    uow, refund, outcome.state, outcome.provider_refund_id, self._audit, source="api_response"
                )
            else:
                refund.status = "processing"
                if outcome is not None:
                    refund.provider_refund_id = outcome.provider_refund_id
                refund.version += 1
                await uow.session.flush()

    async def poll(self, uow: UnitOfWork, now: datetime) -> tuple[uuid.UUID, ...]:
        """For `payments.poll_pending`: the refunds to send again (never sent, or sent without an answer), and
        each Pending one with a gateway id asked once more, for 24 hours after it was requested."""
        session = uow.session
        rows = list(
            await session.scalars(
                select(Refund).where(
                    Refund.status.in_(("requested", "approved", "processing")),
                    Refund.created_at >= now - POLL_FOR,
                )
            )
        )
        resend: list[uuid.UUID] = []
        for refund in rows:
            if _dispatchable(refund):
                resend.append(refund.id)
                continue
            if refund.status != "processing" or refund.provider_refund_id is None:
                continue
            payment = await session.get(Payment, refund.payment_id)
            account = (
                await session.get(PaymentGatewayAccount, payment.gateway_account_id) if payment else None
            )
            if account is None or account.access_token_ct is None:
                continue
            call = await self._runner.call_for(uow, account)
            try:
                found = await self._runner.run(
                    uow.context.tenant_id,
                    account.id,
                    "fetch_refund",
                    partial(self._runner.gateway.fetch_refund, call, refund.provider_refund_id),
                )
            except GatewayCallFailed, PaymentUnavailable:
                continue
            if found.state != "pending":
                await settle_refund(
                    uow, refund, found.state, found.provider_refund_id, self._audit, source="reconciliation"
                )
        return tuple(resend)

    async def _rule(
        self, session: AsyncSession, payment: Payment, appointment: Appointment | None
    ) -> RefundQuote:
        doc = await session.scalar(select(ClinicSettings.settings_doc))
        tiers = rules_of(doc or {}).refund_tiers
        reference = (appointment.cancelled_at if appointment else None) or self._clock()
        start = appointment.start_time if appointment else None
        return refund_quote(tiers, payment.amount_paise, start, reference)


def _left(quote: RefundQuote, allowed: int) -> RefundQuote:
    return RefundQuote(allowed, quote.percent, quote.hours_before, quote.tier)


def _dispatchable(refund: Refund) -> bool:
    """Ready for the gateway: approved, inside the rule, or sent before without an answer."""
    if refund.status == "approved":
        return True
    if refund.status == "requested":
        return not refund.needs_approval
    return refund.status == "processing" and refund.provider_refund_id is None


async def settle_refund(
    uow: UnitOfWork,
    refund: Refund,
    state: Literal["processed", "failed"],
    provider_refund_id: str | None,
    audit: AuditWriter,
    *,
    source: Literal["webhook", "reconciliation", "api_response"],
    provider_event_id: str | None = None,
) -> None:
    """The gateway's final word on a refund; the payment's and the intent's status follow it."""
    session = uow.session
    old = refund.status
    if old in ("processed", "failed", "rejected"):
        return
    refund.status = state
    if provider_refund_id is not None and refund.provider_refund_id is None:
        refund.provider_refund_id = provider_refund_id
    now = await session.scalar(select(func.now()))
    if state == "processed":
        refund.processed_at = now
    refund.version += 1
    await session.flush()
    payment = await session.scalar(select(Payment).where(Payment.id == refund.payment_id).with_for_update())
    if payment is not None and state == "processed":
        done = await session.scalar(
            select(func.coalesce(func.sum(Refund.amount_paise), 0)).where(
                Refund.payment_id == payment.id, Refund.status == "processed"
            )
        )
        payment.status = payment_status_after_refunds(payment.amount_paise, int(done or 0))
        payment.version += 1
        intent = await session.get(PaymentIntent, payment.payment_intent_id)
        if intent is not None and intent.status in ("paid", "partially_refunded"):
            intent.status = "refunded" if payment.status == "refunded" else "partially_refunded"
            intent.version += 1
        await session.flush()
    session.add(
        PaymentEvent(
            refund_id=refund.id,
            payment_id=refund.payment_id,
            source=source,
            provider_event_id=provider_event_id,
            event_type=f"refund.{state}",
            old_status=old,
            new_status=state,
            amount_paise=refund.amount_paise,
            occurred_at=now,
        )
    )
    audit.write(
        session,
        AuditEntry(
            action="refund.processed" if state == "processed" else "refund.failed",
            entity_type="refund",
            entity_id=str(refund.id),
            args={
                "refund_id": str(refund.id),
                "payment_id": str(refund.payment_id),
                "amount_paise": refund.amount_paise,
                "provider_refund_id": refund.provider_refund_id,
                "source": source,
            },
        ),
    )


def _reached(reach: Reach) -> ColumnElement[bool]:
    return within(reach, branch=Appointment.branch_id, department=Appointment.department_id)


async def _payment_within(
    session: AsyncSession, payment_id: uuid.UUID, reach: Reach, *, lock: bool = False
) -> tuple[Payment, Appointment | None]:
    query = (
        select(Payment, Appointment)
        .join(PaymentIntent, PaymentIntent.id == Payment.payment_intent_id)
        .outerjoin(Appointment, Appointment.id == PaymentIntent.appointment_id)
        .where(Payment.id == payment_id, _reached(reach))
    )
    found = (await session.execute(query.with_for_update(of=Payment) if lock else query)).first()
    if found is None:
        raise NotFound("Payment not found.")
    return found[0], found[1]


async def _refund_within(
    session: AsyncSession, refund_id: uuid.UUID, reach: Reach, *, lock: bool = False
) -> Refund:
    query = (
        select(Refund)
        .join(Payment, Payment.id == Refund.payment_id)
        .join(PaymentIntent, PaymentIntent.id == Payment.payment_intent_id)
        .outerjoin(Appointment, Appointment.id == PaymentIntent.appointment_id)
        .where(Refund.id == refund_id, _reached(reach))
    )
    found = await session.scalar(query.with_for_update(of=Refund) if lock else query)
    if found is None:
        raise NotFound("Refund not found.")
    return found


async def _refunded(session: AsyncSession, payment_id: uuid.UUID) -> int:
    total = await session.scalar(
        select(func.coalesce(func.sum(Refund.amount_paise), 0)).where(
            Refund.payment_id == payment_id, Refund.status.in_(LIVE)
        )
    )
    return int(total or 0)


async def _view(session: AsyncSession, refund_id: uuid.UUID, principal: StaffPrincipal) -> RefundView:
    found = (
        await session.execute(
            select(Refund, Payment.provider_payment_id)
            .join(Payment, Payment.id == Refund.payment_id)
            .where(Refund.id == refund_id)
            .execution_options(populate_existing=True)
        )
    ).first()
    if found is None:
        raise NotFound("Refund not found.")
    refund, payment_ref = found
    return RefundView(
        id=refund.id,
        payment_id=refund.payment_id,
        provider_payment_id=payment_ref,
        amount_paise=refund.amount_paise,
        rule=refund.rule,
        reason_code=refund.reason_code,
        status=refund.status,
        needs_approval=refund.needs_approval,
        requested_by=refund.requested_by,
        approved_by=refund.approved_by,
        requested_by_you=refund.requested_by == principal.user_id,
        provider_refund_id=refund.provider_refund_id,
        created_at=refund.created_at,
        processed_at=refund.processed_at,
        version=refund.version,
    )


def _quote_view(payment: Payment, refunded: int, quote: RefundQuote) -> QuoteView:
    remaining = payment.amount_paise - refunded
    return QuoteView(
        payment_id=payment.id,
        provider_payment_id=payment.provider_payment_id,
        captured_paise=payment.amount_paise,
        already_refunded_paise=refunded,
        allowed_paise=max(0, min(quote.allowed_paise - refunded, remaining)),
        percent=quote.percent,
        hours_before=None if quote.hours_before is None else round(quote.hours_before, 2),
        tier_min_hours=quote.tier.min_hours_before if quote.tier else None,
    )


def _requested(
    refund: Refund,
    payment: Payment,
    appointment: Appointment | None,
    quote: RefundQuote,
    refunded: int,
    allowed: int,
) -> AuditEntry:
    """`refund.request` with every input of the approval decision (E19-S07-AC5)."""
    return AuditEntry(
        action="refund.request",
        entity_type="refund",
        entity_id=str(refund.id),
        patient_id=appointment.patient_id if appointment else None,
        branch_id=appointment.branch_id if appointment else None,
        args={
            "refund_id": str(refund.id),
            "payment_id": str(payment.id),
            "provider_payment_id": payment.provider_payment_id,
            "amount_paise": refund.amount_paise,
            "captured_paise": payment.amount_paise,
            "already_refunded_paise": refunded,
            "rule_allowed_paise": allowed,
            "rule_percent": quote.percent,
            "rule_tier_min_hours": quote.tier.min_hours_before if quote.tier else None,
            "hours_before_slot": None if quote.hours_before is None else round(quote.hours_before, 2),
            "cancelled": bool(appointment and appointment.cancelled_at),
            "needs_approval": refund.needs_approval,
            "reason_code": refund.reason_code,
        },
    )


def _decided(refund: Refund, action: str, reason_code: str | None) -> AuditEntry:
    return AuditEntry(
        action=action,
        entity_type="refund",
        entity_id=str(refund.id),
        args={
            "refund_id": str(refund.id),
            "amount_paise": refund.amount_paise,
            "requested_by": str(refund.requested_by) if refund.requested_by else None,
            "reason_code": reason_code,
        },
    )


def _raise_if_over(error: IntegrityError) -> None:
    if constraint_name(error) in (TOTAL_GUARD, PAYMENT_GUARD):
        raise RefundExceedsCaptured("This is more than is left to refund on this payment.") from error


async def auto_refund(
    uow: UnitOfWork,
    payment: Payment,
    rule: Literal["auto_late_payment", "auto_doctor_no_show"],
    audit: AuditWriter,
) -> Refund:
    """A full refund the rules start themselves (a late payment for a slot taken meanwhile): no requester, no
    approval, keyed by the payment so a replay starts no second one. The poller sends it to the gateway."""
    session = uow.session
    key = f"{rule}:{payment.id}"
    found = await session.scalar(select(Refund).where(Refund.idempotency_key == key))
    if found is not None:
        return found
    refund = Refund(
        id=uuid.uuid7(),
        payment_id=payment.id,
        amount_paise=payment.amount_paise,
        rule=rule,
        reason_code=rule,
        needs_approval=False,
        status="requested",
        idempotency_key=key,
    )
    session.add(refund)
    await session.flush()
    audit.write(
        session,
        AuditEntry(
            action="refund.request",
            entity_type="refund",
            entity_id=str(refund.id),
            args={
                "refund_id": str(refund.id),
                "payment_id": str(payment.id),
                "amount_paise": refund.amount_paise,
                "rule": rule,
                "needs_approval": False,
            },
        ),
    )
    return refund
