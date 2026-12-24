"""Payers, their non-payable lists and document checklists, TPA desk contacts and the estimate validity
(E20-S09-T02; backend LLD 7.3 api-estimates /payers).

Payers belong to the hospital, not to a branch, so managing them needs `payers.manage` for the whole hospital.
A change bumps the payer's version and is bound by If-Match to the version read. Cases copy the checklist
when they open and estimates price their lines when they are built, so a change applies only afterwards
(E20-S09-AC1). The validity lives in `clinic_settings.settings_doc.estimates.validity_days` (1-90, default 7).
Every change writes `insurance.settings_update` with before and after; a save changing nothing writes none.
"""

import uuid
from dataclasses import dataclass
from typing import Any, Final

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from clinic.db.models import ClinicSettings
from clinic.estimates.domain.insurance import (
    ESTIMATES_SECTION,
    MAX_CHECKLIST,
    MAX_NON_PAYABLES,
    VALIDITY_KEY,
    PayerItem,
    checklist_doc,
    item_problems,
    items_of,
    non_payables_doc,
    plain_text_problem,
    validity_days_of,
    validity_problem,
)
from clinic.estimates.infra.models import Payer
from clinic.identity.app.access import HOSPITAL, StaffPrincipal
from clinic.identity.domain.permissions import Permission
from clinic.platform.app.entitlements import Entitlements
from clinic.shared.api.idempotency import claim, complete
from clinic.shared.db.unit_of_work import SessionSource, UnitOfWork
from clinic.shared.errors import Conflict, FieldProblem, NotFound, PreconditionFailed, ValidationProblem
from clinic.shared.ports import AuditEntry, AuditWriter
from clinic.shared.tenancy import current_tenant

FEATURE: Final = "F20"
AUDIT_ACTION: Final = "insurance.settings_update"
CREATE_SCOPE: Final = "payers.create"


@dataclass(frozen=True, slots=True)
class PayerView:
    id: uuid.UUID
    code: str
    name: str
    kind: str
    desk_contact: str | None
    status: str
    non_payables: tuple[PayerItem, ...]
    checklist: tuple[PayerItem, ...]
    version: int


@dataclass(frozen=True, slots=True)
class PayerFields:
    """A payer's editable values; None in a change keeps the stored one."""

    name: str | None = None
    kind: str | None = None
    desk_contact: str | None = None
    status: str | None = None
    non_payables: tuple[PayerItem, ...] | None = None
    checklist: tuple[PayerItem, ...] | None = None


@dataclass(frozen=True, slots=True)
class PayerCreated:
    payer: PayerView
    replayed: bool


@dataclass(frozen=True, slots=True)
class ValiditySetting:
    validity_days: int
    version: int


def _view(row: Payer) -> PayerView:
    return PayerView(
        row.id,
        row.code,
        row.name,
        row.kind,
        row.desk_contact,
        row.status,
        items_of(row.non_payables_doc),
        items_of(row.checklist_doc),
        row.version,
    )


def _state(row: Payer) -> dict[str, object]:
    return {
        "name": row.name,
        "kind": row.kind,
        "desk_contact": row.desk_contact,
        "status": row.status,
        "non_payables": row.non_payables_doc,
        "checklist": row.checklist_doc,
    }


def _problems(fields: PayerFields) -> list[FieldProblem]:
    problems: list[FieldProblem] = []
    if fields.name is not None and (found := plain_text_problem("/name", fields.name)) is not None:
        problems.append(found)
    if fields.non_payables is not None:
        problems += item_problems("/non_payables", fields.non_payables, MAX_NON_PAYABLES)
    if fields.checklist is not None:
        problems += item_problems("/checklist", fields.checklist, MAX_CHECKLIST)
    return problems


