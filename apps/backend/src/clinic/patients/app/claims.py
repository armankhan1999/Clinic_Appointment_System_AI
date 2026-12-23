"""An adult dependant claims their own record (E06-S06; backend LLD 7.4 `POST /family/claims`).

The claimant proves their own number with a code of purpose `profile_claim`, then names the person exactly:
full name and date of birth of a person on another holder's family. The answer never says which detail was
wrong, nor whether such a person exists. A wrong attempt is undone, so the same code may be tried again,
and counted in the audit log; the third refuses the claim and uses the code up.

Success, in one transaction: the claimant's holder gets a `self` link to the person, with their own
consent; each caregiver link ends `revoked` with `can_book` false, keeping `can_view_history` and
`receives_reminders` only as the claimant chose (a revoked link with `can_book` false is one a claim ended,
and `reminder_recipients` reads it so); a `name_dob_match` identity verification is recorded; the person's
`consent_review_due_at` is cleared.
"""

import uuid
from dataclasses import dataclass
from datetime import date, datetime
from typing import Final
from uuid import UUID
from zoneinfo import ZoneInfo

import structlog
from sqlalchemy import exists, func, select
from sqlalchemy.orm import aliased

from clinic.db.models import AuditLog, ClinicSettings, Patient
from clinic.identity.app.patient_sessions import ChallengeSent, Destination, OtpProof, PatientSessions
from clinic.identity.app.staff_auth import Client
from clinic.identity.domain.patient_otp import OtpChannel
from clinic.identity.infra.models import OtpChallenge
from clinic.patients.app.chain_record import DEFAULT_TIMEZONE
from clinic.patients.app.family import mirror_holder_contacts
from clinic.patients.app.registry import Registry
from clinic.patients.domain.family import age_on, name_key
from clinic.patients.infra.models import AccountHolder, FamilyLink, IdentityVerification
from clinic.shared.crypto import Crypto, TenantKeys
from clinic.shared.db.unit_of_work import SessionSource, UnitOfWork
from clinic.shared.errors import ClaimAgeRestricted, Conflict, FieldProblem, ProblemError, ValidationProblem
from clinic.shared.ports import AuditEntry, AuditWriter, ConsentChecker, ConsentGiven, Notice
from clinic.shared.tenancy import current_tenant

log = structlog.get_logger(__name__)

CLAIMED: Final = "family.profile_claimed"
MAX_MISMATCHES: Final = 3
ADULT_AGE: Final = 18
# Persons born on one day in one hospital: enough for any real hospital, and a bound on the work.
MAX_CANDIDATES: Final = 500

NOT_MATCHED: Final = "Those details do not match our records. Check them and try again."
REFUSED: Final = (
    "We could not confirm these details. Please visit the front desk with an ID to claim this profile."
)
UNDER_AGE: Final = "Only a person aged 18 or over can take over their own profile."
OWN_PROFILE: Final = "This number already has its own profile. The front desk can merge the two."
CONSENT_CHANGED: Final = "The consent text has changed. Read it again and confirm."


@dataclass(frozen=True, slots=True)
class ClaimRequest:
    claim_id: UUID
    code: str
    e164: str
    full_name: str
    date_of_birth: date
    notice_version_id: UUID
    share_history: bool
    caregiver_reminders: bool


@dataclass(frozen=True, slots=True)
class Claimed:
    person_id: UUID
    account_holder_id: UUID


class _Mismatch(Exception):  # noqa: N818  # a control-flow signal, never raised past this module
    """Rolls the attempt back, so the code stays usable; the count is written in a transaction of its own."""


def _problem(message: str, code: str) -> ValidationProblem:
    # The whole body, never a field: which detail was wrong is not said (E06-S06-AC2).
    return ValidationProblem(message, [FieldProblem("", code, message)])


