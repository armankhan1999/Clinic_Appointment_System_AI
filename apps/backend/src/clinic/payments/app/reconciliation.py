"""Daily reconciliation (E19-S08-T03; backend LLD 7.3 reconciliation, 8.5 `payments.reconcile`).

`payments.reconcile` runs every hour. From 06:00 in the hospital's zone it reconciles the previous local day
for each connected gateway account whose adapter has a settlement report: the day's payments, refunds and
settlement batches are read with that account's own token (tenant A's run never sees tenant B's credentials or
rows), outside any transaction, and matched against our records by `payments.domain.reconciliation`. One run
row per account and day (`uq_reconciliation_runs_day`) holds the outcome. When the report cannot be read the
run is `failed` and tried again at the next hourly run, six times; after that it is `not_reconciled` and
`payments_reconciliation_not_reconciled` is logged at error, the line SlotSense operations alert on, while the
finance managers are mailed (`payments.app.finance_notice`) and see the day as Not reconciled. A gateway
without a report waits for its settlement file (E19-S08-T09).

The finance manager works each gap to closure: an owner and a note close it (`recon.resolve`, If-Match). An
open gap older than two working days (Monday to Friday, less the hospital-wide holidays) is shown as aged. The
CSV export lists every item of a run; a cell that a spreadsheet would read as a formula is prefixed with `'`.
"""

import csv
import io
import uuid
from collections.abc import Callable, Sequence
from dataclasses import dataclass
from datetime import UTC, date, datetime, time, timedelta
from typing import Final, Literal
from zoneinfo import ZoneInfo

import structlog
from sqlalchemy import ColumnElement, and_, exists, func, or_, select
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.ext.asyncio import AsyncSession

from clinic.db.models import Appointment, ClinicSettings, StaffUser
from clinic.identity.app.access import Reach, StaffPrincipal
from clinic.identity.domain.permissions import Permission
from clinic.identity.infra.scoping import within
from clinic.org.infra.models import Branch, Holiday
from clinic.payments.app.common import GatewayRunner, actor_of
from clinic.payments.app.finance_notice import FinanceNotice, PendingNotice
from clinic.payments.app.ports import GatewayCallFailed, SettlementLine
from clinic.payments.domain.errors import PaymentUnavailable
from clinic.payments.domain.reconciliation import (
    CATEGORIES,
    Category,
    Gap,
    KnownIntent,
    Line,
    Recorded,
    RecordedRefund,
    find_gaps,
)
from clinic.payments.infra.models import (
    Payment,
    PaymentGatewayAccount,
    PaymentIntent,
    PaymentReceipt,
    ReconciliationItem,
    ReconciliationRun,
    Refund,
    Settlement,
)
from clinic.platform.app.entitlements import Entitlements
from clinic.services.availability import utc_now
from clinic.shared.api.pagination import CursorPage, Cursors
from clinic.shared.db.unit_of_work import SessionSource, UnitOfWork
from clinic.shared.errors import Conflict, FieldProblem, NotFound, PreconditionFailed, ValidationProblem
from clinic.shared.ports import AuditEntry, AuditWriter
from clinic.shared.tenancy import TenantContext, current_tenant

log = structlog.get_logger(__name__)

FEATURE: Final = "F19"
STARTS_AT: Final = time(6, 0)
RETRIES: Final = 6  # after the first attempt, one an hour
RETRY_AFTER: Final = timedelta(
    minutes=55
)  # an hourly run never finds the last attempt just under an hour old
AGED_AFTER_WORKING_DAYS: Final = 2
VISIT_GONE: Final = ("cancelled", "hold_expired")
DONE: Final = ("completed", "not_reconciled")
FORMULA_START: Final = ("=", "+", "-", "@", "\t", "\r")

type ItemFilter = Literal["open", "resolved", "all"]


@dataclass(frozen=True, slots=True)
class RunView:
    id: uuid.UUID
    gateway_account_id: uuid.UUID
    business_date: date
    status: str
    attempts: int
    started_at: datetime
    finished_at: datetime | None
    counts: dict[str, int]
    open_items: int


@dataclass(frozen=True, slots=True)
class ItemView:
    id: uuid.UUID
    run_id: uuid.UUID
    business_date: date
    category: str
    provider_payment_id: str | None
    expected_paise: int | None
    actual_paise: int | None
    payment_intent_id: uuid.UUID | None
    appointment_id: uuid.UUID | None
    status: str
    owner_staff_user_id: uuid.UUID | None
    resolution_note: str | None
    resolved_at: datetime | None
    created_at: datetime
    aged: bool
    version: int


