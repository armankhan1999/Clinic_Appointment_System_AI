"""The persons of one number (E06-S02, E06-S03, E06-S07; backend LLD 6.9 `FamilyLinks`, 7.3, 7.4).

Who the holder is comes from the patient session or, at the desk, from a holder the staff member found; never
from a request body. Adding a member is one unit of work: the person, the link, the consent in the E02
ledger, the audit row and `person.registered`. The holder's row is locked first, so two adds at once count
the members one after the other and the limit holds.
"""

import uuid
from collections.abc import Sequence
from dataclasses import dataclass, field
from datetime import UTC, date, datetime
from typing import Final, Literal
from uuid import UUID
from zoneinfo import ZoneInfo

import structlog
from sqlalchemy import delete, exists, func, select
from sqlalchemy.ext.asyncio import AsyncSession

from clinic.db.models import ClinicSettings, IdempotencyKey, Patient
from clinic.identity.app.access import HOSPITAL, StaffPrincipal
from clinic.identity.app.patient_sessions import ChallengeSent, OtpProof, PatientSessions
from clinic.identity.app.staff_auth import Client
from clinic.identity.domain.permissions import Permission
from clinic.patients.app.family_settings import family_policy
from clinic.patients.domain.family import (
    AGE_OF_MAJORITY,
    SOMEONE_NEW,
    FamilyPolicy,
    NewMember,
    Relationship,
    age_on,
    is_relationship,
    member_problems,
    name_key,
    picker_label,
    picker_language,
    relationship_label,
)
from clinic.patients.infra.models import AccountHolder, FamilyLink, PatientChangeRequest
from clinic.shared.api.idempotency import claim, complete
from clinic.shared.crypto import Crypto, Field, TenantKeys
from clinic.shared.db.unit_of_work import SessionSource, UnitOfWork
from clinic.shared.errors import (
    Conflict,
    FieldProblem,
    MemberExists,
    NotFound,
    OtpExpired,
    PlanLimitReached,
    ProblemError,
    ValidationProblem,
)
from clinic.shared.events import PERSON_REGISTERED
from clinic.shared.outbox import DomainEvent
from clinic.shared.ports import (
    AuditEntry,
    AuditWriter,
    ConsentChannel,
    ConsentChecker,
    ConsentGiven,
    Notice,
    NoticeKind,
)
from clinic.shared.tenancy import current_tenant

log = structlog.get_logger(__name__)

type Source = Literal["patient_web", "desk"]

DEFAULT_TIMEZONE: Final = "Asia/Kolkata"  # Phase 1's clinic_settings default
HOLDER_PHONE: Final = Field("account_holders", "phone_ct")
PERSON_PHONE: Final = Field("patients", "phone_ct")
HOLDER_NOT_ACTIVE: Final = "This number cannot be used to add family members."
CODE_FOR_ANOTHER_NUMBER: Final = "That code was not sent to this family's number. Send a new code."
CONSENT_CHANGED: Final = "The consent text has changed. Please read it again and confirm."
NO_CONSENT_TEXT: Final = (
    "Family members cannot be added online yet because the hospital has not published its consent text. "
    "Please ask at the front desk."
)


@dataclass(frozen=True, slots=True)
class Member:
    """One picker row: `Name (relationship, DD Mon YYYY)` is built from these by the caller's language."""

    person_id: UUID
    link_id: UUID
    full_name: str
    relationship: Relationship
    date_of_birth: date | None
    sex: str | None
    can_book: bool
    is_guardian: bool


@dataclass(frozen=True, slots=True)
class Family:
    members: tuple[Member, ...]
    policy: FamilyPolicy
    consent_texts: tuple[Notice, ...]
    today: date
    birth_dates_waiting: frozenset[UUID] = frozenset()  # persons whose new date of birth awaits the desk

    @property
    def room_left(self) -> int:
        return max(0, self.policy.max_members - len(self.members))


@dataclass(frozen=True, slots=True)
class MemberIn:
    full_name: str
    date_of_birth: date
    sex: str
    relationship: str
    notice_version_id: UUID


