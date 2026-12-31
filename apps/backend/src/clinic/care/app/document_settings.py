"""The result hold list and the partner pharmacies of the documents settings (E15-S11-T02, E15-S11-AC1 to AC3;
backend LLD 7.3 api-care).

Both need plan feature F15 (403 FEATURE_NOT_IN_PLAN without it). A row with a branch belongs to that
branch and a row without one to the whole hospital: reads show the caller's branches and the hospital's rows,
writes need `settings.write` where the row lives, and another branch's or tenant's row is 404. Doctors read
the hold list with `reports.hold`. Every change writes `documents.settings_update` with before and after
(stored as hashes).
A hold rule applies to reports that arrive after it is saved; removing one marks it inactive, so adding the
same match again brings it back. Pharmacies are only ever deactivated, because shares point at them.
"""

import uuid
from dataclasses import dataclass
from datetime import datetime
from typing import Any, Final, Literal

from sqlalchemy import or_, select
from sqlalchemy.ext.asyncio import AsyncSession

from clinic.care.infra.models import PartnerPharmacy, ResultHoldRule
from clinic.identity.app.access import HOSPITAL, Place, Reach, StaffPrincipal
from clinic.identity.domain.permissions import Permission
from clinic.identity.infra.models import Role
from clinic.identity.infra.scoping import within
from clinic.org.infra.models import Branch
from clinic.platform.app.entitlements import Entitlements
from clinic.shared.api.idempotency import claim, complete
from clinic.shared.db.unit_of_work import SessionSource, UnitOfWork
from clinic.shared.errors import Conflict, FieldProblem, NotFound, PreconditionFailed, ValidationProblem
from clinic.shared.ports import AuditEntry, AuditWriter
from clinic.shared.tenancy import current_tenant

FEATURE: Final = "F15"
AUDIT_ACTION: Final = "documents.settings_update"
RULE_SCOPE: Final = "result_hold_rules.create"
PHARMACY_SCOPE: Final = "partner_pharmacies.create"
PARTNER: Final = "tenant_partner"

type MatchKind = Literal["test_code", "category"]
type Channel = Literal["whatsapp", "email"]


@dataclass(frozen=True, slots=True)
class HoldRuleView:
    id: uuid.UUID
    branch_id: uuid.UUID | None
    match_kind: str
    match_value: str
    notify_role_id: uuid.UUID | None
    created_at: datetime


@dataclass(frozen=True, slots=True)
class HoldRuleCreated:
    rule: HoldRuleView
    replayed: bool


@dataclass(frozen=True, slots=True)
class PharmacyView:
    id: uuid.UUID
    branch_id: uuid.UUID | None
    name: str
    delivery_channel: str
    delivery_address: str
    whatsapp_opt_in_at: datetime | None
    whatsapp_opt_in_evidence: str | None
    status: str
    version: int


@dataclass(frozen=True, slots=True)
class PharmacyCreated:
    pharmacy: PharmacyView
    replayed: bool


@dataclass(frozen=True, slots=True)
class PharmacyFields:
    """A pharmacy's details as the API checked them; None leaves a value as it is (on a change)."""

    name: str | None = None
    branch_id: uuid.UUID | None = None
    all_branches: bool = False  # the change sets branch_id to null
    delivery_channel: Channel | None = None
    delivery_address: str | None = None
    whatsapp_opt_in_at: datetime | None = None
    whatsapp_opt_in_evidence: str | None = None
    clear_opt_in: bool = False
    status: Literal["active", "inactive"] | None = None