class Reconciliation:
    def __init__(
        self,
        router: SessionSource,
        runner: GatewayRunner,
        entitlements: Entitlements,
        audit: AuditWriter,
        runs: Cursors,
        items: Cursors,
        *,
        notice: FinanceNotice | None = None,
        clock: Callable[[], datetime] = utc_now,
    ) -> None:
        self._router = router
        self._notice = notice
        self._runner = runner
        self._entitlements = entitlements
        self._audit = audit
        self._runs = runs
        self._items = items
        self._clock = clock

    # --- the job --------------------------------------------------------------------------------------------

    async def run_due(self, uow: UnitOfWork, now: datetime) -> int:
        """`payments.reconcile`: how many runs ended (reconciled or not) at this hourly run."""
        if not self._runner.gateway.capabilities().settlement_report:
            return 0  # its days wait for the settlement file (E19-S08-T09)
        ctx = uow.context
        async with UnitOfWork(self._router, ctx) as own:
            zone = ZoneInfo(await own.session.scalar(select(ClinicSettings.timezone)) or "Asia/Kolkata")
            local = now.astimezone(zone)
            if local.time() < STARTS_AT:
                return 0
            day = local.date() - timedelta(days=1)
            accounts = list(
                await own.session.scalars(
                    select(PaymentGatewayAccount.id).where(
                        PaymentGatewayAccount.status == "active",
                        PaymentGatewayAccount.access_token_ct.is_not(None),
                    )
                )
            )
        ended = 0
        for account_id in accounts:
            ended += await self._reconcile(ctx, account_id, day, now)
        return ended

    async def _reconcile(self, ctx: TenantContext, account_id: uuid.UUID, day: date, now: datetime) -> int:
        async with UnitOfWork(self._router, ctx) as uow:
            run = await _run_for(uow.session, account_id, day)
            if run.status in DONE or (run.attempts > 0 and run.started_at > now - RETRY_AFTER):
                return 0
            account = await uow.session.get(PaymentGatewayAccount, account_id)
            if account is None:
                return 0
            call = await self._runner.call_for(uow, account)
            run.status, run.started_at = "running", now  # the latest attempt
        try:
            lines = await self._runner.run(
                ctx.tenant_id,
                account_id,
                "settlements",
                lambda: self._runner.gateway.settlements(call, day),
            )
        except GatewayCallFailed, PaymentUnavailable:
            return await self._failed(ctx, account_id, day, now)
        async with UnitOfWork(self._router, ctx) as uow:
            run = await _run_for(uow.session, account_id, day)
            if run.status in DONE:
                return 0  # another worker finished it meanwhile
            zone = ZoneInfo(await uow.session.scalar(select(ClinicSettings.timezone)) or "Asia/Kolkata")
            gaps = await self._match(uow.session, account_id, day, zone, lines, lists_captures=True)
            await _store_settlements(uow.session, account_id, lines)
            await _write_items(uow.session, run, gaps)
            run.status = "completed"
            run.attempts += 1
            run.finished_at = now
            run.counts_doc = {"lines": len(lines), **_counts(gaps)}
            run.version += 1
            await uow.session.flush()
            self._audit.write(uow.session, _run_audit("recon.run", run))
        return 1

    async def _failed(self, ctx: TenantContext, account_id: uuid.UUID, day: date, now: datetime) -> int:
        pending: PendingNotice | None = None
        async with UnitOfWork(self._router, ctx) as uow:
            run = await _run_for(uow.session, account_id, day)
            if run.status in DONE:
                return 0
            run.attempts += 1
            run.version += 1
            if run.attempts <= RETRIES:
                run.status = "failed"
                log.warning(
                    "payments_reconciliation_report_unavailable",
                    gateway_account_id=str(account_id),
                    attempts=run.attempts,
                )
                return 0
            run.status = "not_reconciled"
            run.finished_at = now
            await uow.session.flush()
            self._audit.write(uow.session, _run_audit("recon.not_reconciled", run))
            log.error(
                "payments_reconciliation_not_reconciled",
                gateway_account_id=str(account_id),
                business_date=day.isoformat(),
                attempts=run.attempts,
            )
            if self._notice is not None:
                branch_id = await uow.session.scalar(
                    select(PaymentGatewayAccount.branch_id).where(PaymentGatewayAccount.id == account_id)
                )
                pending = await self._notice.not_reconciled(uow.session, branch_id, day, run.attempts)
        if self._notice is not None and pending is not None:
            await self._notice.send(pending)  # after the commit: the mail is a notice, the run row the record
        return 1

    async def _match(
        self,
        session: AsyncSession,
        account_id: uuid.UUID,
        day: date,
        zone: ZoneInfo,
        lines: Sequence[SettlementLine],
        *,
        lists_captures: bool,
    ) -> list[Gap]:
        start = datetime.combine(day, time.min, tzinfo=zone)
        end = start + timedelta(days=1)
        refs = {line.provider_ref for line in lines if line.kind == "payment"}
        refunded = (
            select(func.coalesce(func.sum(Refund.amount_paise), 0))
            .where(Refund.payment_id == Payment.id, Refund.status == "processed")
            .scalar_subquery()
        )
        his_branch = or_(Branch.slot_master == "his", Branch.price_master == "his")
        posted = exists().where(
            PaymentReceipt.payment_id == Payment.id, PaymentReceipt.his_post_status == "posted"
        )
        rows = (
            await session.execute(
                select(
                    Payment.id,
                    Payment.payment_intent_id,
                    Payment.provider_payment_id,
                    Payment.amount_paise,
                    refunded.label("refunded"),
                    PaymentIntent.appointment_id,
                    Appointment.status,
                    and_(his_branch, Payment.his_receipt_ref.is_(None), ~posted).label("receipt_missing"),
                    and_(Payment.captured_at >= start, Payment.captured_at < end).label("that_day"),
                )
                .join(PaymentIntent, PaymentIntent.id == Payment.payment_intent_id)
                .outerjoin(Appointment, Appointment.id == PaymentIntent.appointment_id)
                .outerjoin(Branch, Branch.id == Appointment.branch_id)
                .where(
                    Payment.gateway_account_id == account_id,
                    Payment.verified_via != "external",
                    or_(
                        Payment.provider_payment_id.in_(refs),
                        and_(
                            Payment.captured_at >= start,
                            Payment.captured_at < end,
                            Payment.status != "failed",
                        ),
                    ),
                )
            )
        ).all()
        recorded = [
            Recorded(
                payment_id=row[0],
                intent_id=row[1],
                provider_ref=row[2],
                amount_paise=row[3],
                refunded_paise=int(row[4]),
                appointment_id=row[5],
                visit_kept=row[6] not in VISIT_GONE,
                receipt_missing=bool(row[7]),
                captured_that_day=bool(row[8]),
            )
            for row in rows
        ]
        refund_refs = {line.provider_ref for line in lines if line.kind == "refund"}
        refund_rows = (
            await session.execute(
                select(
                    Refund.id,
                    Refund.payment_id,
                    Refund.provider_refund_id,
                    Refund.amount_paise,
                    and_(
                        Refund.status == "processed", Refund.updated_at >= start, Refund.updated_at < end
                    ).label("that_day"),
                )
                .join(Payment, Payment.id == Refund.payment_id)
                .where(
                    Payment.gateway_account_id == account_id,
                    or_(
                        Refund.provider_refund_id.in_(refund_refs),
                        and_(
                            Refund.status == "processed", Refund.updated_at >= start, Refund.updated_at < end
                        ),
                    ),
                )
            )
        ).all()
        refunds = [RecordedRefund(row[0], row[1], row[2], row[3], bool(row[4])) for row in refund_rows]
        named = {_reference(line.reference) for line in lines if line.kind == "payment"} - {None}
        intents = {
            row[0]: KnownIntent(row[0], row[1], row[2])
            for row in (
                await session.execute(
                    select(PaymentIntent.id, PaymentIntent.appointment_id, PaymentIntent.amount_paise).where(
                        PaymentIntent.id.in_(named), PaymentIntent.gateway_account_id == account_id
                    )
                )
            ).all()
        }
        return find_gaps(
            [_line(line) for line in lines], recorded, refunds, intents, lists_captures=lists_captures
        )

    # --- the finance manager's screens ---------------------------------------------------------------------

    async def runs(self, principal: StaffPrincipal, cursor: str | None, limit: int) -> CursorPage[RunView]:
        await self._entitlements.require(FEATURE)
        reach = principal.access.authorize(Permission.RECONCILIATION_MANAGE)
        after = self._runs.decode(cursor) if cursor else None
        async with UnitOfWork(self._router, current_tenant()) as uow:
            query = (
                select(ReconciliationRun)
                .join(PaymentGatewayAccount, PaymentGatewayAccount.id == ReconciliationRun.gateway_account_id)
                .where(_account_reached(reach))
                .order_by(ReconciliationRun.id.desc())
                .limit(limit + 1)
            )
            if after is not None:
                query = query.where(ReconciliationRun.id < after)
            rows = list(await uow.session.scalars(query))
            open_counts = dict(
                (
                    await uow.session.execute(
                        select(ReconciliationItem.reconciliation_run_id, func.count())
                        .where(
                            ReconciliationItem.reconciliation_run_id.in_([row.id for row in rows]),
                            ReconciliationItem.status != "resolved",
                        )
                        .group_by(ReconciliationItem.reconciliation_run_id)
                    )
                ).all()
            )
            views = [_run_view(row, open_counts.get(row.id, 0)) for row in rows]
            return self._runs.page(views, limit, [row.id for row in rows])

    async def items(
        self,
        principal: StaffPrincipal,
        run_id: uuid.UUID,
        which: ItemFilter,
        category: Category | None,
        cursor: str | None,
        limit: int,
    ) -> CursorPage[ItemView]:
        await self._entitlements.require(FEATURE)
        reach = principal.access.authorize(Permission.RECONCILIATION_MANAGE)
        after = self._items.decode(cursor) if cursor else None
        async with UnitOfWork(self._router, current_tenant()) as uow:
            run = await _run_within(uow.session, run_id, reach)
            query = (
                select(ReconciliationItem)
                .where(ReconciliationItem.reconciliation_run_id == run.id)
                .order_by(ReconciliationItem.id.desc())
                .limit(limit + 1)
            )
            if which == "open":
                query = query.where(ReconciliationItem.status != "resolved")
            elif which == "resolved":
                query = query.where(ReconciliationItem.status == "resolved")
            if category is not None:
                query = query.where(ReconciliationItem.category == category)
            if after is not None:
                query = query.where(ReconciliationItem.id < after)
            rows = list(await uow.session.scalars(query))
            aged_before = await self._aged_before(uow.session)
            views = [_item_view(row, run.business_date, aged_before) for row in rows]
            return self._items.page(views, limit, [row.id for row in rows])

    async def resolve(
        self,
        principal: StaffPrincipal,
        item_id: uuid.UUID,
        expected_version: int,
        owner_staff_user_id: uuid.UUID,
        note: str,
    ) -> ItemView:
        await self._entitlements.require(FEATURE)
        reach = principal.access.authorize(Permission.RECONCILIATION_MANAGE)
        async with UnitOfWork(self._router, current_tenant()) as uow:
            session = uow.session
            row = await session.scalar(
                select(ReconciliationItem)
                .join(ReconciliationRun, ReconciliationRun.id == ReconciliationItem.reconciliation_run_id)
                .join(PaymentGatewayAccount, PaymentGatewayAccount.id == ReconciliationRun.gateway_account_id)
                .where(ReconciliationItem.id == item_id, _account_reached(reach))
                .with_for_update(of=ReconciliationItem)
            )
            if row is None:
                raise NotFound("Reconciliation item not found.")
            if row.version != expected_version:
                raise PreconditionFailed("This gap changed meanwhile. Reload it and check it again.")
            if row.status == "resolved":
                raise Conflict("This gap is already resolved.", reason="already_resolved")
            owner = await session.scalar(
                select(StaffUser.id).where(StaffUser.id == owner_staff_user_id, StaffUser.active)
            )
            if owner is None:
                raise ValidationProblem(
                    "Choose an active staff member as the owner.",
                    [
                        FieldProblem(
                            "/owner_staff_user_id", "unknown_staff_member", "No such active staff member."
                        )
                    ],
                )
            row.owner_staff_user_id = owner
            row.resolution_note = note
            row.status = "resolved"
            row.resolved_at = self._clock()
            row.updated_by = principal.user_id
            row.version += 1
            await session.flush()
            self._audit.write(
                session,
                AuditEntry(
                    action="recon.resolve",
                    entity_type="reconciliation_item",
                    entity_id=str(row.id),
                    args={
                        "item_id": str(row.id),
                        "category": row.category,
                        "owner_staff_user_id": str(owner),
                        "note_chars": len(note),  # the text stays in resolution_note, not the audit trail
                        "actor": actor_of(principal),
                    },
                ),
            )
            day = await session.scalar(
                select(ReconciliationRun.business_date).where(
                    ReconciliationRun.id == row.reconciliation_run_id
                )
            )
            if day is None:
                raise RuntimeError("an item without its run")
            return _item_view(row, day, await self._aged_before(session))

    async def export_csv(self, principal: StaffPrincipal, run_id: uuid.UUID) -> str:
        """Every item of the run, with its category and amounts in INR."""
        await self._entitlements.require(FEATURE)
        reach = principal.access.authorize(Permission.RECONCILIATION_MANAGE)
        async with UnitOfWork(self._router, current_tenant()) as uow:
            run = await _run_within(uow.session, run_id, reach)
            rows = list(
                await uow.session.scalars(
                    select(ReconciliationItem)
                    .where(ReconciliationItem.reconciliation_run_id == run.id)
                    .order_by(ReconciliationItem.category, ReconciliationItem.id)
                )
            )
            aged_before = await self._aged_before(uow.session)
            self._audit.write(uow.session, _run_audit("recon.export", run, items=len(rows)))
        out = io.StringIO()
        writer = csv.writer(out)
        writer.writerow(
            [
                "business_date",
                "category",
                "gateway_payment_id",
                "expected_inr",
                "actual_inr",
                "status",
                "aged",
                "owner_staff_user_id",
                "resolution_note",
                "resolved_at",
            ]
        )
        for row in rows:
            view = _item_view(row, run.business_date, aged_before)
            writer.writerow(
                [
                    run.business_date.isoformat(),
                    row.category,
                    _cell(row.provider_payment_id),
                    _inr(row.expected_paise),
                    _inr(row.actual_paise),
                    row.status,
                    "yes" if view.aged else "no",
                    str(row.owner_staff_user_id or ""),
                    _cell(row.resolution_note),
                    row.resolved_at.isoformat() if row.resolved_at else "",
                ]
            )
        return out.getvalue()

    async def _aged_before(self, session: AsyncSession) -> datetime:
        """An open gap created before this instant is older than two working days."""
        zone = ZoneInfo(await session.scalar(select(ClinicSettings.timezone)) or "Asia/Kolkata")
        today = self._clock().astimezone(zone).date()
        closed = set(
            await session.scalars(
                select(Holiday.holiday_date).where(
                    Holiday.branch_id.is_(None),
                    Holiday.kind == "closed",
                    Holiday.holiday_date <= today,
                    Holiday.holiday_date >= today - timedelta(days=31),
                )
            )
        )
        day, counted = today, 0
        while counted < AGED_AFTER_WORKING_DAYS:
            day -= timedelta(days=1)
            if day.weekday() < 5 and day not in closed:
                counted += 1
        return datetime.combine(day, time.min, tzinfo=zone).astimezone(UTC)