@dataclass(frozen=True, slots=True)
class DeskConsent:
    """How the holder consented to a member added at the counter (E06-S09-AC2): `verbal`, recorded by the
    staff member who heard it, or `otp`, a code sent to the holder's number and read back."""

    method: Literal["verbal", "otp"]
    challenge_id: UUID | None = None
    code: str | None = field(default=None, repr=False)

    def fingerprint(self) -> dict[str, str | None]:
        """What the idempotency hash covers: never the code itself."""
        return {
            "method": self.method,
            "challenge_id": None if self.challenge_id is None else str(self.challenge_id),
        }


@dataclass(frozen=True, slots=True)
class Added:
    member: Member
    replayed: bool


@dataclass(frozen=True, slots=True)
class PickerRow:
    """`person_id` None is `Someone new`, which starts adding a member."""

    person_id: UUID | None
    label: str


@dataclass(frozen=True, slots=True)
class Picker:
    """Who a booking can be for. `skip` when the only person is the holder: the confirmation still shows the
    name and date of birth (E06-S03-AC4)."""

    rows: tuple[PickerRow, ...]
    skip: bool


async def hospital_today(session: AsyncSession) -> date:
    """Today on the hospital's clock: ages and the 120-year bound are counted in its time zone."""
    zone = await session.scalar(select(ClinicSettings.timezone)) or DEFAULT_TIMEZONE
    return datetime.now(UTC).astimezone(ZoneInfo(zone)).date()


async def members_of(session: AsyncSession, holder_id: UUID) -> tuple[Member, ...]:
    rows = (
        await session.execute(
            select(FamilyLink, Patient)
            .join(Patient, Patient.id == FamilyLink.patient_id)
            .where(
                FamilyLink.account_holder_id == holder_id,
                FamilyLink.status == "active",
                Patient.deleted_at.is_(None),
            )
            .order_by(FamilyLink.relationship != "self", Patient.full_name, Patient.id)
        )
    ).all()
    return tuple(_member(link, person) for link, person in rows)


def _member(link: FamilyLink, person: Patient) -> Member:
    if not is_relationship(link.relationship):  # the CHECK on family_links.relationship keeps this out
        raise ValueError("unknown relationship code")
    return Member(
        person.id,
        link.id,
        person.full_name or "",
        link.relationship,
        person.date_of_birth,
        person.sex,
        link.can_book,
        link.is_guardian,
    )


