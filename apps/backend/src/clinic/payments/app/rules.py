"""Payment rules: pay-to-confirm and its hold per branch and department, refund tiers, the gateway-down
fallback and the counter QR expiry (E19-S09-T02; backend LLD 7.3 payment-rules, 11.5).

The hospital-wide values live in `clinic_settings.settings_doc.payments`; pay-to-confirm and its hold live
on `branch_departments`. A save replaces the rules, bound by If-Match to the version read (the
`clinic_settings` row's version, which every save moves on). Bookings read the rules when they hold a slot,
so new bookings follow a change at once and earlier ones keep theirs.

A hospital-wide value needs the permission for the whole hospital; a department's switch needs it at that
department's branch. A value saved unchanged is no change: it needs no permission and writes no audit.
Pay-to-confirm on an emergency department is refused (EMERGENCY_NOT_GATED); the database's trigger
`branch_departments_emergency_guard` refuses it too, also when a department turns into an emergency one.
"""

import uuid
from collections.abc import Sequence
from dataclasses import dataclass
from typing import Any, Final

from sqlalchemy import select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from clinic.db.models import ClinicSettings
from clinic.identity.app.access import HOSPITAL, Place, Reach, StaffPrincipal
from clinic.identity.domain.permissions import Permission
from clinic.identity.infra.scoping import within
from clinic.org.infra.models import Branch, BranchDepartment, Department
from clinic.payments.domain.errors import EmergencyNotGated
from clinic.payments.domain.rules import (
    SECTION,
    RefundTier,
    TenantPaymentRules,
    hold_problem,
    rule_problems,
    rules_of,
    section_of,
)
from clinic.platform.app.entitlements import Entitlements
from clinic.shared.db.unit_of_work import SessionSource, UnitOfWork
from clinic.shared.errors import FieldProblem, NotFound, PreconditionFailed, ValidationProblem
from clinic.shared.ports import AuditEntry, AuditWriter
from clinic.shared.tenancy import current_tenant

FEATURE: Final = "F19"
EMERGENCY_GUARD: Final = "branch_departments_emergency_guard"


@dataclass(frozen=True, slots=True)
class DepartmentRule:
    branch_id: uuid.UUID
    branch_name: str
    department_id: uuid.UUID
    department_name: str
    is_emergency: bool
    pay_to_confirm: bool
    hold_minutes: int | None  # None: the hospital's hold


@dataclass(frozen=True, slots=True)
class PaymentRulesView:
    rules: TenantPaymentRules
    departments: tuple[DepartmentRule, ...]
    version: int


@dataclass(frozen=True, slots=True)
class DepartmentChange:
    branch_id: uuid.UUID
    department_id: uuid.UUID
    pay_to_confirm: bool
    hold_minutes: int | None


@dataclass(frozen=True, slots=True)
class RulesChange:
    hold_minutes: int
    refund_tiers: tuple[RefundTier, ...]
    fallback_mode: str
    counter_qr_expiry_minutes: int
    departments: tuple[DepartmentChange, ...]