async def _run_for(session: AsyncSession, account_id: uuid.UUID, day: date) -> ReconciliationRun:
    """The account's run for the day, made on first use and locked."""
    await session.execute(
        insert(ReconciliationRun)
        .values(id=uuid.uuid7(), gateway_account_id=account_id, business_date=day)
        .on_conflict_do_nothing(constraint="uq_reconciliation_runs_day")
    )
    run = await session.scalar(
        select(ReconciliationRun)
        .where(ReconciliationRun.gateway_account_id == account_id, ReconciliationRun.business_date == day)
        .with_for_update()
        .execution_options(populate_existing=True)
    )
    if run is None:
        raise RuntimeError("the run row was neither inserted nor found")
    return run


async def _store_settlements(
    session: AsyncSession, account_id: uuid.UUID, lines: Sequence[SettlementLine]
) -> None:
    for line in lines:
        if line.kind != "settlement" or line.settled_on is None:
            continue
        values = {
            "amount_paise": line.amount_paise,
            "fees_paise": line.fees_paise,
            "tax_paise": line.tax_paise,
            "utr": line.utr,
            "items_count": sum(1 for item in lines if item.settlement_ref == line.provider_ref),
        }
        await session.execute(
            insert(Settlement)
            .values(
                id=uuid.uuid7(),
                gateway_account_id=account_id,
                provider_settlement_id=line.provider_ref,
                settled_on=line.settled_on,
                **values,
            )
            .on_conflict_do_update(constraint="uq_settlements_provider", set_=values)
        )