class DocumentSettings:
    def __init__(self, router: SessionSource, entitlements: Entitlements, audit: AuditWriter) -> None:
        self._router = router
        self._entitlements = entitlements
        self._audit = audit

    # --- hold list ---------------------------------------------------------------------------------------

    async def hold_rules(self, principal: StaffPrincipal, branch_id: uuid.UUID | None) -> list[HoldRuleView]:
        await self._entitlements.require(FEATURE)
        reach = _union(principal, Permission.SETTINGS_READ, Permission.REPORTS_HOLD)
        async with UnitOfWork(self._router, current_tenant()) as uow:
            query = select(ResultHoldRule).where(ResultHoldRule.status == "active")
            if branch_id is not None:
                await _branch_in_reach(uow.session, reach, branch_id)
                query = query.where(
                    or_(ResultHoldRule.branch_id.is_(None), ResultHoldRule.branch_id == branch_id)
                )
            else:
                query = query.where(
                    or_(
                        ResultHoldRule.branch_id.is_(None),
                        within(reach, branch=ResultHoldRule.branch_id, department=None),
                    )
                )
            rows = await uow.session.scalars(
                query.order_by(ResultHoldRule.match_kind, ResultHoldRule.match_value, ResultHoldRule.id)
            )
            return [_rule_view(row) for row in rows]

    async def add_hold_rule(
        self,
        principal: StaffPrincipal,
        branch_id: uuid.UUID | None,
        match_kind: MatchKind,
        match_value: str,
        notify_role_id: uuid.UUID | None,
        key: str,
    ) -> HoldRuleCreated:
        await self._entitlements.require(FEATURE)
        principal.access.authorize(Permission.SETTINGS_WRITE)
        body: dict[str, Any] = {
            "branch_id": str(branch_id) if branch_id else None,
            "match_kind": match_kind,
            "match_value": match_value,
            "notify_role_id": str(notify_role_id) if notify_role_id else None,
        }
        async with UnitOfWork(self._router, current_tenant()) as uow:
            session = uow.session
            await _writable_place(session, principal, branch_id)
            replay = await claim(
                session, scope=RULE_SCOPE, key=key, actor=f"staff:{principal.user_id}", body=body
            )
            if replay is not None and replay.resource_id is not None:
                found = await session.get(ResultHoldRule, replay.resource_id)
                if found is None:
                    raise NotFound()
                return HoldRuleCreated(_rule_view(found), True)
            if notify_role_id is not None and await session.get(Role, notify_role_id) is None:
                raise ValidationProblem(
                    "The role to notify was not found.",
                    [FieldProblem("/notify_role_id", "not_found", "Choose one of the hospital's roles.")],
                )
            row = await session.scalar(
                select(ResultHoldRule)
                .where(
                    ResultHoldRule.branch_id.is_(None)
                    if branch_id is None
                    else ResultHoldRule.branch_id == branch_id,
                    ResultHoldRule.match_kind == match_kind,
                    ResultHoldRule.match_value == match_value,
                )
                .with_for_update()
            )
            before = None if row is None else _rule_state(row)
            if row is not None and row.status == "active":
                raise Conflict("This test or category is already on the hold list.", pointer="/match_value")
            if row is None:
                row = ResultHoldRule(
                    id=uuid.uuid7(),
                    branch_id=branch_id,
                    match_kind=match_kind,
                    match_value=match_value,
                    notify_role_id=notify_role_id,
                    created_by=principal.user_id,
                )
                session.add(row)
            else:
                row.status = "active"
                row.notify_role_id = notify_role_id
                row.version += 1
            row.updated_by = principal.user_id
            await session.flush()
            await session.refresh(row)
            self._audit.write(
                session,
                AuditEntry(
                    AUDIT_ACTION,
                    "result_hold_rules",
                    str(row.id),
                    branch_id=branch_id,
                    before=before,
                    after=_rule_state(row),
                    args={"change": "hold_rule_added", "match_kind": match_kind},
                ),
            )
            await complete(
                session,
                scope=RULE_SCOPE,
                key=key,
                status=201,
                resource_type="result_hold_rules",
                resource_id=row.id,
            )
            return HoldRuleCreated(_rule_view(row), False)

    async def remove_hold_rule(self, principal: StaffPrincipal, rule_id: uuid.UUID) -> None:
        await self._entitlements.require(FEATURE)
        reach = principal.access.authorize(Permission.SETTINGS_WRITE)
        async with UnitOfWork(self._router, current_tenant()) as uow:
            row = await uow.session.scalar(
                select(ResultHoldRule)
                .where(
                    ResultHoldRule.id == rule_id,
                    within(reach, branch=ResultHoldRule.branch_id, department=None),
                )
                .with_for_update()
            )
            if row is None:
                raise NotFound()
            if row.status == "inactive":
                return  # removed before: a repeated request
            before = _rule_state(row)
            row.status = "inactive"
            row.version += 1
            row.updated_by = principal.user_id
            await uow.session.flush()
            self._audit.write(
                uow.session,
                AuditEntry(
                    AUDIT_ACTION,
                    "result_hold_rules",
                    str(row.id),
                    branch_id=row.branch_id,
                    before=before,
                    after=_rule_state(row),
                    args={"change": "hold_rule_removed", "match_kind": row.match_kind},
                ),
            )

    # --- partner pharmacies ------------------------------------------------------------------------------

    async def pharmacies(self, principal: StaffPrincipal) -> list[PharmacyView]:
        await self._entitlements.require(FEATURE)
        reach = principal.access.authorize(Permission.SETTINGS_READ)
        async with UnitOfWork(self._router, current_tenant()) as uow:
            rows = await uow.session.scalars(
                select(PartnerPharmacy)
                .where(
                    PartnerPharmacy.source == PARTNER,
                    or_(
                        PartnerPharmacy.branch_id.is_(None),
                        within(reach, branch=PartnerPharmacy.branch_id, department=None),
                    ),
                )
                .order_by(PartnerPharmacy.status, PartnerPharmacy.name, PartnerPharmacy.id)
            )
            return [_pharmacy_view(row) for row in rows]

    async def add_pharmacy(
        self, principal: StaffPrincipal, fields: PharmacyFields, key: str
    ) -> PharmacyCreated:
        await self._entitlements.require(FEATURE)
        principal.access.authorize(Permission.SETTINGS_WRITE)
        if fields.name is None or fields.delivery_channel is None or fields.delivery_address is None:
            raise ValueError("a new pharmacy needs its name, channel and address")
        _check_opt_in(fields.delivery_channel, fields.whatsapp_opt_in_at, fields.whatsapp_opt_in_evidence)
        body: dict[str, Any] = {
            "name": fields.name,
            "branch_id": str(fields.branch_id) if fields.branch_id else None,
            "delivery_channel": fields.delivery_channel,
            "delivery_address": fields.delivery_address,
            "whatsapp_opt_in_at": fields.whatsapp_opt_in_at.isoformat()
            if fields.whatsapp_opt_in_at
            else None,
            "whatsapp_opt_in_evidence": fields.whatsapp_opt_in_evidence,
        }
        async with UnitOfWork(self._router, current_tenant()) as uow:
            session = uow.session
            await _writable_place(session, principal, fields.branch_id)
            replay = await claim(
                session, scope=PHARMACY_SCOPE, key=key, actor=f"staff:{principal.user_id}", body=body
            )
            if replay is not None and replay.resource_id is not None:
                found = await session.get(PartnerPharmacy, replay.resource_id)
                if found is None:
                    raise NotFound()
                return PharmacyCreated(_pharmacy_view(found), True)
            row = PartnerPharmacy(
                id=uuid.uuid7(),
                branch_id=fields.branch_id,
                name=fields.name,
                delivery_channel=fields.delivery_channel,
                delivery_address=fields.delivery_address,
                source=PARTNER,
                whatsapp_opt_in_at=fields.whatsapp_opt_in_at,
                whatsapp_opt_in_evidence=fields.whatsapp_opt_in_evidence,
                created_by=principal.user_id,
                updated_by=principal.user_id,
            )
            session.add(row)
            await session.flush()
            await session.refresh(row)
            self._audit.write(
                session,
                AuditEntry(
                    AUDIT_ACTION,
                    "partner_pharmacies",
                    str(row.id),
                    branch_id=row.branch_id,
                    after=_pharmacy_state(row),
                    args={"change": "pharmacy_added", "channel": row.delivery_channel},
                ),
            )
            await complete(
                session,
                scope=PHARMACY_SCOPE,
                key=key,
                status=201,
                resource_type="partner_pharmacies",
                resource_id=row.id,
            )
            return PharmacyCreated(_pharmacy_view(row), False)

    async def update_pharmacy(
        self, principal: StaffPrincipal, pharmacy_id: uuid.UUID, fields: PharmacyFields, expected_version: int
    ) -> PharmacyView:
        await self._entitlements.require(FEATURE)
        reach = principal.access.authorize(Permission.SETTINGS_WRITE)
        async with UnitOfWork(self._router, current_tenant()) as uow:
            session = uow.session
            row = await session.scalar(
                select(PartnerPharmacy)
                .where(
                    PartnerPharmacy.id == pharmacy_id,
                    PartnerPharmacy.source == PARTNER,
                    within(reach, branch=PartnerPharmacy.branch_id, department=None),
                )
                .with_for_update()
            )
            if row is None:
                raise NotFound()
            if row.version != expected_version:
                raise PreconditionFailed("This pharmacy was changed meanwhile. Please reload it.")
            if fields.branch_id is not None or fields.all_branches:
                await _writable_place(session, principal, fields.branch_id)
            before = _pharmacy_state(row)
            _apply(row, fields)
            _check_opt_in(row.delivery_channel, row.whatsapp_opt_in_at, row.whatsapp_opt_in_evidence)
            after = _pharmacy_state(row)
            if after == before:
                return _pharmacy_view(row)
            row.version += 1
            row.updated_by = principal.user_id
            await session.flush()
            await session.refresh(row)
            self._audit.write(
                session,
                AuditEntry(
                    AUDIT_ACTION,
                    "partner_pharmacies",
                    str(row.id),
                    branch_id=row.branch_id,
                    before=before,
                    after=after,
                    args={"change": "pharmacy_changed", "channel": row.delivery_channel},
                ),
            )
            return _pharmacy_view(row)


