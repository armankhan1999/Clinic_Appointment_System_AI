"""Correcting and removing a family member (E06-S08; backend LLD 7.3 PATCH /persons/{person_id}, DELETE
/family-links/{link_id}; 7.4 PATCH /family/{person_id}, DELETE /family/{link_id}).

A caregiver corrects a member's name or sex at once. A date of birth is identity: from the patient app it
changes only when a Registration desk or Front-desk executive approves it (E06-S08-AC3), so the change needs a
code to the holder's own number and then only files a `patient_change_requests` row. If neither channel sends
the code, nothing is recorded (AC4). The desk corrects a person directly, against the version it read.

Removing a member ends the link with a timestamp; the person record stays under its retention class (AC1).
A person with a visit still ahead keeps the link until that visit is cancelled or done (AC2); the link is
locked first, and a booking reads it under a share lock, so a booking cannot slip in between the check and the
end. Every change writes `family.member_updated` with hashes of the values before and after (AC5).
"""

import uuid
from dataclasses import dataclass
from datetime import date, datetime
from typing import Final, Literal
from uuid import UUID
from zoneinfo import ZoneInfo

import structlog
from sqlalchemy import func, select, update
from sqlalchemy.ext.asyncio import AsyncSession

from clinic.db.models import Appointment, ClinicSettings, Doctor, Patient
from clinic.identity.app.access import StaffPrincipal
from clinic.identity.app.patient_sessions import ChallengeSent, Destination, OtpProof, PatientSessions
from clinic.identity.app.staff_auth import Client
from clinic.identity.domain.permissions import Permission
from clinic.org.domain.branch import SLOT_OCCUPYING
from clinic.patients.app.chain_record import reaches_group
from clinic.patients.app.family import (
    CODE_FOR_ANOTHER_NUMBER,
    DEFAULT_TIMEZONE,
    HOLDER_NOT_ACTIVE,
    HOLDER_PHONE,
    Member,
    hospital_today,
    members_of,
)
from clinic.patients.domain.family import MemberChange, change_problems, name_key
from clinic.patients.infra.models import AccountHolder, FamilyLink, PatientChangeRequest
from clinic.shared.crypto import Crypto, Field, TenantKeys
from clinic.shared.db.unit_of_work import SessionSource, UnitOfWork
from clinic.shared.errors import (
    Conflict,
    MemberExists,
    NotFound,
    OtpExpired,
    PreconditionFailed,
    ProblemError,
    ValidationProblem,
)
from clinic.shared.events import PERSON_UPDATED
from clinic.shared.outbox import DomainEvent
from clinic.shared.ports import AuditEntry, AuditWriter
from clinic.shared.tenancy import current_tenant

log = structlog.get_logger(__name__)

type Source = Literal["patient_web", "desk"]

OLD_VALUE: Final = Field("patient_change_requests", "old_value_ct")
NEW_VALUE: Final = Field("patient_change_requests", "new_value_ct")
UPDATED: Final = "family.member_updated"
CHECK_DETAILS: Final = "Please check the details. Nothing was saved."
SELF_LINK: Final = "You cannot remove yourself from your own number. Please ask at the front desk."
CHANGED_MEANWHILE: Final = "This person was changed meanwhile. Please reload and try again."
LINK_ENDED: Final = "The family link ended, so the request was closed."
DESK_CORRECTED: Final = "The front desk corrected the date of birth, so the request was closed."


@dataclass(frozen=True, slots=True)
class MemberEdit:
    """What a caregiver sends: None leaves a field as it is. A new date of birth also needs the code sent to
    the holder's number (`challenge_id` and `code`) on a second save."""

    full_name: str | None = None
    sex: str | None = None
    date_of_birth: date | None = None
    challenge_id: UUID | None = None
    code: str | None = None


@dataclass(frozen=True, slots=True)
class Review:
    """A date of birth waiting for the front desk (`patient_change_requests`)."""

    request_id: UUID
    date_of_birth: date


@dataclass(frozen=True, slots=True)
class Edited:
    """The member as stored now; `code_sent` when the save waits for the holder's code, and nothing changed;
    `review` when a date of birth went to the front desk."""

    member: Member
    code_sent: ChallengeSent | None = None
    review: Review | None = None
    waiting: bool = False  # a date of birth of this member awaits the front desk


@dataclass(frozen=True, slots=True)
class PersonDetails:
    person_id: UUID
    full_name: str | None
    date_of_birth: date | None
    sex: str | None
    version: int