async def _write_items(session: AsyncSession, run: ReconciliationRun, gaps: Sequence[Gap]) -> None:
    settlements = dict(
        (
            await session.execute(
                select(Settlement.provider_settlement_id, Settlement.id).where(
                    Settlement.gateway_account_id == run.gateway_account_id,
                    Settlement.provider_settlement_id.in_({gap.settlement_ref for gap in gaps} - {None}),
                )
            )
        ).all()
    )
    session.add_all(
        ReconciliationItem(
            id=uuid.uuid7(),
            reconciliation_run_id=run.id,
            category=gap.category,
            payment_intent_id=gap.intent_id,
            payment_id=gap.payment_id,
            refund_id=gap.refund_id,
            settlement_id=settlements.get(gap.settlement_ref) if gap.settlement_ref else None,
            appointment_id=gap.appointment_id,
            provider_payment_id=gap.provider_ref,
            expected_paise=gap.expected_paise,
            actual_paise=gap.actual_paise,
        )
        for gap in gaps
    )
    await session.flush()


def _line(line: SettlementLine) -> Line:
    return Line(
        kind=line.kind,
        provider_ref=line.provider_ref,
        amount_paise=line.amount_paise,
        reference=line.reference,
        fees_paise=line.fees_paise,
        tax_paise=line.tax_paise,
        settlement_ref=line.settlement_ref,
    )