class ProfileClaims:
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

    async def start(
        self, e164: str, client: Client, *, locale: str, first: OtpChannel
    ) -> tuple[ChallengeSent, Notice | None]:
        """A code to the claimant's own number, and the consent text they agree to by claiming; the same
        answer whether or not any record matches."""
        sent = await self._codes.send_code(e164, "profile_claim", client, locale=locale, first=first)
        async with UnitOfWork(self._sessions, current_tenant()) as uow:
            notice = await self._consents.published_notice(uow.session, "consent_text", locale)
        return sent, notice

    async def verify(self, claim: ClaimRequest, client: Client) -> Claimed:
        keys = await self._crypto.keys(current_tenant())
        destination = Destination.of(keys, claim.e164)
        try:
            async with UnitOfWork(self._sessions, current_tenant()) as uow:
                session = uow.session
                zone = ZoneInfo(await session.scalar(select(ClinicSettings.timezone)) or DEFAULT_TIMEZONE)
                # From the date given, so the answer says nothing about any record (E06-S06-AC3).
                if age_on(claim.date_of_birth, datetime.now(zone).date()) < ADULT_AGE:
                    raise ClaimAgeRestricted(UNDER_AGE)
                proof = await self._codes.redeem(
                    uow, claim.claim_id, claim.code, "profile_claim", client, destination=destination
                )
                if not isinstance(proof, ProblemError):
                    return await self._claim(uow, keys, claim, proof, client)
            # A wrong code commits its attempt before it is raised.
            raise proof
        except _Mismatch:
            raise await self._count_mismatch(claim, destination, client) from None

    async def _claim(
        self, uow: UnitOfWork, keys: TenantKeys, claim: ClaimRequest, proof: OtpProof, client: Client
    ) -> Claimed:
        session = uow.session
        holder = await Registry().register_verified_phone(session, keys, claim.e164)
        own = await session.scalar(
            select(FamilyLink.id).where(
                FamilyLink.account_holder_id == holder.holder_id,
                FamilyLink.relationship == "self",
                FamilyLink.status == "active",
            )
        )
        if own is not None:
            raise Conflict(OWN_PROFILE, reason="own_profile_exists")
        person = await self._match(uow, holder.holder_id, claim)
        if person is None:
            raise _Mismatch
        notice = await self._consents.published_by_id(session, claim.notice_version_id)
        if notice is None or notice.kind != "consent_text":
            raise ValidationProblem(
                CONSENT_CHANGED, [FieldProblem("/notice_version_id", "consent_changed", CONSENT_CHANGED)]
            )
        now: datetime = (await session.execute(select(func.now()))).scalar_one()
        caregivers = (
            await session.scalars(
                select(FamilyLink)
                .where(FamilyLink.patient_id == person.id, FamilyLink.status == "active")
                .with_for_update()
            )
        ).all()
        for link in caregivers:
            link.status, link.revoked_at, link.can_book = "revoked", now, False
            link.can_view_history = claim.share_history
            link.receives_reminders = claim.caregiver_reminders
            link.version += 1
        await mirror_holder_contacts(session, keys, holder.holder_id, person)
        person.consent_review_due_at = None
        person.version += 1
        consent_id = await self._consents.record(
            session,
            ConsentGiven(
                purpose="booking_and_reminders",
                notice=notice,
                channel="web",
                actor_kind="patient",
                patient_id=person.id,
                account_holder_id=holder.holder_id,
                evidence_ref=f"otp:{proof.challenge_id}",
            ),
        )
        session.add(
            FamilyLink(
                id=uuid.uuid7(),
                account_holder_id=holder.holder_id,
                patient_id=person.id,
                relationship="self",
                consent_record_id=consent_id,
                verified_at=now,
            )
        )
        session.add(
            IdentityVerification(
                id=uuid.uuid7(),
                patient_id=person.id,
                account_holder_id=holder.holder_id,
                method="name_dob_match",
                outcome="passed",
                evidence_doc={"matched": ["full_name", "date_of_birth"], "otp": "profile_claim"},
            )
        )
        self._audit.write(
            session,
            AuditEntry(
                CLAIMED,
                "patient",
                str(person.id),
                patient_id=person.id,
                after={"account_holder_id": str(holder.holder_id), "reason": "claimed"},
                args={
                    "claim_id": str(claim.claim_id),
                    "caregiver_links": [str(link.id) for link in caregivers],
                    "share_history": claim.share_history,
                    "caregiver_reminders": claim.caregiver_reminders,
                },
                ip=client.ip,
                user_agent=client.user_agent,
            ),
        )
        await session.flush()
        log.info("profile_claimed", caregiver_links=len(caregivers))
        return Claimed(person.id, holder.holder_id)

    async def _match(self, uow: UnitOfWork, claimant: UUID, claim: ClaimRequest) -> Patient | None:
        """The one person of that name and birth date on another holder's family, nobody's own record yet,
        locked as erasure locks it; None for none or for more than one."""
        session = uow.session
        mine = aliased(FamilyLink)
        theirs = aliased(FamilyLink)
        candidates = (
            await session.scalars(
                select(Patient)
                .where(
                    Patient.date_of_birth == claim.date_of_birth,
                    Patient.deleted_at.is_(None),
                    Patient.merged_into_id.is_(None),
                    exists().where(
                        theirs.patient_id == Patient.id,
                        theirs.status == "active",
                        theirs.relationship != "self",
                        theirs.account_holder_id != claimant,
                        AccountHolder.id == theirs.account_holder_id,
                        AccountHolder.status == "active",
                    ),
                    ~exists().where(
                        mine.patient_id == Patient.id, mine.status == "active", mine.relationship == "self"
                    ),
                )
                .order_by(Patient.id)
                .limit(MAX_CANDIDATES)
                .with_for_update(key_share=True, of=Patient)
            )
        ).all()
        wanted = name_key(claim.full_name)
        found = [person for person in candidates if person.full_name and name_key(person.full_name) == wanted]
        return found[0] if len(found) == 1 else None

    async def _count_mismatch(
        self, claim: ClaimRequest, destination: Destination, client: Client
    ) -> ProblemError:
        async with UnitOfWork(self._sessions, current_tenant()) as uow:
            session = uow.session
            # The claim's row serialises two attempts at once, so the third is counted once.
            locked = await session.scalar(
                select(OtpChallenge.id).where(OtpChallenge.id == claim.claim_id).with_for_update()
            )
            if locked is None:
                return _problem(NOT_MATCHED, "claim_not_matched")
            earlier = await session.scalar(
                select(func.count())
                .select_from(AuditLog)
                .where(AuditLog.action == CLAIMED, AuditLog.entity_id == str(claim.claim_id))
            )
            attempt = (earlier or 0) + 1
            final = attempt >= MAX_MISMATCHES
            if final:
                # Uses the code up: a new claim needs a new code, and the desk sees the refusal.
                await self._codes.redeem(
                    uow, claim.claim_id, claim.code, "profile_claim", client, destination=destination
                )
            self._audit.write(
                session,
                AuditEntry(
                    CLAIMED,
                    "profile_claim",
                    str(claim.claim_id),
                    result="CLAIM_REFUSED" if final else "CLAIM_NOT_MATCHED",
                    args={"attempt": attempt},
                    ip=client.ip,
                    user_agent=client.user_agent,
                ),
            )
        if final:
            log.warning("profile_claim_refused", attempts=attempt)
            return _problem(REFUSED, "claim_refused")
        return _problem(NOT_MATCHED, "claim_not_matched")