def _union(principal: StaffPrincipal, *permissions: Permission) -> Reach:
    """Where the person holds any of `permissions`; 403 when none anywhere."""
    grants = tuple(grant for permission in permissions for grant in principal.access.reach(permission).grants)
    if not grants:
        principal.access.authorize(permissions[0])
    return Reach(grants)


async def _branch_in_reach(session: AsyncSession, reach: Reach, branch_id: uuid.UUID) -> None:
    """The branch is this tenant's and one the reach covers, else 404."""
    found = await session.scalar(
        select(Branch.id).where(Branch.id == branch_id, within(reach, branch=Branch.id, department=None))
    )
    if found is None:
        raise NotFound()


async def _writable_place(
    session: AsyncSession, principal: StaffPrincipal, branch_id: uuid.UUID | None
) -> None:
    """A branch's row needs settings.write there (another tenant's or branch's is 404); a hospital-wide row
    needs it for the whole hospital."""
    if branch_id is None:
        principal.access.authorize(Permission.SETTINGS_WRITE, HOSPITAL)
        return
    if await session.scalar(select(Branch.id).where(Branch.id == branch_id)) is None:
        raise NotFound()
    principal.access.authorize(Permission.SETTINGS_WRITE, Place(branch_id))


def _check_opt_in(channel: str, opted_in_at: datetime | None, evidence: str | None) -> None:
    """E15-S05-AC3: an opt-in is a WhatsApp partner's, with a record of how it was given."""
    if opted_in_at is None:
        return
    if channel != "whatsapp" or not evidence:
        raise ValidationProblem(
            "A WhatsApp opt-in needs the WhatsApp channel and how the opt-in was recorded.",
            [
                FieldProblem(
                    "/whatsapp_opt_in_evidence",
                    "opt_in_evidence_required",
                    "Say how the pharmacy opted in, such as the message or signed form it came with.",
                )
            ],
        )


