"""The hospital's department catalogue (E01-S03-T02 to T04; backend LLD 7.3).

A Hospital-plan tenant is offered the platform's specialty list as a starter catalogue; each department is
switched on per branch. A doctor whose free-text Phase 1 specialty equals a department's name, in any letter
case, is linked to it when the department is created or renamed; any other specialty waits in the mapping
review for a person to decide, so nothing is guessed. A department with linked doctors cannot be deleted;
deactivating it hides it from new bookings and leaves existing appointments as they are.

Names in other languages are approved translation strings; a language without one shows the English name,
and the catalogue lists the hospital's languages that still lack it. Every endpoint needs feature
F1.departments; the Clinic plan keeps the doctor's single specialty label (AC4).
"""

from collections.abc import Callable, Iterable, Mapping, Sequence
from dataclasses import dataclass
from datetime import datetime
from typing import Any, Final
from uuid import UUID

import structlog
from sqlalchemy import column, delete, func, select, table
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from clinic.db.models import Doctor
from clinic.identity.app.access import HOSPITAL, Place, StaffPrincipal
from clinic.identity.domain.permissions import Permission
from clinic.org.domain.errors import DepartmentInUse
from clinic.org.infra.models import Branch, BranchDepartment, Department, DoctorDepartment
from clinic.platform.app.entitlements import Entitlements
from clinic.platform.infra.models import TranslationString
from clinic.services.audit import record_change
from clinic.services.clinic_settings import ClinicSettingsService
from clinic.shared.api.idempotency import claim, complete
from clinic.shared.db.unit_of_work import SessionSource, UnitOfWork
from clinic.shared.errors import FieldProblem, NotFound, PreconditionFailed, ValidationProblem
from clinic.shared.events import TENANT_SETTINGS_CHANGED
from clinic.shared.origin import Origin
from clinic.shared.outbox import DomainEvent
from clinic.shared.tenancy import current_tenant

log = structlog.get_logger(__name__)

FEATURE: Final = "F1.departments"
NAME_KIND: Final = "message_phrase"
ENGLISH: Final = "en"
_CODE_TAKEN = FieldProblem("/code", "already_used", "Another department already uses this code.")
_UNKNOWN_SPECIALTY = FieldProblem("/specialty_code", "unknown_specialty", "Choose a specialty from the list.")


def name_key(department_id: UUID) -> str:
    return f"department.{department_id}.name"


@dataclass(frozen=True, slots=True)
class DepartmentView:
    id: UUID
    code: str
    name: str
    specialty_code: str | None
    is_emergency: bool
    status: str
    branch_ids: tuple[UUID, ...]
    doctor_count: int
    names: Mapping[str, str]  # approved names by language, English excluded
    missing_languages: tuple[str, ...]  # the hospital's languages without an approved name
    version: int
    updated_at: datetime


@dataclass(frozen=True, slots=True)
class CreatedDepartment:
    department: DepartmentView
    replayed: bool


@dataclass(frozen=True, slots=True)
class Specialty:
    code: str
    name: str


@dataclass(frozen=True, slots=True)
class Catalogue:
    departments: list[DepartmentView]
    starter: list[Specialty]  # specialties no department has adopted yet (AC1)


@dataclass(frozen=True, slots=True)
class Unmatched:
    """A doctor whose specialty matches no department, waiting for a person to link it (AC2)."""

    doctor_id: UUID
    doctor_name: str
    specialty: str