@dataclass(frozen=True, slots=True)
class _Holder:
    phone_ct: bytes | None
    locale: str


def _values(person: Patient) -> dict[str, object]:
    return {
        "full_name": person.full_name,
        "date_of_birth": None if person.date_of_birth is None else person.date_of_birth.isoformat(),
        "sex": person.sex,
    }


class FamilyEdits:
    def __init__(
        self, sessions: SessionSource, audit: AuditWriter, *, codes: PatientSessions, crypto: Crypto
    ) -> None:
        self._sessions = sessions
        self._audit = audit
        self._codes = codes
        self._crypto = crypto

    # --- the patient app ---

    async def edit_for_patient(
        self, holder_id: UUID, person_id: UUID, edit: MemberEdit, client: Client
    ) -> Edited:
        """E06-S08-AC3 and AC4. Without a code, a new date of birth sends one and changes nothing; with it,
        the name and sex change and the date of birth goes to the front desk, in one unit of work."""
        ctx = current_tenant()
        keys = await self._crypto.keys(ctx)
        refusal: ProblemError | None = None
        async with UnitOfWork(self._sessions, ctx) as uow:
            session = uow.session
            holder = await _active_holder(session, holder_id)
            link = await self._own_link(session, holder_id, person_id=person_id)
            if link is None:
                await self._idor_attempt(holder_id, str(person_id), "edit", client)
                raise NotFound()
            person = await _person(session, person_id)
            change = await _checked(session, edit, person, holder_id)
            new_birth = change.date_of_birth if change.date_of_birth != person.date_of_birth else None
            if new_birth is not None and edit.challenge_id is None:
                current = next(m for m in await members_of(session, holder_id) if m.link_id == link.id)
            elif new_birth is not None and edit.challenge_id is not None:
                proof = await self._codes.redeem(
                    uow,
                    edit.challenge_id,
                    edit.code or "",
                    "family_change",
                    client,
                    destination=Destination.of(keys, _holder_phone(keys, holder_id, holder)),
                )
                if isinstance(proof, ProblemError):
                    refusal = proof  # the attempt commits: a wrong code counts
                else:
                    edited = await self._apply(uow, holder_id, link, person, change, proof, keys, client)
                    return edited
            else:
                return await self._apply(uow, holder_id, link, person, change, None, keys, client)
        if refusal is not None:
            raise refusal
        # Nothing is recorded before the code: if neither channel sends it, nothing changed (AC4).
        sent = await self._codes.send_code(
            _holder_phone(keys, holder_id, holder), "family_change", client, locale=holder.locale
        )
        return Edited(current, code_sent=sent)

    async def remove_for_patient(self, holder_id: UUID, link_id: UUID, client: Client) -> None:
        """E06-S08-AC1 and AC2. Removing an ended link again changes nothing."""
        async with UnitOfWork(self._sessions, current_tenant()) as uow:
            link = await self._own_link(uow.session, holder_id, link_id=link_id)
            if link is None:
                await self._idor_attempt(holder_id, str(link_id), "remove", client)
                raise NotFound()
            if link.status != "active":
                return
            if link.relationship == "self":
                raise Conflict(SELF_LINK, reason="self_link")
            await self._end(uow, link, client, source="patient_web", staff_id=None)

    # --- the desk ---

    async def correct_person(
        self,
        principal: StaffPrincipal,
        person_id: UUID,
        change: MemberEdit,
        expected_version: int,
        client: Client,
    ) -> PersonDetails:
        """A demographic correction by a Registration desk or Front-desk executive, against the version read
        (backend LLD 7.3 PATCH /persons/{person_id}); a person outside their reach is 404."""
        grant = principal.access.authorize(Permission.PATIENTS_IDENTITY_DECIDE)
        async with UnitOfWork(self._sessions, current_tenant()) as uow:
            session = uow.session
            person = await _person(session, person_id)
            if not await reaches_group(
                session, grant, person.record_group, Permission.PATIENTS_IDENTITY_DECIDE
            ):
                raise NotFound()
            if person.version != expected_version:
                raise PreconditionFailed(CHANGED_MEANWHILE)
            checked = change_problems(
                change.full_name, change.date_of_birth, change.sex, today=await hospital_today(session)
            )
            if not isinstance(checked, MemberChange):
                raise ValidationProblem(CHECK_DETAILS, checked)
            before = _values(person)
            await self._write(session, person, checked, staff_id=principal.user_id)
            after = _values(person)
            closed: list[UUID] = []
            if after["date_of_birth"] != before["date_of_birth"]:
                # A waiting request was asked against the old date: approving it later would undo this one.
                closed = await close_pending(
                    session, person.id, reason=DESK_CORRECTED, staff_id=principal.user_id
                )
            if after != before:
                self._audit.write(
                    session,
                    AuditEntry(
                        action=UPDATED,
                        entity_type="patient",
                        entity_id=str(person.id),
                        patient_id=person.id,
                        before=before,
                        after=after,
                        args={
                            "fields": sorted(k for k in after if after[k] != before[k]),
                            "source": "desk",
                            "closed_change_requests": [str(each) for each in closed],
                        },
                        ip=client.ip,
                        user_agent=client.user_agent,
                    ),
                )
                uow.outbox.add(
                    DomainEvent.of(PERSON_UPDATED, person.id, {"person_id": person.id, "source": "desk"})
                )
                log.info(UPDATED, source="desk")
            return PersonDetails(
                person.id, person.full_name, person.date_of_birth, person.sex, person.version
            )

    async def unlink(self, principal: StaffPrincipal, link_id: UUID, client: Client) -> None:
        """A Registration desk or branch admin ends a link (backend LLD 7.3 DELETE /family-links/{link_id}),
        by the same rules as the caregiver, their own link included."""
        grant = principal.access.authorize(Permission.PATIENTS_FAMILY_MANAGE)
        async with UnitOfWork(self._sessions, current_tenant()) as uow:
            session = uow.session
            link = await session.scalar(select(FamilyLink).where(FamilyLink.id == link_id).with_for_update())
            if link is None:
                raise NotFound()
            group = await session.scalar(select(Patient.record_group).where(Patient.id == link.patient_id))
            if group is None or not await reaches_group(
                session, grant, group, Permission.PATIENTS_FAMILY_MANAGE
            ):
                raise NotFound()
            if link.status != "active":
                return
            await self._end(uow, link, client, source="desk", staff_id=principal.user_id)

    # --- shared steps ---

    async def _own_link(
        self,
        session: AsyncSession,
        holder_id: UUID,
        *,
        person_id: UUID | None = None,
        link_id: UUID | None = None,
    ) -> FamilyLink | None:
        query = select(FamilyLink).where(FamilyLink.account_holder_id == holder_id)
        if person_id is not None:
            query = query.where(FamilyLink.patient_id == person_id, FamilyLink.status == "active")
        if link_id is not None:
            query = query.where(FamilyLink.id == link_id)
        return await session.scalar(query.with_for_update())

    async def _apply(
        self,
        uow: UnitOfWork,
        holder_id: UUID,
        link: FamilyLink,
        person: Patient,
        change: MemberChange,
        proof: OtpProof | None,
        keys: TenantKeys,
        client: Client,
    ) -> Edited:
        session = uow.session
        if proof is not None and proof.account_holder_id != holder_id:
            raise OtpExpired(CODE_FOR_ANOTHER_NUMBER)  # rolls back: that code stays usable
        before = _values(person)
        await self._write(session, person, MemberChange(change.full_name, None, change.sex), staff_id=None)
        after = _values(person)
        review = None
        if proof is not None and change.date_of_birth is not None:
            review = await self._file(session, holder_id, person, change.date_of_birth, keys)
        if after != before or review is not None:
            fields = sorted(k for k in after if after[k] != before[k])
            self._audit.write(
                session,
                AuditEntry(
                    action=UPDATED,
                    entity_type="family_link",
                    entity_id=str(link.id),
                    patient_id=person.id,
                    before=before,
                    after=after,
                    args={
                        "account_holder_id": str(holder_id),
                        "fields": fields,
                        "source": "patient_web",
                        "change_request_id": None if review is None else str(review.request_id),
                        "challenge_id": None if proof is None else str(proof.challenge_id),
                    },
                    ip=client.ip,
                    user_agent=client.user_agent,
                ),
            )
            if fields:
                uow.outbox.add(
                    DomainEvent.of(
                        PERSON_UPDATED, person.id, {"person_id": person.id, "source": "patient_web"}
                    )
                )
            log.info(UPDATED, source="patient_web", fields=fields, review=review is not None)
        member = next(m for m in await members_of(session, holder_id) if m.link_id == link.id)
        waiting = (
            review is not None
            or await session.scalar(
                select(PatientChangeRequest.id).where(
                    PatientChangeRequest.patient_id == person.id, PatientChangeRequest.status == "pending"
                )
            )
            is not None
        )
        return Edited(member, review=review, waiting=waiting)

    async def _write(
        self, session: AsyncSession, person: Patient, change: MemberChange, *, staff_id: UUID | None
    ) -> None:
        values: dict[str, object] = {}
        if change.full_name is not None and change.full_name != person.full_name:
            values["full_name"] = change.full_name
        if change.sex is not None and change.sex != person.sex:
            values["sex"] = change.sex
        if change.date_of_birth is not None and change.date_of_birth != person.date_of_birth:
            values["date_of_birth"] = change.date_of_birth
        if not values:
            return  # a save that changes nothing is no edit
        await session.execute(
            update(Patient)
            .where(Patient.id == person.id)
            .values(**values, version=Patient.version + 1, updated_by=staff_id)
        )
        await session.refresh(person)

    async def _file(
        self, session: AsyncSession, holder_id: UUID, person: Patient, new_birth: date, keys: TenantKeys
    ) -> Review:
        """One pending date of birth per person: a newer request of the holder replaces the waiting one."""
        waiting = await session.scalar(
            select(PatientChangeRequest)
            .where(
                PatientChangeRequest.patient_id == person.id,
                PatientChangeRequest.field == "date_of_birth",
                PatientChangeRequest.status == "pending",
            )
            .with_for_update()
        )
        request_id = waiting.id if waiting is not None else uuid.uuid7()
        # Both values are sealed by one key snapshot, so they share the row's one enc_key_version.
        old = (
            None
            if person.date_of_birth is None
            else keys.seal(OLD_VALUE, request_id, person.date_of_birth.isoformat())
        )
        new = keys.seal(NEW_VALUE, request_id, new_birth.isoformat())
        now = func.now()
        if waiting is None:
            session.add(
                PatientChangeRequest(
                    id=request_id,
                    patient_id=person.id,
                    field="date_of_birth",
                    old_value_ct=None if old is None else old.ciphertext,
                    new_value_ct=new.ciphertext,
                    enc_key_version=new.key_version,
                    requested_by=holder_id,
                    otp_verified_at=now,
                )
            )
        else:
            waiting.old_value_ct = None if old is None else old.ciphertext
            waiting.new_value_ct = new.ciphertext
            waiting.enc_key_version = new.key_version
            waiting.requested_by = holder_id
            waiting.otp_verified_at = now
            waiting.version = PatientChangeRequest.version + 1
        await session.flush()
        return Review(request_id, new_birth)

    async def _end(
        self, uow: UnitOfWork, link: FamilyLink, client: Client, *, source: Source, staff_id: UUID | None
    ) -> None:
        session = uow.session
        ahead = await _visit_ahead(session, link.patient_id)
        if ahead is not None:
            raise ahead
        ended = await session.scalar(select(func.now()))  # first: autoflush must not see a half-ended link
        link.status = "revoked"
        link.revoked_at = ended
        link.updated_by = staff_id
        link.version = FamilyLink.version + 1
        await session.flush()
        # Security review: a holder who is no longer linked cannot have their request approved later.
        closed = await close_pending(
            session,
            link.patient_id,
            reason=LINK_ENDED,
            staff_id=staff_id,
            requested_by=link.account_holder_id,
        )
        self._audit.write(
            session,
            AuditEntry(
                action=UPDATED,
                entity_type="family_link",
                entity_id=str(link.id),
                patient_id=link.patient_id,
                before={"status": "active"},
                after={"status": "revoked"},
                args={
                    "account_holder_id": str(link.account_holder_id),
                    "operation": "remove",
                    "source": source,
                    "closed_change_requests": [str(each) for each in closed],
                },
                ip=client.ip,
                user_agent=client.user_agent,
            ),
        )
        log.info(UPDATED, operation="remove", source=source)

    async def _idor_attempt(self, holder_id: UUID, entity_id: str, operation: str, client: Client) -> None:
        """In a transaction of its own, so the refused request's rollback keeps it."""
        async with UnitOfWork(self._sessions, current_tenant()) as uow:
            self._audit.write(
                uow.session,
                AuditEntry(
                    action="security.idor_attempt",
                    entity_type="patient" if operation == "edit" else "family_link",
                    entity_id=entity_id,
                    result="DENIED",
                    args={"account_holder_id": str(holder_id), "operation": operation},
                    ip=client.ip,
                    user_agent=client.user_agent,
                ),
            )
        log.warning("security.idor_attempt", operation=operation)