def _reference(value: str | None) -> uuid.UUID | None:
    try:
        return uuid.UUID(value) if value else None
    except ValueError:
        return None


def _counts(gaps: Sequence[Gap]) -> dict[str, int]:
    return {category: sum(1 for gap in gaps if gap.category == category) for category in CATEGORIES}


def _account_reached(reach: Reach) -> ColumnElement[bool]:
    """A branch's own account is reached through that branch; the hospital's needs the whole hospital."""
    return within(reach, branch=PaymentGatewayAccount.branch_id, department=None)


async def _run_within(session: AsyncSession, run_id: uuid.UUID, reach: Reach) -> ReconciliationRun:
    run = await session.scalar(
        select(ReconciliationRun)
        .join(PaymentGatewayAccount, PaymentGatewayAccount.id == ReconciliationRun.gateway_account_id)
        .where(ReconciliationRun.id == run_id, _account_reached(reach))
    )
    if run is None:
        raise NotFound("Reconciliation run not found.")
    return run


def _run_view(row: ReconciliationRun, open_items: int) -> RunView:
    counts = {key: int(value) for key, value in (row.counts_doc or {}).items() if isinstance(value, int)}
    return RunView(
        row.id,
        row.gateway_account_id,
        row.business_date,
        row.status,
        row.attempts,
        row.started_at,
        row.finished_at,
        counts,
        open_items,
    )