class Departments:
    def __init__(
        self,
        sessions: SessionSource,
        settings: ClinicSettingsService,
        entitlements: Entitlements,
        platform_schema: str,
        *,
        security_log: Callable[..., Any] | None = None,
    ) -> None:
        self._sessions = sessions
        self._settings = settings
        self._entitlements = entitlements
        self._specialties = table("specialties", column("code"), column("name"), schema=platform_schema)
        self._security_log = security_log or log.warning

    # --- the port for other contexts (org.contracts) ---

    async def display_names(self, locale: str) -> dict[UUID, str]:
        """Active departments by id, named in `locale` where an approved name exists, else in English
        (AC7)."""
        async with UnitOfWork(self._sessions, current_tenant()) as uow:
            rows = (
                await uow.session.execute(
                    select(Department.id, Department.name).where(Department.status == "active")
                )
            ).all()
            names = await _approved_names(uow.session, [row.id for row in rows], {locale})
        return {row.id: names.get((row.id, locale), row.name) for row in rows}

    async def active_at(self, branch_id: UUID) -> list[UUID]:
        """Departments that take new bookings at a branch: active, and switched on there (AC3)."""
        async with UnitOfWork(self._sessions, current_tenant()) as uow:
            rows = await uow.session.scalars(
                select(Department.id)
                .join(BranchDepartment, BranchDepartment.department_id == Department.id)
                .where(
                    BranchDepartment.branch_id == branch_id,
                    BranchDepartment.status == "active",
                    Department.status == "active",
                )
                .order_by(Department.name)
            )
            return list(rows)

    # --- staff ---

    async def catalogue(self, principal: StaffPrincipal) -> Catalogue:
        principal.access.authorize(Permission.ORGANISATION_READ)
        await self._entitlements.require(FEATURE)
        languages = await self._languages()
        async with UnitOfWork(self._sessions, current_tenant()) as uow:
            rows = list(
                await uow.session.scalars(select(Department).order_by(Department.name, Department.id))
            )
            views = await _views(uow.session, rows, languages)
            adopted = {row.specialty_code for row in rows if row.specialty_code}
            specialties = (
                await uow.session.execute(
                    select(self._specialties.c.code, self._specialties.c.name).order_by(
                        self._specialties.c.name
                    )
                )
            ).all()
        starter = [Specialty(code, name) for code, name in specialties if code not in adopted]
        return Catalogue(views, starter)

    async def create(
        self, principal: StaffPrincipal, details: Mapping[str, Any], origin: Origin, *, idempotency_key: str
    ) -> CreatedDepartment:
        """A department of the catalogue, adopted from the starter list when `specialty_code` names one."""
        principal.access.authorize(Permission.DEPARTMENTS_MANAGE, HOSPITAL)
        await self._entitlements.require(FEATURE)
        branch_ids = tuple(details.get("branch_ids", ()))
        for branch_id in branch_ids:
            principal.access.authorize(Permission.DEPARTMENTS_MANAGE, Place(branch_id))
        languages = await self._languages()
        actor = f"staff:{principal.user_id}"
        scope = f"{actor}:POST /departments"  # backend LLD 6.6
        async with UnitOfWork(self._sessions, current_tenant()) as uow:
            replay = await claim(
                uow.session, scope=scope, key=idempotency_key, actor=actor, body=dict(details)
            )
            if replay is not None and replay.resource_id is not None:
                stored = await uow.session.get(Department, replay.resource_id)
                if stored is None:  # deleted since the first request
                    raise NotFound()
                [view] = await _views(uow.session, [stored], languages)
                return CreatedDepartment(view, replayed=True)
            specialty = await self._specialty(uow.session, details.get("specialty_code"))
            name = details.get("name") or (specialty.name if specialty else None)
            code = details.get("code") or (specialty.code if specialty else None)
            problems = []
            if details.get("specialty_code") and specialty is None:
                problems.append(_UNKNOWN_SPECIALTY)
            if not name:
                problems.append(FieldProblem("/name", "required", "Enter the department's name."))
            if not code:
                problems.append(FieldProblem("/code", "required", "Enter a short code."))
            elif await uow.session.scalar(select(Department.id).where(Department.code == code)):
                problems.append(_CODE_TAKEN)
            await self._known_branches(uow.session, principal, branch_ids, origin)
            if problems:
                raise ValidationProblem("Some department details are not valid. Nothing was saved.", problems)
            row = Department(
                code=code,
                name=name,
                specialty_code=specialty.code if specialty else None,
                is_emergency=bool(details.get("is_emergency", False)),
                created_by=principal.user_id,
                updated_by=principal.user_id,
            )
            uow.session.add(row)
            await _flush(uow.session)
            for branch_id in branch_ids:
                uow.session.add(
                    BranchDepartment(branch_id=branch_id, department_id=row.id, created_by=principal.user_id)
                )
            linked = await _link_matching_doctors(uow.session, row)
            await uow.session.flush()
            await complete(
                uow.session,
                scope=scope,
                key=idempotency_key,
                status=201,
                resource_type="department",
                resource_id=row.id,
            )
            self._audit(
                uow, principal, origin, "department.created", row, {}, _state(row, branch_ids), linked=linked
            )
            await uow.session.refresh(row)
            [view] = await _views(uow.session, [row], languages)
        self._settings.invalidate(current_tenant().tenant_id)
        return CreatedDepartment(view, replayed=False)

    async def update(
        self,
        principal: StaffPrincipal,
        department_id: UUID,
        expected_version: int,
        changes: Mapping[str, Any],
        origin: Origin,
    ) -> DepartmentView:
        """Rename, deactivate or reactivate, switch branches on or off, and set names in other languages."""
        principal.access.authorize(Permission.DEPARTMENTS_MANAGE)
        await self._entitlements.require(FEATURE)
        languages = await self._languages()
        async with UnitOfWork(self._sessions, current_tenant()) as uow:
            row = await self._find(uow.session, principal, department_id, origin)
            if row.version != expected_version:
                raise PreconditionFailed(
                    "This department was changed meanwhile. Please reload it and try again."
                )
            touches_catalogue = any(key in changes for key in ("name", "is_emergency", "status", "names"))
            if touches_catalogue:
                principal.access.authorize(Permission.DEPARTMENTS_MANAGE, HOSPITAL)
            current = set(
                await uow.session.scalars(
                    select(BranchDepartment.branch_id).where(
                        BranchDepartment.department_id == row.id, BranchDepartment.status == "active"
                    )
                )
            )
            wanted = set(changes["branch_ids"]) if "branch_ids" in changes else current
            for branch_id in wanted ^ current:
                principal.access.authorize(Permission.DEPARTMENTS_MANAGE, Place(branch_id))
            await self._known_branches(uow.session, principal, tuple(wanted - current), origin)
            before = _state(row, tuple(sorted(current)))
            for key in ("name", "is_emergency", "status"):
                if key in changes:
                    setattr(row, key, changes[key])
            await self._switch(uow.session, principal, row.id, current, wanted)
            await self._set_names(uow.session, principal, row.id, changes.get("names", {}), languages)
            after = _state(row, tuple(sorted(wanted)))
            if before == after and not changes.get("names"):
                [view] = await _views(uow.session, [row], languages)
                return view
            row.version += 1
            row.updated_by = principal.user_id
            linked = await _link_matching_doctors(uow.session, row) if "name" in changes else 0
            await uow.session.flush()
            action = "department.deactivated" if changes.get("status") == "inactive" else "department.updated"
            self._audit(uow, principal, origin, action, row, before, after, linked=linked)
            await uow.session.refresh(row)
            [view] = await _views(uow.session, [row], languages)
        self._settings.invalidate(current_tenant().tenant_id)
        return view

    async def delete(self, principal: StaffPrincipal, department_id: UUID, origin: Origin) -> None:
        """Only an unused department goes; one with linked doctors or bookings is DEPARTMENT_IN_USE (AC3)."""
        principal.access.authorize(Permission.DEPARTMENTS_MANAGE, HOSPITAL)
        await self._entitlements.require(FEATURE)
        async with UnitOfWork(self._sessions, current_tenant()) as uow:
            row = await self._find(uow.session, principal, department_id, origin)
            doctors = await _doctor_count(uow.session, row.id)
            if doctors:
                raise DepartmentInUse(
                    f"{doctors} doctors are linked to this department. Deactivate it instead.",
                    doctors=doctors,
                )
            before = _state(row, ())
            await uow.session.execute(
                delete(BranchDepartment).where(BranchDepartment.department_id == row.id)
            )
            await uow.session.execute(
                delete(TranslationString).where(
                    TranslationString.kind == NAME_KIND, TranslationString.message_key == name_key(row.id)
                )
            )
            await uow.session.delete(row)
            try:
                await uow.session.flush()
            except IntegrityError:
                # Schedules or appointments still name it (their foreign keys restrict the delete).
                raise DepartmentInUse(
                    "Bookings or schedules use this department. Deactivate it instead.", doctors=0
                ) from None
            self._audit(uow, principal, origin, "department.deleted", row, before, {})
        self._settings.invalidate(current_tenant().tenant_id)

    async def mapping_review(self, principal: StaffPrincipal) -> list[Unmatched]:
        """Doctors with a specialty that matches no department and no department of their own (AC2)."""
        principal.access.authorize(Permission.ORGANISATION_READ)
        await self._entitlements.require(FEATURE)
        async with UnitOfWork(self._sessions, current_tenant()) as uow:
            names = select(func.lower(Department.name))
            linked = select(DoctorDepartment.doctor_id)
            rows = await uow.session.execute(
                select(Doctor.id, Doctor.name, Doctor.specialty)
                .where(
                    Doctor.active.is_(True),
                    func.length(func.trim(Doctor.specialty)) > 0,
                    func.lower(func.trim(Doctor.specialty)).not_in(names),
                    Doctor.id.not_in(linked),
                )
                .order_by(Doctor.specialty, Doctor.name)
            )
            return [Unmatched(row.id, row.name, row.specialty) for row in rows]

    async def link_doctor(
        self, principal: StaffPrincipal, department_id: UUID, doctor_id: UUID, origin: Origin
    ) -> DepartmentView:
        """A person's decision from the mapping review: this doctor belongs to this department."""
        principal.access.authorize(Permission.DEPARTMENTS_MANAGE, HOSPITAL)
        await self._entitlements.require(FEATURE)
        languages = await self._languages()
        async with UnitOfWork(self._sessions, current_tenant()) as uow:
            row = await self._find(uow.session, principal, department_id, origin)
            if await uow.session.get(Doctor, doctor_id) is None:
                self._denied(principal, origin, "doctor")
                raise NotFound()
            primary = not await uow.session.scalar(
                select(func.count())
                .select_from(DoctorDepartment)
                .where(DoctorDepartment.doctor_id == doctor_id)
            )
            exists = await uow.session.get(DoctorDepartment, (doctor_id, row.id))
            if exists is None:
                uow.session.add(
                    DoctorDepartment(doctor_id=doctor_id, department_id=row.id, is_primary=primary)
                )
                row.version += 1
                row.updated_by = principal.user_id
                await uow.session.flush()
                record_change(
                    uow.session,
                    actor_id=principal.user_id,
                    action="department.doctor_linked",
                    entity="department",
                    entity_id=row.id,
                    before={},
                    after={"doctor_id": doctor_id},
                    origin=origin,
                    details={"doctor_id": str(doctor_id)},
                )
                await uow.session.refresh(row)
            [view] = await _views(uow.session, [row], languages)
        return view

    # --- helpers ---

    async def _languages(self) -> tuple[str, ...]:
        hospital = await self._settings.get()
        return hospital.enabled_languages

    async def _specialty(self, session: AsyncSession, code: object) -> Specialty | None:
        if not isinstance(code, str) or not code:
            return None
        row = (
            await session.execute(
                select(self._specialties.c.code, self._specialties.c.name).where(
                    self._specialties.c.code == code
                )
            )
        ).one_or_none()
        return None if row is None else Specialty(row.code, row.name)

    async def _find(
        self, session: AsyncSession, principal: StaffPrincipal, department_id: UUID, origin: Origin
    ) -> Department:
        row = await session.scalar(select(Department).where(Department.id == department_id).with_for_update())
        if row is None:
            self._denied(principal, origin, "department")
            raise NotFound()
        return row

    async def _known_branches(
        self, session: AsyncSession, principal: StaffPrincipal, branch_ids: Iterable[UUID], origin: Origin
    ) -> None:
        wanted = set(branch_ids)
        if not wanted:
            return
        found = set(await session.scalars(select(Branch.id).where(Branch.id.in_(wanted))))
        if found != wanted:
            self._denied(principal, origin, "branch")
            raise NotFound()

    def _denied(self, principal: StaffPrincipal, origin: Origin, entity: str) -> None:
        self._security_log(
            "security.cross_tenant_denied", entity=entity, actor=str(principal.user_id), client_ip=origin.ip
        )

    @staticmethod
    async def _switch(
        session: AsyncSession,
        principal: StaffPrincipal,
        department_id: UUID,
        current: set[UUID],
        wanted: set[UUID],
    ) -> None:
        rows = {
            row.branch_id: row
            for row in await session.scalars(
                select(BranchDepartment).where(BranchDepartment.department_id == department_id)
            )
        }
        for branch_id in wanted - current:
            row = rows.get(branch_id)
            if row is None:
                session.add(
                    BranchDepartment(
                        branch_id=branch_id, department_id=department_id, created_by=principal.user_id
                    )
                )
            else:
                row.status, row.version, row.updated_by = "active", row.version + 1, principal.user_id
        for branch_id in current - wanted:
            row = rows[branch_id]
            row.status, row.version, row.updated_by = "inactive", row.version + 1, principal.user_id

    @staticmethod
    async def _set_names(
        session: AsyncSession,
        principal: StaffPrincipal,
        department_id: UUID,
        names: Mapping[str, str],
        languages: Sequence[str],
    ) -> None:
        """A name typed by staff is approved by that person; an empty name removes the language's name."""
        problems = [
            FieldProblem(f"/names/{locale}", "not_enabled", "Turn this language on in settings first.")
            for locale in names
            if locale not in languages or locale == ENGLISH
        ]
        if problems:
            raise ValidationProblem("Some names are for languages the hospital does not use.", problems)
        key = name_key(department_id)
        for locale, value in names.items():
            current = await session.scalar(
                select(TranslationString).where(
                    TranslationString.kind == NAME_KIND,
                    TranslationString.message_key == key,
                    TranslationString.locale == locale,
                    TranslationString.status == "approved",
                )
            )
            if current is not None:
                current.status, current.version, current.updated_by = (
                    "retired",
                    current.version + 1,
                    principal.user_id,
                )
                await session.flush()
            if value:
                session.add(
                    TranslationString(
                        kind=NAME_KIND,
                        message_key=key,
                        locale=locale,
                        text_value=value,
                        status="approved",
                        approved_by=principal.user_id,
                        approved_at=func.now(),
                        created_by=principal.user_id,
                        updated_by=principal.user_id,
                    )
                )

    @staticmethod
    def _audit(
        uow: UnitOfWork,
        principal: StaffPrincipal,
        origin: Origin,
        action: str,
        row: Department,
        before: Mapping[str, object],
        after: Mapping[str, object],
        *,
        linked: int = 0,
    ) -> None:
        record_change(
            uow.session,
            actor_id=principal.user_id,
            action=action,
            entity="department",
            entity_id=row.id,
            before=before,
            after=after,
            origin=origin,
            details={"status": row.status, "doctors_linked": linked},
        )
        uow.outbox.add(
            DomainEvent.of(
                TENANT_SETTINGS_CHANGED,
                row.id,
                {"scope": "tenant", "target_id": row.id, "section": "departments"},
            )
        )