class PaymentRules:
    def __init__(self, router: SessionSource, entitlements: Entitlements, audit: AuditWriter) -> None:
        self._router = router
        self._entitlements = entitlements
        self._audit = audit

    async def get(self, principal: StaffPrincipal) -> PaymentRulesView:
        await self._entitlements.require(FEATURE)
        reach = principal.access.authorize(Permission.PAYMENTS_RULES_READ)
        async with UnitOfWork(self._router, current_tenant()) as uow:
            settings = await _settings(uow.session, lock=False)
            return PaymentRulesView(
                rules_of(settings.settings_doc),
                tuple(await _departments(uow.session, reach)),
                settings.version,
            )

    async def replace(
        self, principal: StaffPrincipal, change: RulesChange, expected_version: int
    ) -> PaymentRulesView:
        await self._entitlements.require(FEATURE)
        reach = principal.access.authorize(Permission.PAYMENTS_RULES_MANAGE)
        problems = rule_problems(
            change.hold_minutes, change.refund_tiers, change.counter_qr_expiry_minutes, change.fallback_mode
        )
        for index, department in enumerate(change.departments):
            found = hold_problem(f"/departments/{index}/hold_minutes", department.hold_minutes)
            if found is not None:
                problems.append(found)
        if len({(each.branch_id, each.department_id) for each in change.departments}) != len(
            change.departments
        ):
            problems.append(
                FieldProblem("/departments", "duplicate_department", "A department is listed twice.")
            )
        if problems:
            raise ValidationProblem("Some payment rules are not valid. Nothing was saved.", problems)
        try:
            async with UnitOfWork(self._router, current_tenant()) as uow:
                return await self._replace(uow, principal, reach, change, expected_version)
        except IntegrityError as error:
            if EMERGENCY_GUARD in str(error.orig):
                raise EmergencyNotGated("Emergency departments never wait for payment.") from error
            raise

    async def _replace(
        self,
        uow: UnitOfWork,
        principal: StaffPrincipal,
        reach: Reach,
        change: RulesChange,
        expected_version: int,
    ) -> PaymentRulesView:
        session = uow.session
        settings = await _settings(session, lock=True)
        if settings.version != expected_version:
            raise PreconditionFailed("The payment rules were changed meanwhile. Reload them and try again.")
        before = rules_of(settings.settings_doc)
        after = TenantPaymentRules(
            hold_minutes=change.hold_minutes,
            refund_tiers=tuple(sorted(change.refund_tiers, key=lambda tier: -tier.min_hours_before)),
            fallback="pause" if change.fallback_mode == "pause" else "pay_at_counter",
            counter_qr_minutes=change.counter_qr_expiry_minutes,
        )
        changed_departments = await self._apply_departments(session, principal, change.departments)
        tenant_changed = after != before
        if tenant_changed:
            principal.access.authorize(Permission.PAYMENTS_RULES_MANAGE, HOSPITAL)
            doc: dict[str, Any] = dict(settings.settings_doc)
            doc[SECTION] = section_of(after)
            settings.settings_doc = doc
        if tenant_changed or changed_departments:
            settings.version += 1
            settings.updated_by = principal.user_id
            await session.flush()
            self._audit.write(
                session,
                AuditEntry(
                    action="payments.rules_update",
                    entity_type="payment_rules",
                    entity_id=str(current_tenant().tenant_id),
                    before={"tenant": section_of(before), "departments": [d[1] for d in changed_departments]},
                    after={"tenant": section_of(after), "departments": [d[2] for d in changed_departments]},
                    args={
                        "tenant_rules_changed": tenant_changed,
                        "departments_changed": len(changed_departments),
                        "hold_minutes": after.hold_minutes,
                        "refund_tiers": len(after.refund_tiers),
                        "fallback_mode": after.fallback,
                    },
                ),
            )
        return PaymentRulesView(after, tuple(await _departments(session, reach)), settings.version)

    async def _apply_departments(
        self, session: AsyncSession, principal: StaffPrincipal, changes: Sequence[DepartmentChange]
    ) -> list[tuple[uuid.UUID, dict[str, object], dict[str, object]]]:
        changed: list[tuple[uuid.UUID, dict[str, object], dict[str, object]]] = []
        for index, wanted in enumerate(changes):
            row = await session.scalar(
                select(BranchDepartment)
                .where(
                    BranchDepartment.branch_id == wanted.branch_id,
                    BranchDepartment.department_id == wanted.department_id,
                )
                .with_for_update()
            )
            if row is None:
                raise NotFound("That department is not at that branch.")
            if (row.pay_to_confirm, row.payment_hold_minutes) == (wanted.pay_to_confirm, wanted.hold_minutes):
                continue
            principal.access.authorize(
                Permission.PAYMENTS_RULES_MANAGE, Place(row.branch_id, row.department_id)
            )
            if wanted.pay_to_confirm:
                emergency = await session.scalar(
                    select(Department.is_emergency).where(Department.id == row.department_id)
                )
                if emergency:
                    raise EmergencyNotGated(
                        "Emergency departments never wait for payment.", pointer=f"/departments/{index}"
                    )
            before: dict[str, object] = {
                "branch_department_id": str(row.id),
                "pay_to_confirm": row.pay_to_confirm,
                "hold_minutes": row.payment_hold_minutes,
            }
            row.pay_to_confirm = wanted.pay_to_confirm
            row.payment_hold_minutes = wanted.hold_minutes
            row.version += 1
            row.updated_by = principal.user_id
            changed.append(
                (
                    row.id,
                    before,
                    {**before, "pay_to_confirm": wanted.pay_to_confirm, "hold_minutes": wanted.hold_minutes},
                )
            )
        await session.flush()
        return changed


async def _settings(session: AsyncSession, *, lock: bool) -> ClinicSettings:
    query = select(ClinicSettings)
    row = await session.scalar(query.with_for_update() if lock else query)
    if row is None:
        raise NotFound("The hospital's settings are not set up yet.")
    return row


async def _departments(session: AsyncSession, reach: Reach) -> list[DepartmentRule]:
    rows = await session.execute(
        select(BranchDepartment, Branch.name, Department.name, Department.is_emergency)
        .join(Branch, Branch.id == BranchDepartment.branch_id)
        .join(Department, Department.id == BranchDepartment.department_id)
        .where(
            BranchDepartment.status == "active",
            within(reach, branch=BranchDepartment.branch_id, department=BranchDepartment.department_id),
        )
        .order_by(Branch.name, Department.name, BranchDepartment.id)
    )
    return [
        DepartmentRule(
            branch_id=row.branch_id,
            branch_name=branch_name,
            department_id=row.department_id,
            department_name=department_name,
            is_emergency=is_emergency,
            pay_to_confirm=row.pay_to_confirm,
            hold_minutes=row.payment_hold_minutes,
        )
        for row, branch_name, department_name, is_emergency in rows.tuples()
    ]
