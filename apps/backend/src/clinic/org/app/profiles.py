"""Doctor profiles: edit, second-person publish and the recorded registration check (E09-S01-T02; backend
LLD 7.3 doctors; rules in `org.domain.profile`).

A doctor is found only through the caller's reach (`doctors_within`); any other id, another tenant's included,
is 404 and logged as `security.cross_tenant_denied`. A change is felt at every branch the doctor works at, so
it needs the permission at each of them. Every write is audited as `doctor.profile_published` (edit and
publish, E09-S01-AC6) or `doctor.registration_checked`, with hashes of the values, never the values, and is
announced as `doctor.changed` in the same transaction.

Bios (E09-S05): `draft_bio` asks the guarded AI task for a draft from the structured fields only and returns
it labelled, recording only when it was issued (revision 0045): nothing a patient sees changes. The admin
edits the text into the profile like any other field; a changed, non-empty bio saved after a draft was issued
is marked AI-assisted in that edit, so the mark goes through the profile version and the second person's
publish, who approves the bio (approver and time stored). Clearing the bio keeps the mark; only an explicit
edit with `bio_ai_assisted` false removes it, audited like any edit, and only from the text current then:
the time of the last draft is kept across a removal and a publish, so any later changed bio is marked again
(security review: else a removed label, a publish and the old draft pasted back would show it unlabelled).
Patient pages show only an approved bio.

The mark cannot be dropped in the edit that brings a new text after a draft (security review, 24 Dec 2026):
the bio is set first, so a pasted draft is marked, and `bio_ai_assisted` false with a changed bio while a
draft is recorded is 409 `ai_label_with_new_bio`. A removal in its own edit is recorded (revision 0051) and
shown to the publisher as "AI label removed since the last publish" until they publish.
"""

from collections.abc import Callable, Mapping
from dataclasses import dataclass
from datetime import datetime, time
from typing import Any, Final
from uuid import UUID

import structlog
from sqlalchemy import exists, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from clinic.assistant.contracts import AiTask, AiTasks
from clinic.assistant.contracts import AiTaskInput as AiInput
from clinic.assistant.domain.errors import AiDisabled
from clinic.db.models import AuditLog, Doctor, DoctorSchedule
from clinic.identity.app.access import Place, StaffPrincipal
from clinic.identity.domain.permissions import Permission
from clinic.org.domain.bio import DRAFT_LABEL, SYSTEM, BioFacts, bio_grounded, parse_bio
from clinic.org.domain.claims_check import BannedClaimsError, find_claims
from clinic.org.domain.errors import SegregationOfDutiesError
from clinic.org.domain.profile import LANGUAGE_TAG, PUBLISHABLE, REGISTRATION_FIELDS, slug_for
from clinic.org.infra.models import Branch, Department, DoctorBranch, DoctorDepartment
from clinic.services.staff_places import doctors_within
from clinic.shared.db.unit_of_work import SessionSource, UnitOfWork
from clinic.shared.errors import (
    Conflict,
    FieldProblem,
    Forbidden,
    NotFound,
    PreconditionFailed,
    ProviderUnavailable,
    ValidationProblem,
)
from clinic.shared.events import DOCTOR_CHANGED
from clinic.shared.origin import Origin
from clinic.shared.outbox import DomainEvent
from clinic.shared.ports import AuditEntry, AuditWriter
from clinic.shared.tenancy import current_tenant

log = structlog.get_logger(__name__)

TEXT_FIELDS: Final = ("qualifications", "registration_council", "registration_number", "hpr_id", "specialty")
HPR_UNIQUE: Final = "ux_doctors_tenant_hpr"
BIO_TASK: Final = AiTask(
    name="bio_draft",
    purpose="draft",
    route="draft",
    system=SYSTEM,
    patient_text=False,
    grounding=bio_grounded,
)
DRAFT_UNAVAILABLE: Final = "Draft not available, try again."
AI_LABEL_WITH_NEW_BIO: Final = (
    "A new bio written after an AI draft keeps the AI-assisted label. Save the bio first, then remove the "
    "label in a separate edit if a person wrote it."
)
LANGUAGE_NAMES: Final = {
    "en": "English", "hi": "Hindi", "kn": "Kannada", "ta": "Tamil", "te": "Telugu", "ml": "Malayalam",
    "mr": "Marathi", "bn": "Bengali", "gu": "Gujarati", "pa": "Punjabi", "or": "Odia", "ur": "Urdu",
}  # fmt: skip
# Revision 0036: who last entered each registration value; a check never clears them.
ENTERED_BY: Final = {
    "registration_council": "registration_council_entered_by",
    "registration_number": "registration_number_entered_by",
    "hpr_id": "hpr_id_entered_by",
}