def _state(row: Department, branch_ids: Sequence[UUID]) -> dict[str, object]:
    return {
        "name": row.name,
        "code": row.code,
        "is_emergency": row.is_emergency,
        "status": row.status,
        "branch_ids": sorted(str(each) for each in branch_ids),
    }


async def _flush(session: AsyncSession) -> None:
    try:
        await session.flush()
    except IntegrityError as exc:
        if "uq_departments_tenant_id_code" in str(exc.orig):
            raise ValidationProblem(
                "Some department details are not valid. Nothing was saved.", [_CODE_TAKEN]
            ) from None
        raise


async def _doctor_count(session: AsyncSession, department_id: UUID) -> int:
    count = await session.scalar(
        select(func.count())
        .select_from(DoctorDepartment)
        .where(DoctorDepartment.department_id == department_id)
    )
    return count or 0


async def _link_matching_doctors(session: AsyncSession, row: Department) -> int:
    """Links doctors whose specialty equals the department's name in any letter case (AC2); never guesses."""
    doctors = list(
        await session.scalars(
            select(Doctor.id).where(
                func.lower(func.trim(Doctor.specialty)) == row.name.strip().lower(),
                Doctor.id.not_in(
                    select(DoctorDepartment.doctor_id).where(DoctorDepartment.department_id == row.id)
                ),
            )
        )
    )
    with_primary = set(
        await session.scalars(
            select(DoctorDepartment.doctor_id).where(
                DoctorDepartment.doctor_id.in_(doctors), DoctorDepartment.is_primary.is_(True)
            )
        )
    )
    for doctor_id in doctors:
        session.add(
            DoctorDepartment(
                doctor_id=doctor_id, department_id=row.id, is_primary=doctor_id not in with_primary
            )
        )
    return len(doctors)


