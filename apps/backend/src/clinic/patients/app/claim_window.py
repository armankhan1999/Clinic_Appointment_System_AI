"""The dispute window of a profile claim (E06-S06; user decision 24 Dec 2026, D-92; revision 0046).

A matching claim is `pending` until `completes_at`: the caregiver's links stay as they are and the claimant
gets nothing of the record. The claimant and every current caregiver are told at once (purpose
`profile_claim`, urgent, so quiet hours never eat into the window). A caregiver's dispute keeps the claim
`disputed` until the front desk upholds or rejects it (`claim_review`); the claimant can cancel it.

`ClaimCompletion.complete` moves the person, for the job `profile_claims.complete_due` at the end of the
window and for the desk's uphold. It re-reads everything at that moment (checklist 4): a person erased,
merged, moved to another record group or with an owner of their own by now, or a claimant blocked or with a
profile of their own, cancels the claim instead. Otherwise, in one transaction: the claimant's holder gets
a `self` link to the person; each caregiver link ends `revoked` with `can_book` false, keeping
`can_view_history` and `receives_reminders` only as the claimant chose (a revoked link with `can_book` false
is one a claim ended, and `reminder_recipients` reads it so); a `name_dob_match` identity verification is
recorded; each caregiver's waiting date-of-birth requests are closed; the consent the claimant agreed to is
recorded, or, when that text was replaced during the window, the person is asked for their consent at the
next interaction.

Notices carry the person's name, the stage and the time the window ends; logs carry ids and counts only.
"""

import uuid
from collections.abc import Iterable, Sequence
from datetime import datetime
from typing import Final, Literal
from uuid import UUID
from zoneinfo import ZoneInfo

import structlog
from sqlalchemy import select

from clinic.channels.app.outbound import Notice, Outbound
from clinic.channels.domain.errors import TemplateRenderFailed
from clinic.db.models import ClinicSettings, Patient
from clinic.identity.app.staff_auth import Client
from clinic.patients.app.chain_record import DEFAULT_TIMEZONE
from clinic.patients.app.family import mirror_holder_contacts
from clinic.patients.app.family_edits import close_pending
from clinic.patients.infra.models import AccountHolder, FamilyLink, IdentityVerification, ProfileClaim
from clinic.shared.crypto import Crypto
from clinic.shared.db.unit_of_work import UnitOfWork
from clinic.shared.ports import AuditEntry, AuditWriter, ConsentChecker, ConsentGiven

log = structlog.get_logger(__name__)

JOB_NAME: Final = "profile_claims.complete_due"
CLAIMED: Final = "family.profile_claimed"
OPENED: Final = "family.profile_claim_opened"
DISPUTED: Final = "family.profile_claim_disputed"
CANCELLED: Final = "family.profile_claim_cancelled"
DECIDED: Final = "family.profile_claim_decided"
OPEN: Final = ("pending", "disputed")
# Claims completed per tenant and run; the next run, minutes later, takes the rest.
BATCH: Final = 100
CLAIM_CLOSED: Final = "The person took over their own profile, so the request was closed."
UNTIL_FORMAT: Final = "%d %b %Y, %H:%M"

type Stage = Literal["pending", "disputed", "completed", "cancelled", "rejected"]
type Ended = Literal["completed", "cancelled"]


async def tenant_zone(uow: UnitOfWork) -> ZoneInfo:
    return ZoneInfo(await uow.session.scalar(select(ClinicSettings.timezone)) or DEFAULT_TIMEZONE)


async def caregivers_of(uow: UnitOfWork, person_id: UUID, *, lock: bool = False) -> Sequence[FamilyLink]:
    """The active links of other holders to the person: the people a claim takes the person from."""
    query = select(FamilyLink).where(
        FamilyLink.patient_id == person_id, FamilyLink.status == "active", FamilyLink.relationship != "self"
    )
    return (await uow.session.scalars(query.with_for_update() if lock else query)).all()