def return_to_draft(doctor: Doctor, editor: UUID, now: datetime, *, clear_check: bool) -> None:
    """The one transition of every profile edit, the Phase 1 admin edit of name and specialty included: the
    profile leaves the patient pages until someone who did not edit it since the last publish publishes it.
    `clear_check` when a registration value or the name changed, so the badge no longer applies. The check
    also ends when its checker edits: the checker and the last editor are never one person (0011's
    ck_doctors_registration_check)."""
    if clear_check or doctor.registration_checked_by == editor:
        doctor.registration_checked_by = None
        doctor.registration_checked_at = None
        doctor.registration_check_register = None
    doctor.profile_status = "draft"
    doctor.profile_published_by = None
    doctor.profile_published_at = None
    doctor.profile_submitted_by = editor
    doctor.profile_submitted_at = now
    if editor not in doctor.profile_editors:
        doctor.profile_editors = [*doctor.profile_editors, editor]
    doctor.updated_by = editor
    doctor.version += 1


def _set_bio(doctor: Doctor, value: object) -> None:
    """A changed bio needs approval again, and is AI-assisted when a draft was issued since the mark was last
    removed. The same text saved again changes nothing, so it is no edit."""
    text = (value.strip() if isinstance(value, str) else "") or None
    if text == doctor.bio:
        return
    doctor.bio = text
    doctor.bio_status = "draft"
    doctor.bio_approved_by = None
    doctor.bio_approved_at = None
    if text is not None and doctor.bio_draft_issued_at is not None:
        doctor.bio_ai_assisted = True


def _unmark_bio(doctor: Doctor) -> None:
    """The explicit removal of the AI-assisted mark from the current text only: the draft stays recorded, so
    the next changed bio is marked again."""
    doctor.bio_ai_assisted = False


def _enterers(doctor: Doctor) -> list[UUID | None]:
    """The enterer of each stored registration value; None marks a value nobody is known to have entered. Not
    profile_editors: a publish empties it, and an entered value stays someone's entry."""
    return [getattr(doctor, ENTERED_BY[name]) for name in REGISTRATION_FIELDS if getattr(doctor, name)]


async def _name_enterers(session: AsyncSession, doctor: Doctor) -> list[UUID]:
    """Who may have typed the name, which the check vouches for together with the number. When 0036 found no
    single enterer, everyone who created the doctor (its create audit rows and created_by) or sent anything
    in the doctor's details."""
    if doctor.name_entered_by is not None:
        return [doctor.name_entered_by]
    actors = await session.scalars(
        select(AuditLog.actor_id)
        .where(
            AuditLog.actor_type == "staff",
            AuditLog.action.in_(("doctor.create", "doctor.update")),
            AuditLog.args_json["doctor_id"].astext == str(doctor.id),
        )
        .distinct()
    )
    found = [UUID(actor) for actor in actors if actor]
    return [*found, doctor.created_by] if doctor.created_by is not None else found


@dataclass(frozen=True, slots=True)
class BioDraft:
    en: str
    hi: str
    label: str  # "AI-generated draft" until a person edits and publishes it (AC1)


@dataclass(frozen=True, slots=True)
class OpdHours:
    branch_id: UUID
    weekday: int
    start: time
    end: time


@dataclass(frozen=True, slots=True)
class BranchRoom:
    branch_id: UUID
    room: str | None  # where the doctor sees patients at this branch (D-96)