async def close_pending(
    session: AsyncSession,
    person_id: UUID,
    *,
    reason: str,
    staff_id: UUID | None,
    requested_by: UUID | None = None,
) -> list[UUID]:
    """Closes a person's waiting date-of-birth requests (all, or one holder's) as rejected with `reason`, in
    the caller's transaction; answers their ids for the audit row."""
    query = update(PatientChangeRequest).where(
        PatientChangeRequest.patient_id == person_id,
        PatientChangeRequest.field == "date_of_birth",
        PatientChangeRequest.status == "pending",
    )
    if requested_by is not None:
        query = query.where(PatientChangeRequest.requested_by == requested_by)
    closed = await session.scalars(
        query.values(
            status="rejected",
            reviewed_by=staff_id,
            reviewed_at=func.now(),
            reason=reason,
            updated_by=staff_id,
            version=PatientChangeRequest.version + 1,
        ).returning(PatientChangeRequest.id)
    )
    return list(closed)


async def _active_holder(session: AsyncSession, holder_id: UUID) -> _Holder:
    row = (
        await session.execute(
            select(AccountHolder.status, AccountHolder.phone_ct, AccountHolder.preferred_locale)
            .where(AccountHolder.id == holder_id)
            .with_for_update()
        )
    ).first()
    if row is None:
        raise NotFound()
    if row.status != "active":
        raise Conflict(HOLDER_NOT_ACTIVE, reason="holder_not_active")
    return _Holder(row.phone_ct, row.preferred_locale or current_tenant().locale)