def _apply(row: PartnerPharmacy, fields: PharmacyFields) -> None:
    if fields.name is not None:
        row.name = fields.name
    if fields.branch_id is not None or fields.all_branches:
        row.branch_id = fields.branch_id
    if fields.delivery_channel is not None:
        row.delivery_channel = fields.delivery_channel
    if fields.delivery_address is not None:
        row.delivery_address = fields.delivery_address
    if fields.clear_opt_in or (fields.delivery_channel is not None and fields.delivery_channel != "whatsapp"):
        row.whatsapp_opt_in_at = None
        row.whatsapp_opt_in_evidence = None
    elif fields.whatsapp_opt_in_at is not None:
        row.whatsapp_opt_in_at = fields.whatsapp_opt_in_at
        row.whatsapp_opt_in_evidence = fields.whatsapp_opt_in_evidence
    if fields.status is not None:
        row.status = fields.status


def _rule_view(row: ResultHoldRule) -> HoldRuleView:
    return HoldRuleView(
        row.id, row.branch_id, row.match_kind, row.match_value, row.notify_role_id, row.created_at
    )


def _rule_state(row: ResultHoldRule) -> dict[str, object]:
    return {
        "branch_id": str(row.branch_id) if row.branch_id else None,
        "match_kind": row.match_kind,
        "match_value": row.match_value,
        "notify_role_id": str(row.notify_role_id) if row.notify_role_id else None,
        "status": row.status,
    }


def _pharmacy_view(row: PartnerPharmacy) -> PharmacyView:
    return PharmacyView(
        row.id,
        row.branch_id,
        row.name,
        row.delivery_channel,
        row.delivery_address,
        row.whatsapp_opt_in_at,
        row.whatsapp_opt_in_evidence,
        row.status,
        row.version,
    )


def _pharmacy_state(row: PartnerPharmacy) -> dict[str, object]:
    return {
        "branch_id": str(row.branch_id) if row.branch_id else None,
        "name": row.name,
        "delivery_channel": row.delivery_channel,
        "delivery_address": row.delivery_address,
        "whatsapp_opt_in_at": row.whatsapp_opt_in_at.isoformat() if row.whatsapp_opt_in_at else None,
        "whatsapp_opt_in_evidence": row.whatsapp_opt_in_evidence,
        "status": row.status,
    }