@dataclass(frozen=True, slots=True)
class ProfileView:
    id: UUID
    name: str
    specialty: str
    qualifications: str | None
    registration_council: str | None
    registration_number: str | None
    hpr_id: str | None
    languages: list[str]
    branch_ids: list[UUID]
    department_id: UUID | None
    opd_hours: list[OpdHours]
    rooms: list[BranchRoom]
    status: str
    slug: str | None
    edited_by_you: bool  # edited since the last publish, so may not publish (SEGREGATION_OF_DUTIES)
    registration_entered_by_you: (
        bool  # entered the name or a stored registration value, or made the last edit: may not check
    )
    published_at: datetime | None
    registration_checked: bool  # only then the badge 'Registration checked by the hospital' (AC3)
    registration_checked_at: datetime | None
    registration_check_register: str | None
    bio: str | None
    bio_status: str
    bio_ai_assisted: bool
    bio_ai_unmarked_at: datetime | None  # the AI label was removed since the last publish
    version: int


class DoctorProfiles:
    def __init__(
        self,
        router: SessionSource,
        audit: AuditWriter,
        clock: Callable[[], datetime],
        *,
        security_log: Callable[..., Any] | None = None,
        tasks: AiTasks | None = None,
    ) -> None:
        self._router = router
        self._audit = audit
        self._clock = clock
        self._security_log = security_log or log.warning
        self._tasks = tasks

    async def read(self, principal: StaffPrincipal, doctor_id: UUID, origin: Origin) -> ProfileView:
        async with UnitOfWork(self._router, current_tenant()) as uow:
            doctor = await self._doctor(uow.session, principal, Permission.DOCTORS_READ, doctor_id, origin)
            return await _view(uow.session, doctor, principal)

    async def change(
        self,
        principal: StaffPrincipal,
        doctor_id: UUID,
        expected_version: int,
        changes: Mapping[str, Any],
        origin: Origin,
    ) -> ProfileView:
        """Saves as draft (AC1): a published profile leaves the patient pages until someone else publishes."""
        _check_languages(changes.get("languages"))
        try:
            async with UnitOfWork(self._router, current_tenant()) as uow:
                session = uow.session
                doctor = await self._whole_doctor(
                    session, principal, Permission.DOCTORS_MANAGE, doctor_id, origin
                )
                if doctor.version != expected_version:
                    raise PreconditionFailed("Someone else changed this profile. Reload it and try again.")
                before = _facts(doctor)
                for name in TEXT_FIELDS:
                    if name in changes:
                        value = changes[name]
                        setattr(
                            doctor, name, value.strip() if isinstance(value, str) and value.strip() else None
                        )
                if "bio" in changes:
                    _set_bio(doctor, changes["bio"])
                if changes.get("bio_ai_assisted") is False:
                    if doctor.bio != before["bio"] and doctor.bio_draft_issued_at is not None:
                        raise Conflict(AI_LABEL_WITH_NEW_BIO, reason="ai_label_with_new_bio")
                    if doctor.bio_ai_assisted:
                        _unmark_bio(doctor)
                        doctor.bio_ai_unmarked_at = self._clock()
                if doctor.specialty is None:
                    raise ValidationProblem(
                        "The specialty is required.",
                        [FieldProblem("/specialty", "required", "Enter a specialty.")],
                    )
                if "languages" in changes:
                    doctor.languages = list(dict.fromkeys(changes["languages"] or ()))
                moved = changes.get("branch_ids") is not None and await self._set_branches(
                    session, principal, doctor, set(changes["branch_ids"])
                )
                after = _facts(doctor)
                if not moved and after == before:
                    # A save that changes no value is no edit: nobody joins the editors (security review).
                    return await _view(session, doctor, principal)
                entered = [name for name in REGISTRATION_FIELDS if before[name] != after[name]]
                for name in entered:
                    setattr(doctor, ENTERED_BY[name], principal.user_id)
                now = self._clock()
                return_to_draft(doctor, principal.user_id, now, clear_check=bool(entered))
                await session.flush()
                self._announce(uow, doctor, now)
                self._audit.write(session, _published(doctor, before, "edited", sorted(changes), origin))
                return await _view(session, doctor, principal)
        except IntegrityError as error:
            if HPR_UNIQUE not in str(error.orig):
                raise
            raise Conflict("Another doctor already has this HPR ID.", reason="hpr_id_taken") from None

    async def set_room(
        self, principal: StaffPrincipal, doctor_id: UUID, branch_id: UUID, room: str | None, origin: Origin
    ) -> ProfileView:
        """The room where the doctor sees patients at one branch, or none (D-96). Call next puts it on the
        token for the waiting-hall screens. The patient pages do not show it, so the profile stays as
        published. A branch outside the caller's reach, or one the doctor does not work at, is 404."""
        async with UnitOfWork(self._router, current_tenant()) as uow:
            session = uow.session
            doctor = await self._doctor(session, principal, Permission.DOCTORS_MANAGE, doctor_id, origin)
            row = None
            if principal.access.reaches(Permission.DOCTORS_MANAGE, Place(branch_id)):
                row = await session.scalar(
                    select(DoctorBranch)
                    .where(
                        DoctorBranch.doctor_id == doctor.id,
                        DoctorBranch.branch_id == branch_id,
                        DoctorBranch.status == "active",
                    )
                    .with_for_update()
                )
            if row is None:
                raise NotFound("The doctor does not work at this branch.")
            if row.room != room:
                before, row.room = row.room, room
                await session.flush()
                self._audit.write(
                    session,
                    AuditEntry(
                        action="doctor.room_set",
                        entity_type="doctor",
                        entity_id=str(doctor.id),
                        branch_id=branch_id,
                        before={"room": before},
                        after={"room": room},
                        args={"doctor_id": str(doctor.id), "branch_id": str(branch_id)},
                        ip=origin.ip,
                        user_agent=origin.user_agent,
                    ),
                )
            return await _view(session, doctor, principal)

    async def publish(
        self, principal: StaffPrincipal, doctor_id: UUID, expected_version: int, origin: Origin
    ) -> ProfileView:
        """Someone who did not edit the profile since its last publish, with `profile.publish`, approves the
        version they read (AC1)."""
        async with UnitOfWork(self._router, current_tenant()) as uow:
            session = uow.session
            doctor = await self._whole_doctor(
                session, principal, Permission.PROFILE_PUBLISH, doctor_id, origin
            )
            _reviewed(doctor, expected_version)
            if doctor.profile_status == "published":
                return await _view(session, doctor, principal)
            if doctor.profile_status not in PUBLISHABLE or doctor.profile_submitted_by is None:
                raise Conflict("Complete the profile before it is published.", reason="profile_incomplete")
            if principal.user_id in (*doctor.profile_editors, doctor.profile_submitted_by):
                raise SegregationOfDutiesError(
                    "Someone who did not edit this profile since it was last published must publish it."
                )
            claims = find_claims(
                {"specialty": doctor.specialty, "qualifications": doctor.qualifications, "bio": doctor.bio}
            )
            if claims:  # E09-S06-AC1
                raise BannedClaimsError(claims)
            before = _facts(doctor)
            now = self._clock()
            if doctor.slug is None:
                doctor.slug = await _free_slug(session, doctor)
            doctor.profile_status = "published"
            doctor.profile_published_by = principal.user_id
            doctor.profile_published_at = now
            doctor.profile_editors = []  # the publish approves the whole current profile
            if doctor.bio is not None and doctor.bio_status != "approved":  # E09-S05-AC3
                doctor.bio_status = "approved"
                doctor.bio_approved_by = principal.user_id
                doctor.bio_approved_at = now
            doctor.bio_ai_unmarked_at = None  # the publisher saw the removal and approved it
            doctor.version += 1
            await session.flush()
            self._announce(uow, doctor, now)
            self._audit.write(session, _published(doctor, before, "published", [], origin))
            return await _view(session, doctor, principal)

    async def draft_bio(self, principal: StaffPrincipal, doctor_id: UUID, origin: Origin) -> BioDraft:
        """No transaction stays open across the model call: the fields are read in one, the mark set in
        another. An ungrounded draft is asked for once more (AC2)."""
        if self._tasks is None:
            raise ProviderUnavailable(DRAFT_UNAVAILABLE)
        async with UnitOfWork(self._router, current_tenant()) as uow:
            doctor = await self._whole_doctor(
                uow.session, principal, Permission.DOCTORS_MANAGE, doctor_id, origin
            )
            department = await uow.session.scalar(
                select(Department.name)
                .join(DoctorDepartment, DoctorDepartment.department_id == Department.id)
                .where(DoctorDepartment.doctor_id == doctor.id, DoctorDepartment.is_primary)
            )
            facts = BioFacts(
                name=doctor.name,
                specialty=doctor.specialty,
                department=department,
                qualifications=doctor.qualifications,
                languages=tuple(LANGUAGE_NAMES.get(tag.split("-")[0], tag) for tag in doctor.languages or ()),
                consult_modes=tuple(mode.replace("_", " ") for mode in doctor.consult_modes or ()),
            )
        inputs = AiInput(text=facts.prompt(), evidence=facts.evidence())
        result = await self._tasks.run(BIO_TASK, inputs)
        if result.outcome == "ungrounded":
            result = await self._tasks.run(BIO_TASK, inputs)
        if result.outcome == "ai_off":
            raise AiDisabled()
        if result.outcome == "ungrounded":
            raise Conflict(
                "The draft stated facts the profile does not hold. Please write the bio yourself.",
                reason="bio_draft_ungrounded",
            )
        bio = parse_bio(result.text) if result.ok and result.text is not None else None
        if bio is None:
            log.info("bio_draft_unavailable", outcome=result.outcome)
            raise ProviderUnavailable(DRAFT_UNAVAILABLE)
        async with UnitOfWork(self._router, current_tenant()) as uow:
            doctor = await self._whole_doctor(
                uow.session, principal, Permission.DOCTORS_MANAGE, doctor_id, origin
            )
            # Only the issue is recorded: the mark comes with the bio saved from it (_set_bio).
            doctor.bio_draft_issued_at = self._clock()
            self._audit.write(
                uow.session,
                AuditEntry(
                    action="doctor.bio_drafted",
                    entity_type="doctor",
                    entity_id=str(doctor.id),
                    args={
                        "doctor_id": str(doctor.id),
                        "model": result.model,
                        "prompt_version": result.prompt_version or "code:bio_draft",
                    },
                    ip=origin.ip,
                    user_agent=origin.user_agent,
                ),
            )
        return BioDraft(bio.en, bio.hi, DRAFT_LABEL)

    async def check_registration(
        self,
        principal: StaffPrincipal,
        doctor_id: UUID,
        expected_version: int,
        register: str,
        origin: Origin,
    ) -> ProfileView:
        """Records who checked the numbers on which public register and when (AC3). SlotSense never checks
        an HPR ID itself; the badge only says that a person at the hospital did, and that person neither
        entered the number nor made the last edit."""
        async with UnitOfWork(self._router, current_tenant()) as uow:
            session = uow.session
            doctor = await self._whole_doctor(
                session, principal, Permission.PROFILE_PUBLISH, doctor_id, origin
            )
            _reviewed(doctor, expected_version)
            if doctor.registration_number is None and doctor.hpr_id is None:
                raise Conflict("Enter the registration number or HPR ID first.", reason="no_registration")
            enterers = _enterers(doctor)
            if None in enterers:
                raise Conflict(
                    "Nobody is recorded as having entered part of this registration. Enter it again, then "
                    "ask someone else to check it.",
                    reason="registration_not_entered",
                )
            names = await _name_enterers(session, doctor)
            if principal.user_id in (*enterers, *names, doctor.profile_submitted_by):
                raise SegregationOfDutiesError(
                    "Someone other than the person who entered the number or last edited the profile must "
                    "check it."
                )
            before = _facts(doctor)
            now = self._clock()
            doctor.registration_checked_by = principal.user_id
            doctor.registration_checked_at = now
            doctor.registration_check_register = register.strip()
            doctor.version += 1
            await session.flush()
            self._announce(uow, doctor, now)
            self._audit.write(
                session,
                AuditEntry(
                    action="doctor.registration_checked",
                    entity_type="doctor",
                    entity_id=str(doctor.id),
                    before=before,
                    after=_facts(doctor),
                    args={"doctor_id": str(doctor.id)},
                    ip=origin.ip,
                    user_agent=origin.user_agent,
                ),
            )
            return await _view(session, doctor, principal)

    async def _doctor(
        self,
        session: AsyncSession,
        principal: StaffPrincipal,
        permission: Permission,
        doctor_id: UUID,
        origin: Origin,
        *,
        lock: bool = False,
    ) -> Doctor:
        reach = principal.access.authorize(permission)
        query = select(Doctor).where(Doctor.id == doctor_id, doctors_within(reach))
        doctor = await session.scalar(query.with_for_update() if lock else query)
        if doctor is None:
            self._security_log(
                "security.cross_tenant_denied",
                entity="doctor",
                actor=str(principal.user_id),
                client_ip=origin.ip,
            )
            raise NotFound("Doctor not found.")
        return doctor

    async def _whole_doctor(
        self,
        session: AsyncSession,
        principal: StaffPrincipal,
        permission: Permission,
        doctor_id: UUID,
        origin: Origin,
    ) -> Doctor:
        """Locked; the profile is shown for every branch the doctor works at, so each must be in reach."""
        doctor = await self._doctor(session, principal, permission, doctor_id, origin, lock=True)
        for branch_id in await _branch_ids(session, doctor.id):
            if not principal.access.reaches(permission, Place(branch_id)):
                raise Forbidden("This doctor also works at a branch that you do not manage.")
        return doctor

    async def _set_branches(
        self, session: AsyncSession, principal: StaffPrincipal, doctor: Doctor, wanted: set[UUID]
    ) -> bool:
        """True when the doctor's branches changed."""
        if not wanted:
            raise ValidationProblem(
                "A doctor works at one branch at least.",
                [FieldProblem("/branch_ids", "required", "Choose at least one branch.")],
            )
        rows = {
            row.branch_id: row
            for row in await session.scalars(select(DoctorBranch).where(DoctorBranch.doctor_id == doctor.id))
        }
        current = {branch_id for branch_id, row in rows.items() if row.status == "active"}
        for branch_id in wanted ^ current:
            if not principal.access.reaches(Permission.DOCTORS_MANAGE, Place(branch_id)):
                raise NotFound("Branch not found.")
        added = wanted - current
        if added:
            usable = set(
                await session.scalars(
                    select(Branch.id).where(Branch.id.in_(added), Branch.status != "inactive")
                )
            )
            if usable != added:
                raise NotFound("Branch not found.")
        for branch_id in current - wanted:
            rostered = await session.scalar(
                select(
                    exists().where(
                        DoctorSchedule.doctor_id == doctor.id, DoctorSchedule.branch_id == branch_id
                    )
                )
            )
            if rostered:
                raise Conflict(
                    "The doctor has OPD hours at that branch. Remove them from the roster first.",
                    reason="opd_hours_at_branch",
                )
            rows[branch_id].status = "ended"
        for branch_id in added:
            if branch_id in rows:
                rows[branch_id].status = "active"
            else:
                session.add(DoctorBranch(doctor_id=doctor.id, branch_id=branch_id))
        return bool(added or current - wanted)

    def _announce(self, uow: UnitOfWork, doctor: Doctor, now: datetime) -> None:
        uow.outbox.add(DomainEvent.of(DOCTOR_CHANGED, doctor.id, {"doctor_id": doctor.id, "changed_at": now}))