def _holder_phone(keys: TenantKeys, holder_id: UUID, holder: _Holder) -> str:
    """The holder's own verified number, opened only to send or check the code (E06-S08-T04)."""
    if holder.phone_ct is None:
        raise Conflict(HOLDER_NOT_ACTIVE, reason="holder_not_active")
    return keys.open_text(HOLDER_PHONE, holder_id, holder.phone_ct)


async def _person(session: AsyncSession, person_id: UUID) -> Patient:
    person = await session.scalar(
        select(Patient).where(Patient.id == person_id, Patient.deleted_at.is_(None)).with_for_update()
    )
    if person is None:
        raise NotFound()
    return person


async def _checked(session: AsyncSession, edit: MemberEdit, person: Patient, holder_id: UUID) -> MemberChange:
    checked = change_problems(
        edit.full_name, edit.date_of_birth, edit.sex, today=await hospital_today(session)
    )
    if not isinstance(checked, MemberChange):
        raise ValidationProblem(CHECK_DETAILS, checked)
    name = checked.full_name or person.full_name or ""
    birth = checked.date_of_birth or person.date_of_birth
    same = next(
        (
            m
            for m in await members_of(session, holder_id)
            if m.person_id != person.id
            and name_key(m.full_name) == name_key(name)
            and m.date_of_birth == birth
        ),
        None,
    )
    if same is not None:
        raise MemberExists(f"{same.full_name} is already in your family.", member_id=str(same.person_id))
    return checked


