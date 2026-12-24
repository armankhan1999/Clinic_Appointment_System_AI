"""An adult dependant claims their own record (E06-S06; backend LLD 7.4 `POST /family/claims`; D-92).

The claimant proves their own number with a code of purpose `profile_claim`, then names the person exactly:
full name and date of birth of a person on another holder's family in the claimant's record group. The answer
never says which detail was wrong, nor whether such a person exists: the consent text is checked before the
code or any record. Attempts at one code take turns on its challenge row, held from the counter check to the
commit: a wrong attempt's holder registration and match are undone in a savepoint, so the same code may be
tried again, while its count in the audit log commits with it; the third refuses the claim, uses the code up
and leaves a `refused` claim for the front desk to review (AC2). A person in another record group is never
matched, so that claim ends at the front desk.

A match does not move the person yet (user decision 24 Dec 2026): it opens a `pending` claim for the dispute
window (`claim_window`), tells the claimant and every current caregiver at once, and uses the code up. During
the window the claimant can cancel it and a caregiver can dispute it, which sends it to the front desk's
claim review (`claim_review`). One open claim per person and per claimant.

The answer must not tell a stranger that a record exists (security review of the window): the claimant's own
open claim is refused before anything is matched; a match on a person another number already claims uses the
code up, commits an audit entry, holds that claim for the desk and answers as the third mismatch does. A
claimant whose earlier claim on the person was disputed, rejected, contested or held for an earlier dispute
opens a claim only the desk can decide; a contested claim cannot be cancelled until the desk decides it. A
caregiver's objection to a held claim is recorded on it for the desk.
"""

from dataclasses import dataclass
from datetime import date, datetime, timedelta
from typing import Final, Literal
from uuid import UUID
from zoneinfo import ZoneInfo

import structlog
from sqlalchemy import exists, func, or_, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import aliased

from clinic.db.models import AuditLog, Patient
from clinic.identity.app.patient_sessions import ChallengeSent, Destination, OtpProof, PatientSessions
from clinic.identity.app.staff_auth import Client
from clinic.identity.domain.patient_otp import OtpChannel
from clinic.identity.infra.models import OtpChallenge
from clinic.patients.app.claim_window import (
    CLAIMED,
    CONTESTED,
    DISPUTED,
    HELD,
    OPEN,
    OPENED,
    ClaimCompletion,
    ClaimNotices,
    caregivers_of,
    subject_index,
    tenant_zone,
)
from clinic.patients.app.registry import Registry
from clinic.patients.domain.family import age_on, name_key
from clinic.patients.infra.models import AccountHolder, FamilyLink, ProfileClaim
from clinic.shared.crypto import Crypto, TenantKeys
from clinic.shared.db.unit_of_work import SessionSource, UnitOfWork
from clinic.shared.errors import (
    ClaimAgeRestricted,
    Conflict,
    FieldProblem,
    Forbidden,
    NotFound,
    ProblemError,
    ValidationProblem,
)
from clinic.shared.ports import AuditEntry, AuditWriter, ConsentChecker, Notice
from clinic.shared.tenancy import current_tenant

log = structlog.get_logger(__name__)

MAX_MISMATCHES: Final = 3
ADULT_AGE: Final = 18
DEFAULT_WINDOW: Final = timedelta(hours=48)  # D-92; the setting PROFILE_CLAIM_DISPUTE_HOURS
# Persons born on one day in one hospital: enough for any real hospital, and a bound on the work.
MAX_CANDIDATES: Final = 500

NOT_MATCHED: Final = "Those details do not match our records. Check them and try again."
REFUSED: Final = (
    "We could not confirm these details. Please visit the front desk with an ID to claim this profile."
)
UNDER_AGE: Final = "Only a person aged 18 or over can take over their own profile."
OWN_PROFILE: Final = "This number already has its own profile. The front desk can merge the two."
CONSENT_CHANGED: Final = "The consent text has changed. Read it again and confirm."
HOLDER_BLOCKED: Final = "This number cannot claim a profile here. Please call the hospital."
YOUR_CLAIM_WAITING: Final = "Your earlier claim is still waiting. Cancel it first or wait until it ends."
CLAIM_ENDED: Final = "This claim has already ended."
WINDOW_ENDED: Final = "The time to dispute this claim has ended. Please call the hospital."
UNDER_REVIEW: Final = (
    "The front desk is checking this claim, so it cannot be cancelled now. Please call the hospital."
)
# An earlier claim on the person the desk had to see: the same number's next claim waits for the desk too.
DESK_HOLDS: Final = ("contested", "earlier_dispute")