def _check_languages(languages: object) -> None:
    if not isinstance(languages, list | tuple):
        return
    wrong = [
        FieldProblem(f"/languages/{index}", "not_a_language_tag", "Use a language tag such as hi or en-IN.")
        for index, tag in enumerate(languages)
        if not isinstance(tag, str) or not LANGUAGE_TAG.fullmatch(tag)
    ]
    if wrong:
        raise ValidationProblem("Some languages are not valid language tags.", wrong)


async def _branch_ids(session: AsyncSession, doctor_id: UUID) -> list[UUID]:
    return list(
        await session.scalars(
            select(DoctorBranch.branch_id)
            .where(DoctorBranch.doctor_id == doctor_id, DoctorBranch.status == "active")
            .order_by(DoctorBranch.branch_id)
        )
    )


async def _free_slug(session: AsyncSession, doctor: Doctor) -> str:
    wanted = slug_for(doctor.name, doctor.id, taken=False)
    taken = await session.scalar(select(exists().where(Doctor.slug == wanted, Doctor.id != doctor.id)))
    return slug_for(doctor.name, doctor.id, taken=True) if taken else wanted


def _facts(doctor: Doctor) -> dict[str, object]:
    """What the audit row hashes before and after (AuditEntry stores hashes only)."""
    return {
        "specialty": doctor.specialty,
        "qualifications": doctor.qualifications,
        "registration_council": doctor.registration_council,
        "registration_number": doctor.registration_number,
        "hpr_id": doctor.hpr_id,
        "languages": list(doctor.languages or ()),
        "status": doctor.profile_status,
        "registration_check_register": doctor.registration_check_register,
        "bio": doctor.bio,
        "bio_status": doctor.bio_status,
        "bio_ai_assisted": doctor.bio_ai_assisted,
        "bio_draft_issued": doctor.bio_draft_issued_at is not None,
    }