async def _visit_ahead(session: AsyncSession, person_id: UUID) -> Conflict | None:
    """E06-S08-AC2: the first visit still ahead in a slot-occupying status, named in the refusal."""
    row = (
        await session.execute(
            select(Appointment.id, Appointment.ref, Appointment.start_time, Doctor.name)
            .join(Doctor, Doctor.id == Appointment.doctor_id)
            .where(
                Appointment.patient_id == person_id,
                Appointment.status.in_(SLOT_OCCUPYING),
                Appointment.start_time > func.now(),
            )
            .order_by(Appointment.start_time)
            .limit(1)
        )
    ).first()
    if row is None:
        return None
    zone = ZoneInfo(await session.scalar(select(ClinicSettings.timezone)) or DEFAULT_TIMEZONE)
    start: datetime = row.start_time
    when = start.astimezone(zone).strftime("%d %b %Y at %H:%M")
    return Conflict(
        f"This person has a visit with {row.name} on {when} (booking {row.ref}). Cancel it first, or remove "
        "them after the visit.",
        reason="visit_ahead",
        appointment_id=str(row.id),
        appointment_ref=row.ref,
        start=start.isoformat(),
        doctor_name=row.name,
        time_zone=zone.key,  # the hospital's, so the patient app shows the visit on its clock
    )