def _item_view(row: ReconciliationItem, business_date: date, aged_before: datetime) -> ItemView:
    return ItemView(
        id=row.id,
        run_id=row.reconciliation_run_id,
        business_date=business_date,
        category=row.category,
        provider_payment_id=row.provider_payment_id,
        expected_paise=row.expected_paise,
        actual_paise=row.actual_paise,
        payment_intent_id=row.payment_intent_id,
        appointment_id=row.appointment_id,
        status=row.status,
        owner_staff_user_id=row.owner_staff_user_id,
        resolution_note=row.resolution_note,
        resolved_at=row.resolved_at,
        created_at=row.created_at,
        aged=row.status != "resolved" and row.created_at < aged_before,
        version=row.version,
    )


def _run_audit(action: str, run: ReconciliationRun, **extra: int) -> AuditEntry:
    return AuditEntry(
        action=action,
        entity_type="reconciliation_run",
        entity_id=str(run.id),
        args={
            "run_id": str(run.id),
            "gateway_account_id": str(run.gateway_account_id),
            "business_date": run.business_date.isoformat(),
            "status": run.status,
            "attempts": run.attempts,
            **extra,
        },
    )


def _inr(paise: int | None) -> str:
    return "" if paise is None else f"{paise // 100}.{paise % 100:02d}" if paise >= 0 else f"-{_inr(-paise)}"


def _cell(value: str | None) -> str:
    """Text as a spreadsheet shows it, never as a formula it would run (CTL-21)."""
    if not value:
        return ""
    return f"'{value}" if value.startswith(FORMULA_START) else value