class InsuranceSettings:
    def __init__(self, router: SessionSource, entitlements: Entitlements, audit: AuditWriter) -> None:
        self._router = router
        self._entitlements = entitlements
        self._audit = audit

    async def payers(self, principal: StaffPrincipal) -> list[PayerView]:
        await self._entitlements.require(FEATURE)
        principal.access.authorize(Permission.PAYERS_READ)
        async with UnitOfWork(self._router, current_tenant()) as uow:
            rows = await uow.session.scalars(select(Payer).order_by(Payer.name, Payer.id))
            return [_view(row) for row in rows]

    async def create(
        self, principal: StaffPrincipal, code: str, fields: PayerFields, key: str
    ) -> PayerCreated:
        await self._entitlements.require(FEATURE)
        principal.access.authorize(Permission.PAYERS_MANAGE, HOSPITAL)
        if problems := _problems(fields):
            raise ValidationProblem("Some payer details are not valid. Nothing was saved.", problems)
        if fields.name is None or fields.kind is None:
            raise ValueError("a new payer needs its name and kind")
        body: dict[str, Any] = {"code": code, **_fields_body(fields)}
        async with UnitOfWork(self._router, current_tenant()) as uow:
            session = uow.session
            replay = await claim(
                session, scope=CREATE_SCOPE, key=key, actor=f"staff:{principal.user_id}", body=body
            )
            if replay is not None and replay.resource_id is not None:
                found = await session.get(Payer, replay.resource_id)
                if found is None:
                    raise NotFound()
                return PayerCreated(_view(found), True)
            if await session.scalar(select(Payer.id).where(Payer.code == code)) is not None:
                raise Conflict("A payer with this code already exists.", pointer="/code")
            row = Payer(
                id=uuid.uuid7(),
                code=code,
                name=fields.name,
                kind=fields.kind,
                desk_contact=fields.desk_contact,
                status=fields.status or "active",
                non_payables_doc=non_payables_doc(fields.non_payables or ()),
                checklist_doc=checklist_doc(fields.checklist or ()),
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
                    "payers",
                    str(row.id),
                    after=_state(row),
                    args={
                        "change": "payer_created",
                        "non_payables": len(fields.non_payables or ()),
                        "checklist_items": len(fields.checklist or ()),
                    },
                ),
            )
            await complete(
                session, scope=CREATE_SCOPE, key=key, status=201, resource_type="payers", resource_id=row.id
            )
            return PayerCreated(_view(row), False)

    async def update(
        self, principal: StaffPrincipal, payer_id: uuid.UUID, fields: PayerFields, expected_version: int
    ) -> PayerView:
        await self._entitlements.require(FEATURE)
        principal.access.authorize(Permission.PAYERS_MANAGE, HOSPITAL)
        if problems := _problems(fields):
            raise ValidationProblem("Some payer details are not valid. Nothing was saved.", problems)
        async with UnitOfWork(self._router, current_tenant()) as uow:
            row = await uow.session.scalar(select(Payer).where(Payer.id == payer_id).with_for_update())
            if row is None:
                raise NotFound()
            if row.version != expected_version:
                raise PreconditionFailed("This payer was changed meanwhile. Reload it and try again.")
            before = _state(row)
            _apply(row, fields)
            after = _state(row)
            if after == before:
                return _view(row)
            row.version += 1
            row.updated_by = principal.user_id
            await uow.session.flush()
            self._audit.write(
                uow.session,
                AuditEntry(
                    AUDIT_ACTION,
                    "payers",
                    str(row.id),
                    before=before,
                    after=after,
                    args={
                        "change": "payer_updated",
                        "fields": sorted(k for k in after if after[k] != before[k]),
                    },
                ),
            )
            return _view(row)

    async def validity(self, principal: StaffPrincipal) -> ValiditySetting:
        await self._entitlements.require(FEATURE)
        principal.access.authorize(Permission.PAYERS_READ)
        async with UnitOfWork(self._router, current_tenant()) as uow:
            settings = await _settings(uow.session, lock=False)
            return ValiditySetting(validity_days_of(settings.settings_doc), settings.version)

    async def set_validity(
        self, principal: StaffPrincipal, days: int, expected_version: int
    ) -> ValiditySetting:
        await self._entitlements.require(FEATURE)
        principal.access.authorize(Permission.PAYERS_MANAGE, HOSPITAL)
        if (found := validity_problem(days)) is not None:
            raise ValidationProblem("The estimate validity is not valid. Nothing was saved.", [found])
        async with UnitOfWork(self._router, current_tenant()) as uow:
            settings = await _settings(uow.session, lock=True)
            if settings.version != expected_version:
                raise PreconditionFailed("The settings were changed meanwhile. Reload them and try again.")
            before = validity_days_of(settings.settings_doc)
            if before == days:
                return ValiditySetting(days, settings.version)
            doc: dict[str, Any] = dict(settings.settings_doc)
            section = doc.get(ESTIMATES_SECTION)
            doc[ESTIMATES_SECTION] = {**(section if isinstance(section, dict) else {}), VALIDITY_KEY: days}
            settings.settings_doc = doc
            settings.version += 1
            settings.updated_by = principal.user_id
            await uow.session.flush()
            self._audit.write(
                uow.session,
                AuditEntry(
                    AUDIT_ACTION,
                    "clinic_settings",
                    str(current_tenant().tenant_id),
                    before={VALIDITY_KEY: before},
                    after={VALIDITY_KEY: days},
                    args={"change": "estimate_validity", VALIDITY_KEY: days},
                ),
            )
            return ValiditySetting(days, settings.version)


def _fields_body(fields: PayerFields) -> dict[str, Any]:
    body = {key: value for key, value in _vars_of(fields).items() if value is not None}
    for name in ("non_payables", "checklist"):
        if name in body:
            body[name] = [(item.code, item.name, item.required) for item in body[name]]
    return body


def _vars_of(fields: PayerFields) -> dict[str, Any]:
    return {name: getattr(fields, name) for name in PayerFields.__slots__}


def _apply(row: Payer, fields: PayerFields) -> None:
    if fields.name is not None:
        row.name = fields.name
    if fields.kind is not None:
        row.kind = fields.kind
    if fields.desk_contact is not None:
        row.desk_contact = fields.desk_contact or None
    if fields.status is not None:
        row.status = fields.status
    if fields.non_payables is not None:
        row.non_payables_doc = non_payables_doc(fields.non_payables)
    if fields.checklist is not None:
        row.checklist_doc = checklist_doc(fields.checklist)


async def _settings(session: AsyncSession, *, lock: bool) -> ClinicSettings:
    query = select(ClinicSettings)
    row = await session.scalar(query.with_for_update() if lock else query)
    if row is None:
        raise NotFound("The hospital's settings are not set up yet.")
    return row