class FamilyLinks:
    def __init__(
        self,
        sessions: SessionSource,
        consents: ConsentChecker,
        audit: AuditWriter,
        *,
        codes: PatientSessions,
        crypto: Crypto,
    ) -> None:
        self._sessions = sessions
        self._consents = consents
        self._audit = audit
        self._codes = codes
        self._crypto = crypto

    # --- the patient app ---

    async def family(self, holder_id: UUID, locale: str) -> Family:
        async with UnitOfWork(self._sessions, current_tenant()) as uow:
            return await self._family(uow.session, holder_id, locale)

    async def _family(self, session: AsyncSession, holder_id: UUID, locale: str) -> Family:
        texts = [
            await self._consents.published_notice(session, kind, locale)
            for kind in ("consent_text", "guardian_consent")
        ]
        members = await members_of(session, holder_id)
        waiting = await session.scalars(
            select(PatientChangeRequest.patient_id).where(
                PatientChangeRequest.patient_id.in_([m.person_id for m in members]),
                PatientChangeRequest.status == "pending",
            )
        )
        return Family(
            members,
            await family_policy(session),
            tuple(text for text in texts if text is not None),
            await hospital_today(session),
            frozenset(waiting),
        )

    async def add_for_patient(
        self, holder_id: UUID, member: MemberIn, client: Client, *, idempotency_key: str
    ) -> Added:
        return await self._add(
            holder_id,
            member,
            client,
            scope=f"holder:{holder_id}:POST /family",
            actor=f"holder:{holder_id}",
            source="patient_web",
            idempotency_key=idempotency_key,
        )

    async def persons_for_holder(self, holder_id: UUID, locale: str) -> Picker:
        """The picker rows of E06-S03-AC1 in the conversation's language: each person this holder may book
        for, then `Someone new` while the hospital's limit leaves room."""
        family = await self.family(holder_id, locale)
        language = picker_language(locale)
        bookable = [m for m in family.members if m.can_book]
        rows = [
            PickerRow(
                m.person_id,
                picker_label(
                    m.full_name,
                    relationship_label(family.policy, m.relationship, language),
                    m.date_of_birth,
                    language,
                ),
            )
            for m in bookable
        ]
        if family.room_left > 0:
            rows.append(PickerRow(None, SOMEONE_NEW[language]))
        only_self = len(bookable) == 1 and bookable[0].relationship == "self"
        return Picker(tuple(rows), skip=only_self)

    async def bound(self, holder_id: UUID, person_id: UUID, client: Client) -> Member:
        """`bookable` in a transaction of its own, for a booking service that opens its own."""
        async with UnitOfWork(self._sessions, current_tenant()) as uow:
            return await self.bookable(uow.session, holder_id, person_id, client)

    async def bookable(
        self, session: AsyncSession, holder_id: UUID, person_id: UUID, client: Client
    ) -> Member:
        """The member a booking is for (E06-S03-AC5), read in the booking's own transaction.

        `holder_id` comes from the patient session or the channel identity and `person_id` from a picker tap,
        never from a body or the model. A person this holder may not book for is 404, the same as a person
        that does not exist, and `security.idor_attempt` is written in a transaction of its own, so the
        refused booking's rollback keeps it.
        """
        found = await session.scalar(
            select(FamilyLink.id)
            .where(
                FamilyLink.account_holder_id == holder_id,
                FamilyLink.patient_id == person_id,
                FamilyLink.status == "active",
                FamilyLink.can_book,
            )
            .with_for_update(read=True)  # a removal of the member waits for this booking (E06-S08-AC2)
        )
        member = next((m for m in await members_of(session, holder_id) if m.link_id == found), None)
        if member is None:
            await self._idor_attempt(holder_id, person_id, client)
            raise NotFound()
        return member

    async def _idor_attempt(self, holder_id: UUID, person_id: UUID, client: Client) -> None:
        async with UnitOfWork(self._sessions, current_tenant()) as uow:
            self._audit.write(
                uow.session,
                AuditEntry(
                    action="security.idor_attempt",
                    entity_type="patient",
                    entity_id=str(person_id),
                    result="DENIED",
                    args={"account_holder_id": str(holder_id), "operation": "book"},
                    ip=client.ip,
                    user_agent=client.user_agent,
                ),
            )
        log.warning("security.idor_attempt", operation="book")

    # --- the desk ---

    async def family_for_staff(
        self, principal: StaffPrincipal, holder_id: UUID, locale: str, client: Client
    ) -> Family:
        """Every desk read of a family is audited: it shows other people's records."""
        principal.access.authorize(Permission.PATIENTS_SEARCH, HOSPITAL)
        async with UnitOfWork(self._sessions, current_tenant()) as uow:
            if await uow.session.get(AccountHolder, holder_id) is None:
                raise NotFound()
            family = await self._family(uow.session, holder_id, locale)
            self._audit.write(
                uow.session,
                AuditEntry(
                    action="family.viewed",
                    entity_type="account_holder",
                    entity_id=str(holder_id),
                    args={"person_ids": [str(m.person_id) for m in family.members]},
                    ip=client.ip,
                    user_agent=client.user_agent,
                ),
            )
            return family

    async def send_consent_code(
        self, principal: StaffPrincipal, holder_id: UUID, client: Client
    ) -> ChallengeSent:
        """A code to the holder's own number, so the holder consents to a member added at the counter
        (E06-S09-AC2). The number is opened only to send; the desk sees its last four digits."""
        principal.access.authorize(Permission.PATIENTS_WRITE, HOSPITAL)
        ctx = current_tenant()
        keys = await self._crypto.keys(ctx)
        async with UnitOfWork(self._sessions, ctx) as uow:
            holder = (
                await uow.session.execute(
                    select(
                        AccountHolder.status, AccountHolder.phone_ct, AccountHolder.preferred_locale
                    ).where(AccountHolder.id == holder_id)
                )
            ).first()
        if holder is None:
            raise NotFound()
        if holder.status != "active" or holder.phone_ct is None:
            raise Conflict(HOLDER_NOT_ACTIVE, reason="holder_not_active")
        e164 = keys.open_text(HOLDER_PHONE, holder_id, holder.phone_ct)
        return await self._codes.send_code(e164, "family_consent", client, locale=holder.preferred_locale)

    async def add_for_staff(
        self,
        principal: StaffPrincipal,
        holder_id: UUID,
        member: MemberIn,
        consent: DeskConsent,
        client: Client,
        *,
        idempotency_key: str,
    ) -> Added:
        principal.access.authorize(Permission.PATIENTS_WRITE, HOSPITAL)
        return await self._add(
            holder_id,
            member,
            client,
            scope=f"staff:{principal.user_id}:POST /account-holders/{holder_id}/persons",
            actor=str(principal.user_id),
            source="desk",
            idempotency_key=idempotency_key,
            staff_id=principal.user_id,
            desk_consent=consent,
        )

    # --- one add ---

    async def _add(
        self,
        holder_id: UUID,
        member: MemberIn,
        client: Client,
        *,
        scope: str,
        actor: str,
        source: Source,
        idempotency_key: str,
        staff_id: UUID | None = None,
        desk_consent: DeskConsent | None = None,
    ) -> Added:
        # A refusal is raised inside the unit of work: the idempotency row rolls back with it, so a corrected
        # retry with the same key runs normally. A wrong consent code is the exception: its attempt must
        # count, so that unit of work commits without this request's idempotency row and raises after.
        refusal: ProblemError | None = None
        async with UnitOfWork(self._sessions, current_tenant()) as uow:
            session = uow.session
            replay = await claim(
                session,
                scope=scope,
                key=idempotency_key,
                actor=actor,
                body={
                    "full_name": member.full_name,
                    "date_of_birth": member.date_of_birth,
                    "sex": member.sex,
                    "relationship": member.relationship,
                    "notice_version_id": member.notice_version_id,
                    "consent": None if desk_consent is None else desk_consent.fingerprint(),
                },
            )
            if replay is not None and replay.resource_id is not None:
                found = next(
                    (m for m in await members_of(session, holder_id) if m.link_id == replay.resource_id), None
                )
                if found is None:
                    raise NotFound()
                return Added(found, replayed=True)
            status = await session.scalar(
                select(AccountHolder.status).where(AccountHolder.id == holder_id).with_for_update()
            )
            if status is None:
                raise NotFound()
            if status != "active":
                raise Conflict(HOLDER_NOT_ACTIVE, reason="holder_not_active")
            result = await self._checked(session, holder_id, member)
            if isinstance(result, ProblemError):
                raise result
            new, notice, members = result
            evidence = f"web:{uow.context.request_id}"
            holder_consented = desk_consent is None
            if desk_consent is not None and desk_consent.method == "verbal":
                evidence = f"verbal:{uow.context.request_id}"
            elif desk_consent is not None and desk_consent.challenge_id is not None:
                proof = await self._codes.redeem(
                    uow, desk_consent.challenge_id, desk_consent.code or "", "family_consent", client
                )
                if isinstance(proof, OtpProof) and proof.account_holder_id != holder_id:
                    raise OtpExpired(CODE_FOR_ANOTHER_NUMBER)  # rolls back: that code stays usable
                if isinstance(proof, ProblemError):
                    await session.execute(
                        delete(IdempotencyKey).where(
                            IdempotencyKey.scope == scope, IdempotencyKey.key == idempotency_key
                        )
                    )
                    refusal = proof
                else:
                    evidence, holder_consented = f"otp:{proof.challenge_id}", True
            if refusal is None:
                added = await self._write(
                    uow,
                    holder_id,
                    new,
                    notice,
                    members,
                    client,
                    source=source,
                    staff_id=staff_id,
                    evidence=evidence,
                    holder_consented=holder_consented,
                )
                await complete(
                    session,
                    scope=scope,
                    key=idempotency_key,
                    status=201,
                    resource_type="family_link",
                    resource_id=added.link_id,
                )
        if refusal is not None:
            raise refusal
        return Added(added, replayed=False)

    async def _checked(
        self, session: AsyncSession, holder_id: UUID, member: MemberIn
    ) -> tuple[NewMember, Notice, tuple[Member, ...]] | ProblemError:
        policy = await family_policy(session)
        today = await hospital_today(session)
        checked = member_problems(
            member.full_name,
            member.date_of_birth,
            member.sex,
            member.relationship,
            today=today,
            policy=policy,
        )
        if not isinstance(checked, NewMember):
            return ValidationProblem("Please check the details. Nothing was saved.", checked)
        members = await members_of(session, holder_id)
        if checked.relationship == "self" and any(m.relationship == "self" for m in members):
            return ValidationProblem(
                "Please check the details. Nothing was saved.",
                [FieldProblem("/relationship", "self_exists", "You are already in your family list.")],
            )
        key = name_key(checked.full_name)
        same = next(
            (m for m in members if name_key(m.full_name) == key and m.date_of_birth == checked.date_of_birth),
            None,
        )
        if same is not None:
            return MemberExists(f"{same.full_name} is already in your family.", member_id=str(same.person_id))
        if len(members) >= policy.max_members:
            return PlanLimitReached(
                f"This hospital allows up to {policy.max_members} family members on one mobile number. "
                "To change who is on your number, please ask at the front desk.",
                reason="family_members",
                limit=policy.max_members,
            )
        minor = age_on(checked.date_of_birth, today) < AGE_OF_MAJORITY
        kind: NoticeKind = "guardian_consent" if minor else "consent_text"
        notice = await self._notice(session, kind, member.notice_version_id)
        if isinstance(notice, ProblemError):
            return notice
        return checked, notice, members

    async def _notice(self, session: AsyncSession, kind: NoticeKind, shown: UUID) -> Notice | ProblemError:
        """The text the person confirmed must be the one published now, of the kind the member's age needs."""
        notice = await self._consents.published_by_id(session, shown)
        if notice is not None and notice.kind == kind:
            return notice
        if await self._consents.published_notice(session, kind, current_tenant().locale) is None:
            return ValidationProblem(
                NO_CONSENT_TEXT, [FieldProblem("/notice_version_id", "no_consent_text", NO_CONSENT_TEXT)]
            )
        return ValidationProblem(
            CONSENT_CHANGED, [FieldProblem("/notice_version_id", "consent_changed", CONSENT_CHANGED)]
        )

    async def _write(
        self,
        uow: UnitOfWork,
        holder_id: UUID,
        new: NewMember,
        notice: Notice,
        members: Sequence[Member],
        client: Client,
        *,
        source: Source,
        staff_id: UUID | None,
        evidence: str,
        holder_consented: bool,
    ) -> Member:
        session = uow.session
        today = await hospital_today(session)
        minor = age_on(new.date_of_birth, today) < AGE_OF_MAJORITY
        desk = source == "desk"
        # A member is a record of the holder's record group (E01-S07-AC5), never of another legal entity.
        group = await session.scalar(select(AccountHolder.record_group).where(AccountHolder.id == holder_id))
        person = Patient(
            id=uuid.uuid7(),
            record_group=group,
            full_name=new.full_name,
            date_of_birth=new.date_of_birth,
            sex=new.sex,
            preferred_locale=notice.locale,
            consent_at=func.now(),
            consent_source="staff_verbal" if desk else "web",
            registered_via="staff" if desk else "web",
            created_by=staff_id,
        )
        if new.relationship == "self":
            await _mirror_holder_contacts(session, await self._crypto.keys(uow.context), holder_id, person)
        session.add(person)
        await session.flush()
        channel: ConsentChannel = "desk" if desk else "web"
        consent_id = await self._consents.record(
            session,
            ConsentGiven(
                purpose="booking_and_reminders",
                notice=notice,
                channel=channel,
                actor_kind=_consent_actor(new.relationship, minor=minor, holder=holder_consented),
                patient_id=person.id,
                account_holder_id=holder_id,
                actor_id=staff_id,
                on_behalf_of_minor=minor,
                evidence_ref=evidence,
            ),
        )
        link = FamilyLink(
            id=uuid.uuid7(),
            account_holder_id=holder_id,
            patient_id=person.id,
            relationship=new.relationship,
            is_guardian=minor,
            can_book=True,
            consent_record_id=consent_id,
            created_by=staff_id,
        )
        session.add(link)
        await session.flush()
        self._audit.write(
            session,
            AuditEntry(
                action="family.member_added",
                entity_type="family_link",
                entity_id=str(link.id),
                patient_id=person.id,
                before={"members": len(members)},
                after={
                    "members": len(members) + 1,
                    "person_id": str(person.id),
                    "full_name": new.full_name,
                    "date_of_birth": new.date_of_birth.isoformat(),
                    "sex": new.sex,
                    "relationship": new.relationship,
                    "consent_record_id": str(consent_id),
                },
                args={
                    "account_holder_id": str(holder_id),
                    "relationship": new.relationship,
                    "source": source,
                    "consent_record_id": str(consent_id),
                    "notice_version_no": notice.version_no,
                    "minor": minor,
                },
                ip=client.ip,
                user_agent=client.user_agent,
            ),
        )
        uow.outbox.add(
            DomainEvent.of(
                PERSON_REGISTERED,
                person.id,
                {"person_id": person.id, "account_holder_id": holder_id, "source": source},
            )
        )
        log.info("family.member_added", relationship=new.relationship, source=source, minor=minor)
        return Member(
            person.id, link.id, new.full_name, new.relationship, new.date_of_birth, new.sex, True, minor
        )