def _published(
    doctor: Doctor, before: dict[str, object], change: str, fields: list[str], origin: Origin
) -> AuditEntry:
    return AuditEntry(
        action="doctor.profile_published",
        entity_type="doctor",
        entity_id=str(doctor.id),
        before=before,
        after=_facts(doctor),
        args={
            "doctor_id": str(doctor.id),
            "change": change,
            "status": doctor.profile_status,
            "fields": fields,
        },
        ip=origin.ip,
        user_agent=origin.user_agent,
    )


def _reviewed(doctor: Doctor, expected_version: int) -> None:
    """An approval is of the version the approver read: checked on the locked row."""
    if doctor.version != expected_version:
        raise PreconditionFailed("This profile changed after you opened it. Reload it and review it again.")


async def _view(session: AsyncSession, doctor: Doctor, principal: StaffPrincipal) -> ProfileView:
    branch_ids = await _branch_ids(session, doctor.id)
    department_id = await session.scalar(
        select(DoctorDepartment.department_id).where(
            DoctorDepartment.doctor_id == doctor.id, DoctorDepartment.is_primary
        )
    )
    hours = await session.execute(
        select(
            DoctorSchedule.branch_id,
            DoctorSchedule.weekday,
            DoctorSchedule.start_time,
            DoctorSchedule.end_time,
        )
        .where(DoctorSchedule.doctor_id == doctor.id, DoctorSchedule.branch_id.in_(branch_ids))
        .order_by(DoctorSchedule.weekday, DoctorSchedule.start_time)
    )
    rooms = await session.execute(
        select(DoctorBranch.branch_id, DoctorBranch.room)
        .where(DoctorBranch.doctor_id == doctor.id, DoctorBranch.status == "active")
        .order_by(DoctorBranch.branch_id)
    )
    return ProfileView(
        id=doctor.id,
        name=doctor.name,
        specialty=doctor.specialty,
        qualifications=doctor.qualifications,
        registration_council=doctor.registration_council,
        registration_number=doctor.registration_number,
        hpr_id=doctor.hpr_id,
        languages=list(doctor.languages or ()),
        branch_ids=branch_ids,
        department_id=department_id,
        opd_hours=[OpdHours(row[0], row[1], row[2], row[3]) for row in hours if row[0] is not None],
        rooms=[BranchRoom(branch_id, room) for branch_id, room in rooms],
        status=doctor.profile_status,
        slug=doctor.slug,
        edited_by_you=principal.user_id in (*doctor.profile_editors, doctor.profile_submitted_by),
        registration_entered_by_you=principal.user_id
        in (*_enterers(doctor), *await _name_enterers(session, doctor), doctor.profile_submitted_by),
        published_at=doctor.profile_published_at,
        registration_checked=doctor.registration_checked_by is not None,
        registration_checked_at=doctor.registration_checked_at,
        registration_check_register=doctor.registration_check_register,
        bio=doctor.bio,
        bio_status=doctor.bio_status,
        bio_ai_assisted=doctor.bio_ai_assisted,
        bio_ai_unmarked_at=doctor.bio_ai_unmarked_at,
        version=doctor.version,
    )