type Role = Literal["claimant", "caregiver"]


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
class OpenClaim:
    """A claim as the claimant or a caregiver sees it; only a caregiver learns which person it is about."""

    claim_id: UUID
    role: Role
    status: str
    completes_at: datetime
    person_id: UUID | None
    person_name: str | None
    time_zone: str  # the hospital's, for showing `completes_at`
    objected: bool  # a caregiver objected to it already; told to caregivers only


class _Mismatch(Exception):  # noqa: N818  # a control-flow signal, never raised past this module
    """Rolls the attempt's savepoint back, so the code stays usable; the count commits outside it."""


def _problem(message: str, code: str) -> ValidationProblem:
    # The whole body, never a field: which detail was wrong is not said (E06-S06-AC2).
    return ValidationProblem(message, [FieldProblem("", code, message)])


def _open_claim(claim: ProfileClaim, role: Role, person: Patient | None, zone: ZoneInfo) -> OpenClaim:
    if claim.completes_at is None:
        raise ValueError("an open claim has an end of its window")
    return OpenClaim(
        claim.id,
        role,
        claim.status,
        claim.completes_at,
        None if person is None else person.id,
        None if person is None else person.full_name,
        zone.key,
        role == "caregiver" and claim.disputed_at is not None,
    )


class ProfileClaims:
    def __init__(
        self,
        sessions: SessionSource,
        consents: ConsentChecker,
        audit: AuditWriter,
        *,
        codes: PatientSessions,
        crypto: Crypto,
        completion: ClaimCompletion,
        notices: ClaimNotices,
        window: timedelta = DEFAULT_WINDOW,
    ) -> None:
        self._sessions = sessions
        self._consents = consents
        self._audit = audit
        self._codes = codes
        self._crypto = crypto
        self._completion = completion
        self._notices = notices
        self._window = window

    async def start(
        self, e164: str, client: Client, *, locale: str, first: OtpChannel
    ) -> tuple[ChallengeSent, Notice | None]:
        """A code to the claimant's own number, and the consent text they agree to by claiming; the same
        answer whether or not any record matches."""
        sent = await self._codes.send_code(e164, "profile_claim", client, locale=locale, first=first)
        async with UnitOfWork(self._sessions, current_tenant()) as uow:
            notice = await self._consents.published_notice(uow.session, "consent_text", locale)
        return sent, notice

    async def verify(self, claim: ClaimRequest, client: Client) -> OpenClaim:
        keys = await self._crypto.keys(current_tenant())
        destination = Destination.of(keys, claim.e164)
        refusal: ProblemError
        async with UnitOfWork(self._sessions, current_tenant()) as uow:
            session = uow.session
            # From the date given, so the answer says nothing about any record (E06-S06-AC3).
            if age_on(claim.date_of_birth, datetime.now(await tenant_zone(uow)).date()) < ADULT_AGE:
                raise ClaimAgeRestricted(UNDER_AGE)
            # Before the code and any record, so this answer says nothing about who exists either.
            notice = await self._consents.published_by_id(session, claim.notice_version_id)
            if notice is None or notice.kind != "consent_text":
                raise ValidationProblem(
                    CONSENT_CHANGED, [FieldProblem("/notice_version_id", "consent_changed", CONSENT_CHANGED)]
                )
            # Held to the commit, so two attempts at one code are matched and counted one after the other.
            await session.scalar(
                select(OtpChallenge.id).where(OtpChallenge.id == claim.claim_id).with_for_update()
            )
            earlier = await self._mismatches(uow, claim.claim_id)
            try:
                async with session.begin_nested():
                    proof = await self._codes.redeem(
                        uow, claim.claim_id, claim.code, "profile_claim", client, destination=destination
                    )
                    if isinstance(proof, ProblemError):
                        refusal = proof  # a wrong code commits its attempt before it is raised
                    elif earlier >= MAX_MISMATCHES:
                        refusal = _problem(REFUSED, "claim_refused")  # commits the code as used
                    else:
                        opened = await self._open(uow, keys, claim, notice, client)
                        if isinstance(opened, OpenClaim):
                            return opened
                        refusal = opened  # contested: the code is used up and the audit entry commits
            except _Mismatch:
                refusal = await self._count_mismatch(uow, keys, claim, destination, client, earlier + 1)
        raise refusal

    async def mine(self, holder_id: UUID) -> list[OpenClaim]:
        """The open claims the signed-in holder made, and those on persons of their family."""
        async with UnitOfWork(self._sessions, current_tenant()) as uow:
            session = uow.session
            zone = await tenant_zone(uow)
            made = (
                await session.scalars(
                    select(ProfileClaim)
                    .where(ProfileClaim.claimant_id == holder_id, ProfileClaim.status.in_(OPEN))
                    .order_by(ProfileClaim.id)
                )
            ).all()
            on_family = (
                await session.execute(
                    select(ProfileClaim, Patient)
                    .join(Patient, Patient.id == ProfileClaim.patient_id)
                    .where(
                        ProfileClaim.status.in_(OPEN),
                        exists().where(
                            FamilyLink.patient_id == ProfileClaim.patient_id,
                            FamilyLink.account_holder_id == holder_id,
                            FamilyLink.status == "active",
                            FamilyLink.relationship != "self",
                        ),
                    )
                    .order_by(ProfileClaim.id)
                )
            ).all()
        return [_open_claim(claim, "claimant", None, zone) for claim in made] + [
            _open_claim(row.ProfileClaim, "caregiver", row.Patient, zone) for row in on_family
        ]

    async def cancel(self, holder_id: UUID, claim_id: UUID, client: Client) -> None:
        """The claimant withdraws their open claim; nothing changes for the caregivers. A repeat changes
        nothing (idempotency State)."""
        async with UnitOfWork(self._sessions, current_tenant()) as uow:
            claim = await uow.session.scalar(
                select(ProfileClaim)
                .where(ProfileClaim.id == claim_id, ProfileClaim.claimant_id == holder_id)
                .with_for_update()
            )
            if claim is None or claim.patient_id is None:
                raise NotFound()
            if claim.status == "cancelled":
                return
            if claim.status not in OPEN:
                raise Conflict(CLAIM_ENDED, reason="claim_closed")
            if claim.status == "held" and claim.hold_reason == "contested":
                # Cancelling would take the contest out of the desk's queue; the answer says not why.
                raise Conflict(UNDER_REVIEW, reason="claim_under_review")
            now = await self._now(uow)
            # The row keeps its hold reason, so the number's next claim on the person waits for the desk too.
            await self._completion.close(uow, claim, now, "cancelled", "claimant_cancelled", client=client)

    async def dispute(self, holder_id: UUID, claim_id: UUID, client: Client) -> OpenClaim:
        """A caregiver of the person stops the claim until the front desk decides; another holder's claim
        or person is 404."""
        async with UnitOfWork(self._sessions, current_tenant()) as uow:
            session = uow.session
            claim = await session.scalar(
                select(ProfileClaim)
                .where(
                    ProfileClaim.id == claim_id,
                    exists().where(
                        FamilyLink.patient_id == ProfileClaim.patient_id,
                        FamilyLink.account_holder_id == holder_id,
                        FamilyLink.status == "active",
                        FamilyLink.relationship != "self",
                    ),
                )
                .with_for_update(of=ProfileClaim)
            )
            if claim is None or claim.patient_id is None:
                raise NotFound()
            person = await session.get(Patient, claim.patient_id)
            if person is None:
                raise NotFound()
            zone = await tenant_zone(uow)
            if claim.status == "disputed" or (claim.status == "held" and claim.disputed_at is not None):
                return _open_claim(claim, "caregiver", person, zone)  # objected already: the desk decides
            now = await self._now(uow)
            if claim.status == "held":
                # The desk decides a held claim whenever it gets to it, so the family's objection counts until
                # then and is shown to the desk with the claim (security review of a8f2675).
                self._disputed(uow, claim, person, holder_id, now, client)
                await session.flush()
                log.info("profile_claim_disputed", status="held")
                return _open_claim(claim, "caregiver", person, zone)
            if claim.status != "pending" or claim.completes_at is None:
                raise Conflict(CLAIM_ENDED, reason="claim_closed")
            if now >= claim.completes_at:
                raise Conflict(WINDOW_ENDED, reason="dispute_window_ended")
            claim.status = "disputed"
            self._disputed(uow, claim, person, holder_id, now, client)
            await session.flush()
            caregivers = await caregivers_of(uow, person.id)
            await self._notices.tell(
                uow, claim, person, "disputed", [link.account_holder_id for link in caregivers]
            )
            log.info("profile_claim_disputed", status="disputed")
            return _open_claim(claim, "caregiver", person, zone)

    def _disputed(
        self,
        uow: UnitOfWork,
        claim: ProfileClaim,
        person: Patient,
        holder_id: UUID,
        now: datetime,
        client: Client,
    ) -> None:
        claim.disputed_by, claim.disputed_at = holder_id, now
        claim.version += 1
        self._audit.write(
            uow.session,
            AuditEntry(
                DISPUTED,
                "profile_claim",
                str(claim.id),
                patient_id=person.id,
                after={"status": claim.status},
                args={"disputed_by": str(holder_id)},
                ip=client.ip,
                user_agent=client.user_agent,
            ),
        )

    async def _open(
        self, uow: UnitOfWork, keys: TenantKeys, claim: ClaimRequest, notice: Notice, client: Client
    ) -> OpenClaim | ProblemError:
        session = uow.session
        holder = await Registry().register_verified_phone(session, keys, claim.e164)
        # Locked as a family change locks it, so a block landing now waits and is seen.
        claimant = (
            await session.execute(
                select(AccountHolder.status, AccountHolder.record_group)
                .where(AccountHolder.id == holder.holder_id)
                .with_for_update()
            )
        ).one()
        if not holder.active or claimant.status != "active":
            raise Forbidden(HOLDER_BLOCKED)
        own = await session.scalar(
            select(FamilyLink.id).where(
                FamilyLink.account_holder_id == holder.holder_id,
                FamilyLink.relationship == "self",
                FamilyLink.status == "active",
            )
        )
        if own is not None:
            raise Conflict(OWN_PROFILE, reason="own_profile_exists")
        # The claimant's own claim, before any record is read: this answer says nothing about the person.
        mine = await session.scalar(
            select(ProfileClaim.id).where(
                ProfileClaim.claimant_id == holder.holder_id, ProfileClaim.status.in_(OPEN)
            )
        )
        if mine is not None:
            raise Conflict(YOUR_CLAIM_WAITING, reason="claim_pending")
        person = await self._match(uow, holder.holder_id, claimant.record_group, claim)
        if person is None:
            raise _Mismatch
        rival = await self._rival(uow, person.id)
        if rival is not None:
            return await self._contested(uow, rival, holder.holder_id, client)
        earlier = (
            await session.scalars(
                select(ProfileClaim.hold_reason).where(
                    ProfileClaim.claimant_id == holder.holder_id,
                    ProfileClaim.patient_id == person.id,
                    or_(
                        ProfileClaim.status == "rejected",
                        ProfileClaim.disputed_at.is_not(None),
                        ProfileClaim.hold_reason.in_(DESK_HOLDS),
                    ),
                )
            )
        ).all()
        # A claim the family objected to, or another number contested, never completes by itself again, nor
        # does the number's next claim on the person: cancelling does not clear it (security review).
        hold = None if not earlier else "contested" if "contested" in earlier else "earlier_dispute"
        now = await self._now(uow)
        opened = ProfileClaim(
            id=claim.claim_id,
            patient_id=person.id,
            claimant_id=holder.holder_id,
            status="pending" if hold is None else "held",
            hold_reason=hold,
            share_history=claim.share_history,
            caregiver_reminders=claim.caregiver_reminders,
            notice_version_id=notice.notice_version_id,
            completes_at=now + self._window,
            subject_bidx=subject_index(keys, person),
        )
        try:
            async with session.begin_nested():
                session.add(opened)
                await session.flush()
        except IntegrityError:
            # Another claim of this person or by this number committed meanwhile (ux_profile_claims_open_*).
            rival = await self._rival(uow, person.id)
            if rival is None:
                raise Conflict(YOUR_CLAIM_WAITING, reason="claim_pending") from None
            return await self._contested(uow, rival, holder.holder_id, client)
        caregivers = await caregivers_of(uow, person.id)
        self._audit.write(
            session,
            AuditEntry(
                OPENED,
                "profile_claim",
                str(opened.id),
                patient_id=person.id,
                after={"status": opened.status, "account_holder_id": str(holder.holder_id)},
                args={
                    "hold_reason": opened.hold_reason,
                    "caregiver_links": [str(link.id) for link in caregivers],
                    "window_hours": int(self._window.total_seconds() // 3600),
                    "share_history": claim.share_history,
                    "caregiver_reminders": claim.caregiver_reminders,
                },
                ip=client.ip,
                user_agent=client.user_agent,
            ),
        )
        await session.flush()
        queued = await self._notices.tell(
            uow,
            opened,
            person,
            "pending" if opened.hold_reason is None else "held",
            [link.account_holder_id for link in caregivers],
        )
        opened.caregiver_notice = "queued" if queued else "none"
        log.info("profile_claim_opened", caregiver_links=len(caregivers), caregiver_notices=queued)
        return _open_claim(opened, "claimant", None, await tenant_zone(uow))

    async def _rival(self, uow: UnitOfWork, person_id: UUID) -> ProfileClaim | None:
        """Another number's open claim on the person, locked."""
        rival: ProfileClaim | None = await uow.session.scalar(
            select(ProfileClaim)
            .where(ProfileClaim.patient_id == person_id, ProfileClaim.status.in_(OPEN))
            .with_for_update()
        )
        return rival

    async def _contested(
        self, uow: UnitOfWork, rival: ProfileClaim, contender: UUID, client: Client
    ) -> ProblemError:
        """A second number matched a person already claimed: no claim opens, the code is used up, the
        earlier claim waits for the desk as contested, and the answer is the third mismatch's, which names no
        record. A claim already held for another reason, or disputed, becomes contested too, keeping any
        objection, so its claimant cannot cancel it and claim again to clear the contest (security review)."""
        now = await self._now(uow)
        if rival.status == "pending":
            await self._completion.hold(uow, rival, now, "contested", args={"contender": str(contender)})
        elif rival.hold_reason != "contested":
            before = rival.status
            rival.status, rival.hold_reason, rival.version = "held", "contested", rival.version + 1
            self._audit.write(
                uow.session,
                AuditEntry(
                    HELD,
                    "profile_claim",
                    str(rival.id),
                    patient_id=rival.patient_id,
                    after={"status": "held"},
                    args={"reason": "contested", "contender": str(contender), "previous_status": before},
                ),
            )
            await uow.session.flush()
        self._audit.write(
            uow.session,
            AuditEntry(
                CONTESTED,
                "profile_claim",
                str(rival.id),
                patient_id=rival.patient_id,
                result="CLAIM_REFUSED",
                args={"contender": str(contender), "claim_status": rival.status},
                ip=client.ip,
                user_agent=client.user_agent,
            ),
        )
        log.warning("profile_claim_contested")
        return _problem(REFUSED, "claim_refused")

    async def _match(
        self, uow: UnitOfWork, claimant: UUID, group: str, claim: ClaimRequest
    ) -> Patient | None:
        """The one person of that name and birth date in the claimant's record group, on the family of
        another holder of that group, nobody's own record yet, locked as erasure locks it; None for none or
        for more than one."""
        session = uow.session
        mine = aliased(FamilyLink)
        theirs = aliased(FamilyLink)
        candidates = (
            await session.scalars(
                select(Patient)
                .where(
                    Patient.date_of_birth == claim.date_of_birth,
                    Patient.record_group == group,
                    Patient.deleted_at.is_(None),
                    Patient.merged_into_id.is_(None),
                    exists().where(
                        theirs.patient_id == Patient.id,
                        theirs.status == "active",
                        theirs.relationship != "self",
                        theirs.account_holder_id != claimant,
                        AccountHolder.id == theirs.account_holder_id,
                        AccountHolder.status == "active",
                        AccountHolder.record_group == group,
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

    async def _mismatches(self, uow: UnitOfWork, claim_id: UUID) -> int:
        earlier = await uow.session.scalar(
            select(func.count())
            .select_from(AuditLog)
            .where(AuditLog.action == CLAIMED, AuditLog.entity_id == str(claim_id))
        )
        return earlier or 0

    async def _count_mismatch(
        self,
        uow: UnitOfWork,
        keys: TenantKeys,
        claim: ClaimRequest,
        destination: Destination,
        client: Client,
        attempt: int,
    ) -> ProblemError:
        """In the attempt's own transaction, still holding the challenge row."""
        final = attempt >= MAX_MISMATCHES
        if final:
            # Uses the code up: a new claim needs a new code, and the desk reviews the refusal (AC2).
            proof = await self._codes.redeem(
                uow, claim.claim_id, claim.code, "profile_claim", client, destination=destination
            )
            if isinstance(proof, OtpProof):
                holder = await Registry().register_verified_phone(uow.session, keys, claim.e164)
                uow.session.add(
                    ProfileClaim(id=claim.claim_id, claimant_id=holder.holder_id, status="refused")
                )
        self._audit.write(
            uow.session,
            AuditEntry(
                CLAIMED,
                "profile_claim",
                str(claim.claim_id),
                result="CLAIM_REFUSED" if final else "CLAIM_NOT_MATCHED",
                args={"attempt": attempt, "review": final},
                ip=client.ip,
                user_agent=client.user_agent,
            ),
        )
        if final:
            log.warning("profile_claim_refused", attempts=attempt)
            return _problem(REFUSED, "claim_refused")
        return _problem(NOT_MATCHED, "claim_not_matched")

    @staticmethod
    async def _now(uow: UnitOfWork) -> datetime:
        now: datetime = (await uow.session.execute(select(func.now()))).scalar_one()
        return now