async def _approved_names(
    session: AsyncSession, department_ids: Sequence[UUID], locales: set[str]
) -> dict[tuple[UUID, str], str]:
    keys = {name_key(each): each for each in department_ids}
    if not keys or not locales:
        return {}
    rows = await session.execute(
        select(TranslationString.message_key, TranslationString.locale, TranslationString.text_value).where(
            TranslationString.kind == NAME_KIND,
            TranslationString.status == "approved",
            TranslationString.message_key.in_(keys),
            TranslationString.locale.in_(locales),
        )
    )
    return {(keys[row.message_key], row.locale): row.text_value for row in rows}


async def _views(
    session: AsyncSession, rows: Sequence[Department], languages: Sequence[str]
) -> list[DepartmentView]:
    ids = [row.id for row in rows]
    if not ids:
        return []
    branches: dict[UUID, list[UUID]] = {}
    for department_id, branch_id in await session.execute(
        select(BranchDepartment.department_id, BranchDepartment.branch_id)
        .where(BranchDepartment.department_id.in_(ids), BranchDepartment.status == "active")
        .order_by(BranchDepartment.branch_id)
    ):
        branches.setdefault(department_id, []).append(branch_id)
    counted = await session.execute(
        select(DoctorDepartment.department_id, func.count().label("doctors"))
        .where(DoctorDepartment.department_id.in_(ids))
        .group_by(DoctorDepartment.department_id)
    )
    doctors = {row.department_id: row.doctors for row in counted}
    others = {locale for locale in languages if locale != ENGLISH}
    names = await _approved_names(session, ids, others)
    return [
        DepartmentView(
            row.id,
            row.code,
            row.name,
            row.specialty_code,
            row.is_emergency,
            row.status,
            tuple(branches.get(row.id, ())),
            doctors.get(row.id, 0),
            {locale: names[(row.id, locale)] for locale in sorted(others) if (row.id, locale) in names},
            tuple(locale for locale in sorted(others) if (row.id, locale) not in names),
            row.version,
            row.updated_at,
        )
        for row in rows
    ]