class ClaimNotices:
    """`profile_claim` notices to the claimant and the caregivers, in the caller's transaction, so a
    rolled-back change sends nothing. A hospital without an approved template still decides: the skip is
    logged."""

    def __init__(self, outbound: Outbound | None) -> None:
        self._outbound = outbound

    async def tell(
        self, uow: UnitOfWork, claim: ProfileClaim, person: Patient, stage: Stage, caregivers: Iterable[UUID]
    ) -> None:
        if self._outbound is None or person.full_name is None or claim.completes_at is None:
            return
        until = claim.completes_at.astimezone(await tenant_zone(uow)).strftime(UNTIL_FORMAT)
        for holder in dict.fromkeys((claim.claimant_id, *caregivers)):
            try:
                async with uow.session.begin_nested():
                    sent = await self._outbound.notify(
                        uow,
                        Notice(
                            purpose="profile_claim",
                            account_holder_id=holder,
                            values={"person_name": person.full_name, "stage": stage, "until": until},
                            patient_id=person.id,
                            urgent=stage == "pending",
                            idempotency_key=f"profile_claim:{claim.id}:{stage}:{holder}",
                        ),
                    )
            except TemplateRenderFailed:
                log.warning("profile_claim_not_rendered", claim_id=str(claim.id), stage=stage)
                continue
            log.info("profile_claim_notice", stage=stage, outcome=sent.outcome, skip_reason=sent.skip_reason)