async def _mirror_holder_contacts(
    session: AsyncSession, keys: TenantKeys, holder_id: UUID, person: Patient
) -> None:
    """The holder's own person carries the holder's number, sealed with its blind index, and, until contract
    0027, the Phase 1 plaintext columns too (data LLD 4.4 dual write), so a code rollback finds the person
    where Phase 1 looks. A Phase 1 column already holding the value on another record is left empty: that
    record is the desk's to bind (E06-S09)."""
    holder = (
        await session.execute(
            select(AccountHolder.phone_ct, AccountHolder.telegram_user_id).where(
                AccountHolder.id == holder_id
            )
        )
    ).one()
    if holder.phone_ct is not None:
        e164 = keys.open_text(HOLDER_PHONE, holder_id, holder.phone_ct)
        sealed, index = keys.seal(PERSON_PHONE, person.id, e164), keys.blind_index("phone", e164)
        person.phone_ct, person.phone_bidx, person.phone_last4 = sealed.ciphertext, index.value, e164[-4:]
        person.enc_key_version, person.bidx_key_version = sealed.key_version, index.key_version
        if not await session.scalar(select(exists().where(Patient.phone == e164))):
            person.phone = e164
    telegram = holder.telegram_user_id
    if telegram is not None and not await session.scalar(
        select(exists().where(Patient.telegram_user_id == telegram))
    ):
        person.telegram_user_id = telegram


def _consent_actor(
    relationship: Relationship, *, minor: bool, holder: bool
) -> Literal["patient", "account_holder", "guardian", "staff_verbal"]:
    """Who gave the consent: a guardian for anyone under 18 (E06-S07-AC1); otherwise the holder in person
    or by code, or the holder's word as a staff member recorded it (E06-S09-AC2)."""
    if minor:
        return "guardian"
    if not holder:
        return "staff_verbal"
    return "patient" if relationship == "self" else "account_holder"