class ClaimCompletion:
    def __init__(
        self, consents: ConsentChecker, audit: AuditWriter, crypto: Crypto, notices: ClaimNotices
    ) -> None:
        self._consents = consents
        self._audit = audit
        self._crypto = crypto
        self._notices = notices

    async def complete_due(self, uow: UnitOfWork, now: datetime) -> int:
        """The job: every pending claim whose window has ended, each as one change. A claim a dispute or a
        cancel holds right now is skipped, and that change finds it no longer pending only if this run
        committed first."""
        due = (
            await uow.session.scalars(
                select(ProfileClaim)
                .where(ProfileClaim.status == "pending", ProfileClaim.completes_at <= now)
                .order_by(ProfileClaim.completes_at)
                .limit(BATCH)
                .with_for_update(skip_locked=True)
            )
        ).all()
        for claim in due:
            await self.complete(uow, claim, now)
        if due:
            log.info("profile_claims_completed", job=JOB_NAME, count=len(due))
        return len(due)

    async def complete(
        self,
        uow: UnitOfWork,
        claim: ProfileClaim,
        now: datetime,
        *,
        staff_id: UUID | None = None,
        client: Client | None = None,
    ) -> Ended:
        """`claim` is locked by the caller and open; it ends `completed`, or `cancelled` when the record or
        the claimant changed during the window."""
        session = uow.session
        if claim.patient_id is None:
            raise ValueError("a refused claim has no person to move")
        person = await session.scalar(select(Patient).where(Patient.id == claim.patient_id).with_for_update())
        claimant = await session.get(AccountHolder, claim.claimant_id)
        if person is None or claimant is None:
            raise LookupError("a claim's person and claimant are kept by their foreign keys")
        if refusal := await self._changed(uow, claim, person, claimant):
            await self._close(uow, claim, person, now, "cancelled", refusal, staff_id=staff_id, client=client)
            return "cancelled"
        caregivers = await caregivers_of(uow, person.id, lock=True)
        for link in caregivers:
            link.status, link.revoked_at, link.can_book = "revoked", now, False
            link.can_view_history = claim.share_history
            link.receives_reminders = claim.caregiver_reminders
            link.version += 1
        await session.flush()
        closed = [
            request
            for link in caregivers
            for request in await close_pending(
                session,
                person.id,
                reason=CLAIM_CLOSED,
                staff_id=staff_id,
                requested_by=link.account_holder_id,
            )
        ]
        keys = await self._crypto.keys(uow.context)
        await mirror_holder_contacts(session, keys, claimant.id, person)
        consent_id = await self._consent(uow, claim, person, now)
        person.version += 1
        session.add(
            FamilyLink(
                id=uuid.uuid7(),
                account_holder_id=claimant.id,
                patient_id=person.id,
                relationship="self",
                consent_record_id=consent_id,
                verified_at=claim.created_at,
            )
        )
        session.add(
            IdentityVerification(
                id=uuid.uuid7(),
                patient_id=person.id,
                account_holder_id=claimant.id,
                method="name_dob_match",
                outcome="passed",
                evidence_doc={"matched": ["full_name", "date_of_birth"], "otp": "profile_claim"},
            )
        )
        claim.status, claim.closed_at, claim.version = "completed", now, claim.version + 1
        claim.updated_by = staff_id
        self._audit.write(
            session,
            AuditEntry(
                CLAIMED,
                "patient",
                str(person.id),
                patient_id=person.id,
                after={"account_holder_id": str(claimant.id), "reason": "claimed"},
                args={
                    "claim_id": str(claim.id),
                    "caregiver_links": [str(link.id) for link in caregivers],
                    "closed_change_requests": [str(request) for request in closed],
                    "share_history": claim.share_history,
                    "caregiver_reminders": claim.caregiver_reminders,
                    "consent_recorded": consent_id is not None,
                    "by": "staff" if staff_id is not None else JOB_NAME,
                },
                ip=None if client is None else client.ip,
                user_agent=None if client is None else client.user_agent,
            ),
        )
        await session.flush()
        await self._notices.tell(
            uow, claim, person, "completed", [link.account_holder_id for link in caregivers]
        )
        log.info("profile_claimed", caregiver_links=len(caregivers), consent_recorded=consent_id is not None)
        return "completed"

    async def close(
        self,
        uow: UnitOfWork,
        claim: ProfileClaim,
        now: datetime,
        status: Literal["cancelled", "rejected"],
        reason: str,
        *,
        staff_id: UUID | None = None,
        client: Client | None = None,
    ) -> None:
        """Ends an open claim without moving the person; the caregivers keep everything."""
        if claim.patient_id is None:
            raise ValueError("a refused claim is reviewed, never closed")
        person = await uow.session.get(Patient, claim.patient_id)
        if person is None:
            raise LookupError("a claim's person is kept by its foreign key")
        await self._close(uow, claim, person, now, status, reason, staff_id=staff_id, client=client)

    async def _close(
        self,
        uow: UnitOfWork,
        claim: ProfileClaim,
        person: Patient,
        now: datetime,
        status: Literal["cancelled", "rejected"],
        reason: str,
        *,
        staff_id: UUID | None,
        client: Client | None,
    ) -> None:
        claim.status, claim.closed_at, claim.version = status, now, claim.version + 1
        claim.updated_by = staff_id
        self._audit.write(
            uow.session,
            AuditEntry(
                CANCELLED if status == "cancelled" else DECIDED,
                "profile_claim",
                str(claim.id),
                patient_id=person.id,
                after={"status": status},
                args={"reason": reason} if status == "cancelled" else {"decision": "rejected"},
                ip=None if client is None else client.ip,
                user_agent=None if client is None else client.user_agent,
            ),
        )
        await uow.session.flush()
        caregivers = await caregivers_of(uow, person.id)
        await self._notices.tell(uow, claim, person, status, [link.account_holder_id for link in caregivers])
        log.info("profile_claim_closed", status=status, reason=reason if status == "cancelled" else None)

    async def _changed(
        self, uow: UnitOfWork, claim: ProfileClaim, person: Patient, claimant: AccountHolder
    ) -> str | None:
        """Why the claim can no longer move the person, as an audit code; None when it still can."""
        if person.deleted_at is not None or person.merged_into_id is not None:
            return "record_closed"
        if claimant.status != "active":
            return "holder_blocked"
        if person.record_group != claimant.record_group:
            return "record_group_changed"
        owned = await uow.session.scalar(
            select(FamilyLink.id).where(
                FamilyLink.relationship == "self",
                FamilyLink.status == "active",
                (FamilyLink.patient_id == person.id) | (FamilyLink.account_holder_id == claimant.id),
            )
        )
        return "own_profile_exists" if owned is not None else None

    async def _consent(
        self, uow: UnitOfWork, claim: ProfileClaim, person: Patient, now: datetime
    ) -> UUID | None:
        session = uow.session
        notice = None
        if claim.notice_version_id is not None:
            notice = await self._consents.published_by_id(session, claim.notice_version_id)
        if notice is None or notice.kind != "consent_text":
            # The text agreed to was replaced during the window: the person is asked again (E06-S07-AC3).
            person.consent_review_due_at = now
            return None
        person.consent_review_due_at = None
        return await self._consents.record(
            session,
            ConsentGiven(
                purpose="booking_and_reminders",
                notice=notice,
                channel="web",
                actor_kind="patient",
                patient_id=person.id,
                account_holder_id=claim.claimant_id,
                evidence_ref=f"otp:{claim.id}",
            ),
        )
