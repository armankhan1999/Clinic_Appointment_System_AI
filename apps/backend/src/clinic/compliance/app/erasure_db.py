"""The database step of an erasure, `db_rows` (E02-S06-T01; E02-S06-AC1, AC3, AC7; data LLD 5.3 "The cascade
per table").

`erase_rows` removes one subject, a patient, an account holder or both, from the tenant tables in one
transaction, child rows first: rows that only serve the person are deleted, rows other records point at are
kept with their personal columns cleared, and evidence (audit, consent ledger, rights requests, legal holds,
identity checks, merge decisions) is kept unchanged. Append-only rows go through revision 0058's
`erase_append_only`. A consent still given gets a withdrawn row, the ledger's minimal proof that it ended.
Every future visit still holding a slot (awaiting payment or the HIS, booked, pay at the counter) is
cancelled, and `identifiers_left` checks that none remains.

Retained by legal duty, never deleted here: clinical records (RC-CLIN: documents, prescriptions, reports,
teleconsults, journeys), financial and claim records (RC-FIN: payments, estimates, insurance cases) and the
complaint register (NABH). A patient who has any of them keeps the name, date of birth and hospital record
numbers those records need; everything else about the person goes now.

Not reachable here: webhook_inbox and dead_letters hold encrypted provider payloads with no column naming the
person; they age out by their own purge dates. eval_cases, checkpoints, transcripts, recordings, objects and
caches are other steps (E02-S07).

The step refuses to touch a subject that an active legal hold covers (AC3): it returns the covering hold ids
and changes nothing. A row of the subject's that also names another party a hold covers (a held holder's
conversation with the subject, their family link, a visit they booked) is left out of the cascade and
counted in `kept_for_holds` for the certificate. It takes the tenant's hold lock shared first, so a hold
being placed either is seen or waits for this transaction. It runs as the maintenance role under the
tenant's context, so FORCE row-level security keeps every statement inside the tenant, whatever ids it is
given (AC7). Rerunning it changes nothing more; `identifiers_left` is its verification.
"""

from collections.abc import Mapping, Sequence
from dataclasses import dataclass, field
from datetime import datetime
from typing import Any, Final
from uuid import UUID, uuid7

from sqlalchemy import (
    ColumnElement,
    Integer,
    Select,
    and_,
    delete,
    exists,
    false,
    func,
    literal,
    or_,
    select,
    true,
    update,
)
from sqlalchemy.dialects.postgresql import ARRAY, distinct_on
from sqlalchemy.dialects.postgresql import UUID as PG_UUID
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.sql.expression import Delete, Update

from clinic.assistant.infra.models import AgentInterrupt, AgentRun, ReplyDraft
from clinic.care.infra.models import Teleconsult
from clinic.channels.infra.models import Call, Callback, ChannelOptOut, Conversation, Message
from clinic.compliance.app.legal_holds import hold_lock_key
from clinic.compliance.infra.models import ConsentRecord, LegalHold
from clinic.db.models import Appointment, Base, EmergencyAlert, Notification, Patient
from clinic.engagement.infra.models import Complaint, Enquiry, Referral, SurveyInvitation, SurveyResponse
from clinic.estimates.infra.models import InsuranceCase
from clinic.identity.infra.models import OtpChallenge, PatientSession
from clinic.knowledge.infra.models import AnswerFeedback
from clinic.patients.infra.models import (
    AbdmTransaction,
    AccountHolder,
    FamilyLink,
    IdentityVerification,
    MergeCandidate,
    MergeDecision,
    PatientChangeRequest,
    PersonIdentifier,
    ProfileClaim,
    ScanShareToken,
)
from clinic.payments.app.ending import end_open_intents
from clinic.scheduling.infra.availability_repo import SLOT_HOLDING
from clinic.scheduling.infra.models import NoShowScore, WaitlistEntry
from clinic.shared.tenancy import current_tenant

ERASED_NAME: Final = "Deleted patient"  # as Phase 1's patient deletion (services/patients.py)
RECORD_NUMBERS: Final = ("uhid", "his_patient_id", "legacy_mrn")  # kept with retained records; ABHA never
# Tables of records kept under a legal duty; a patient with a row in any keeps name, birth date and numbers.
RETAINED_TABLES: Final = (
    "documents",
    "prescriptions",
    "reports",
    "teleconsults",
    "journeys",
    "estimates",
    "insurance_cases",
    "payment_intents",
    "complaints",
    "referrals",
)
# Documents that are the person's own copies, not records the hospital must keep: they never retain the
# identity (the s3_objects step deletes their files).
ERASABLE_DOCUMENTS: Final = ("message_media", "export", "support_attachment")
LOCK_TIMEOUT: Final = "5s"  # a row a writer holds fails the step fast; the queue retries it


@dataclass(frozen=True)
class Subject:
    patient_id: UUID | None
    account_holder_id: UUID | None

    def __post_init__(self) -> None:
        if self.patient_id is None and self.account_holder_id is None:
            raise ValueError("an erasure subject needs a patient or an account holder")


@dataclass(frozen=True)
class RowsErased:
    """What the step did: the covering holds (nothing changed), or the rows changed per table."""

    held_by: tuple[UUID, ...] = ()
    identity_retained: bool = False
    counts: dict[str, int] = field(default_factory=dict)
    # Rows of the subject's that also name another party a hold covers: kept, and listed on the certificate.
    kept_for_holds: dict[str, int] = field(default_factory=dict)


@dataclass(frozen=True)
class HeldParties:
    """Who the tenant's active holds cover, each with its covering hold ids, as revision 0055's
    retention_holds() reads them: a patient hold covers the patient; a case or complaint hold covers its
    patient and account holder, and a complaint's conversation; a covered patient's family-linked holders are
    covered too."""

    patients: Mapping[UUID, frozenset[UUID]]
    holders: Mapping[UUID, frozenset[UUID]]
    conversations: Mapping[UUID, frozenset[UUID]]

    def covering(self, subject: Subject) -> tuple[UUID, ...]:
        found: set[UUID] = set()
        if subject.patient_id is not None:
            found |= self.patients.get(subject.patient_id, frozenset())
        if subject.account_holder_id is not None:
            found |= self.holders.get(subject.account_holder_id, frozenset())
        return tuple(sorted(found))

    def free(self, patient: Any, holder: Any) -> ColumnElement[bool]:
        """Rows whose patient and account holder no hold covers."""
        return and_(true(), *_not_in(patient, self.patients), *_not_in(holder, self.holders))

    def covered_conversations(self) -> Select[UUID]:
        """Every conversation a hold covers: by its patient or account holder, or by a complaint's hold."""
        by_id = [Conversation.id.in_(list(self.conversations))] if self.conversations else []
        return select(Conversation.id).where(
            or_(~self.free(Conversation.patient_id, Conversation.account_holder_id), *by_id)
        )

    def covered_calls(self) -> Select[UUID]:
        """Every call a hold covers: by its account holder, or as part of a covered conversation."""
        by_holder = [Call.account_holder_id.in_(list(self.holders))] if self.holders else []
        return select(Call.id).where(or_(Call.conversation_id.in_(self.covered_conversations()), *by_holder))


async def held_parties(session: AsyncSession) -> HeldParties:
    rows = await session.execute(
        select(
            LegalHold.id,
            func.coalesce(LegalHold.patient_id, InsuranceCase.patient_id, Complaint.patient_id),
            func.coalesce(InsuranceCase.account_holder_id, Complaint.account_holder_id),
            Complaint.conversation_id,
        )
        .outerjoin(InsuranceCase, InsuranceCase.id == LegalHold.insurance_case_id)
        .outerjoin(Complaint, Complaint.id == LegalHold.complaint_id)
        .where(LegalHold.status == "active")
    )
    patients: dict[UUID, set[UUID]] = {}
    holders: dict[UUID, set[UUID]] = {}
    conversations: dict[UUID, set[UUID]] = {}
    for hold_id, patient_id, holder_id, conversation_id in rows:
        for found, party in ((patients, patient_id), (holders, holder_id), (conversations, conversation_id)):
            if party is not None:
                found.setdefault(party, set()).add(hold_id)
    if patients:
        links = await session.execute(
            select(FamilyLink.patient_id, FamilyLink.account_holder_id).where(
                FamilyLink.patient_id.in_(list(patients))
            )
        )
        for patient_id, holder_id in links:
            holders.setdefault(holder_id, set()).update(patients[patient_id])
    return HeldParties(
        {key: frozenset(value) for key, value in patients.items()},
        {key: frozenset(value) for key, value in holders.items()},
        {key: frozenset(value) for key, value in conversations.items()},
    )


@dataclass(frozen=True)
class _Scope:
    """The subject's rows that the cascade may touch: never one that also names a held party."""

    subject: Subject
    held: HeldParties

    def rows(self, model: Any) -> ColumnElement[bool]:
        return self.pair(model.patient_id, model.account_holder_id)

    def pair(self, patient: Any, holder: Any) -> ColumnElement[bool]:
        named = _either(patient, self.subject.patient_id, holder, self.subject.account_holder_id)
        return and_(named, self.held.free(patient, holder))

    def kept(self, patient: Any, holder: Any) -> ColumnElement[bool]:
        named = _either(patient, self.subject.patient_id, holder, self.subject.account_holder_id)
        return and_(named, ~self.held.free(patient, holder))

    def conversations(self) -> Select[UUID]:
        return select(Conversation.id).where(
            self.rows(Conversation), *_not_in(Conversation.id, self.held.conversations)
        )

    def kept_conversations(self) -> Select[UUID]:
        return select(Conversation.id).where(
            _of(self.subject, Conversation),
            or_(
                ~self.held.free(Conversation.patient_id, Conversation.account_holder_id),
                Conversation.id.in_(list(self.held.conversations)) if self.held.conversations else false(),
            ),
        )


@dataclass(frozen=True)
class Reach:
    """The subject's rows that other stores key on, held ones left out: what the erasure's inventory lists."""

    conversations: tuple[UUID, ...]
    calls: tuple[UUID, ...]
    runs: tuple[UUID, ...]


async def lock_holds(session: AsyncSession) -> HeldParties:
    """The tenant's holds, read under the hold lock taken shared until the transaction ends: no hold is
    placed while a step that read them is still changing rows. A writer holding it fails the step fast."""
    tenant_id = current_tenant().tenant_id
    await session.execute(select(func.set_config("lock_timeout", LOCK_TIMEOUT, True)))
    await session.execute(
        select(func.pg_advisory_xact_lock_shared(func.hashtextextended(hold_lock_key(tenant_id), 0)))
    )
    return await held_parties(session)


async def reach(session: AsyncSession, subject: Subject, held: HeldParties | None = None) -> Reach:
    held = held if held is not None else await held_parties(session)
    scope = _Scope(subject, held)
    conversations = tuple(await session.scalars(scope.conversations()))
    by_holder = [Call.account_holder_id == subject.account_holder_id] if subject.account_holder_id else []
    calls = await session.scalars(
        select(Call.id).where(
            or_(false(), *by_holder, Call.conversation_id.in_(conversations)),
            *_not_in(Call.account_holder_id, held.holders),
            or_(Call.conversation_id.is_(None), Call.conversation_id.not_in(scope.kept_conversations())),
        )
    )
    runs = await session.scalars(select(AgentRun.id).where(AgentRun.conversation_id.in_(conversations)))
    return Reach(conversations, tuple(calls), tuple(runs))


def _unlinked_scans(scope: _Scope) -> Select[UUID]:
    """Scan tokens on the subject's ABDM exchanges that no profile has claimed: the scan's shared profile."""
    return select(ScanShareToken.id).where(
        ScanShareToken.patient_id.is_(None),
        ScanShareToken.abdm_transaction_id.in_(select(AbdmTransaction.id).where(scope.rows(AbdmTransaction))),
    )


async def erase_rows(
    session: AsyncSession, erasure_job_id: UUID, subject: Subject, actor_id: UUID, now: datetime
) -> RowsErased:
    """The cascade, in the caller's transaction. `actor_id` is the DPO who approved the erasure: the consent
    ledger's withdrawn rows name them."""
    held = await lock_holds(session)
    if held_by := held.covering(subject):
        return RowsErased(held_by=held_by)
    scope = _Scope(subject, held)
    p, h = subject.patient_id, subject.account_holder_id
    retained = p is not None and await _has_retained_records(session, p)
    kept = await _kept_for_holds(session, scope)
    conversations = list(await session.scalars(scope.conversations()))
    kept_conversations = list(await session.scalars(scope.kept_conversations()))
    runs = list(await session.scalars(select(AgentRun.id).where(AgentRun.conversation_id.in_(conversations))))
    bidx = await _blind_indexes(session, subject)
    counts: dict[str, int] = {}

    async def run(name: str, statement: Update | Delete) -> None:
        result: Any = await session.execute(statement)
        counts[name] = counts.get(name, 0) + int(result.rowcount)

    # Identity and patients: links, change requests, numbers, sessions and codes of the subject.
    await run(
        "profile_claims",
        delete(ProfileClaim).where(scope.pair(ProfileClaim.patient_id, ProfileClaim.claimant_id)),
    )
    await run(
        "family_links",
        delete(FamilyLink).where(scope.rows(FamilyLink)),
    )
    if p is not None:
        await run(
            "patient_change_requests",
            delete(PatientChangeRequest).where(PatientChangeRequest.patient_id == p),
        )
        numbers = delete(PersonIdentifier).where(PersonIdentifier.patient_id == p)
        if retained:
            numbers = numbers.where(PersonIdentifier.kind.not_in(RECORD_NUMBERS))
        await run("person_identifiers", numbers)
        decided = select(MergeDecision.merge_candidate_id).where(
            MergeDecision.merge_candidate_id.is_not(None)
        )
        await run(
            "merge_candidates",
            delete(MergeCandidate).where(
                or_(MergeCandidate.patient_a_id == p, MergeCandidate.patient_b_id == p),
                MergeCandidate.id.not_in(decided),
                *_not_in(MergeCandidate.patient_a_id, held.patients),
                *_not_in(MergeCandidate.patient_b_id, held.patients),
            ),
        )
        await run("scan_share_tokens", delete(ScanShareToken).where(ScanShareToken.patient_id == p))
    if h is not None:
        await run("patient_sessions", delete(PatientSession).where(PatientSession.account_holder_id == h))
    # ABDM exchanges go, apart from those an identity check (evidence) or another patient's scan token points
    # at: those lose the gateway's reference, which ABDM could trace back to the person, and keep only ids,
    # outcome and timing. A scan no profile has claimed yet holds the subject's shared profile: it goes first.
    await run(
        "scan_share_tokens", delete(ScanShareToken).where(ScanShareToken.id.in_(_unlinked_scans(scope)))
    )
    evidence = select(IdentityVerification.abdm_transaction_id).where(
        IdentityVerification.abdm_transaction_id.is_not(None)
    )
    await run(
        "abdm_transactions",
        delete(AbdmTransaction).where(
            scope.rows(AbdmTransaction),
            AbdmTransaction.id.not_in(evidence),
            AbdmTransaction.id.not_in(select(ScanShareToken.abdm_transaction_id)),
        ),
    )
    await run(
        "abdm_transactions",
        update(AbdmTransaction)
        .where(scope.rows(AbdmTransaction), AbdmTransaction.gateway_txn_id.is_not(None))
        .values(gateway_txn_id=None),
    )
    await run(
        "otp_challenges",
        delete(OtpChallenge).where(
            or_(
                OtpChallenge.account_holder_id == h if h is not None else false(),
                OtpChallenge.destination_bidx.in_(bidx),
            ),
            *_not_in(OtpChallenge.account_holder_id, held.holders),
        ),
    )

    # Scheduling: waitlists go (their offers cascade); future visits are cancelled, as Phase 1 does.
    await run(
        "waitlist_entries",
        delete(WaitlistEntry).where(scope.rows(WaitlistEntry)),
    )
    if p is not None:
        booker_free = _not_in(Appointment.booked_by_account_holder_id, held.holders)
        await _cancel_future_visits(session, p, now, counts, booker_free)
        await run(
            "appointments",
            update(Appointment)
            .where(Appointment.patient_id == p, Appointment.cancel_reason.is_not(None), *booker_free)
            .values(cancel_reason=None),
        )
        scores = (
            select(NoShowScore.id)
            .join(Appointment, Appointment.id == NoShowScore.appointment_id)
            .where(*booker_free)
        )
        await _erase_append_only(
            session,
            counts,
            "no_show_scores",
            list(await session.scalars(scores.where(Appointment.patient_id == p))),
            erasure_job_id,
        )

    # Channels and the assistant: the subject's messages, drafts and interrupt payloads go; conversations,
    # calls and callbacks stay for the records that point at them, without the contact address.
    if conversations:
        await run("messages", delete(Message).where(Message.conversation_id.in_(conversations)))
        await run("reply_drafts", delete(ReplyDraft).where(ReplyDraft.conversation_id.in_(conversations)))
        await run(
            "conversations",
            update(Conversation)
            .where(Conversation.id.in_(conversations), Conversation.external_thread_key_bidx.is_not(None))
            .values(
                external_thread_key_ct=None,
                external_thread_key_bidx=None,
                status="closed",
                closed_at=func.coalesce(Conversation.closed_at, now),
                close_reason=func.coalesce(Conversation.close_reason, "erasure"),
            ),
        )
    if runs:
        await run(
            "agent_interrupts",
            update(AgentInterrupt)
            .where(AgentInterrupt.agent_run_id.in_(runs), AgentInterrupt.payload_ct.is_not(None))
            .values(payload_ct=None, enc_key_version=None),
        )
        feedback = select(AnswerFeedback.id).where(AnswerFeedback.agent_run_id.in_(runs))
        await _erase_append_only(
            session, counts, "answer_feedback", list(await session.scalars(feedback)), erasure_job_id
        )
    calls = [Call.account_holder_id == h] if h is not None else []
    await run(
        "calls",
        update(Call)
        .where(
            or_(*calls, Call.conversation_id.in_(conversations)),
            Call.remote_number_bidx.is_not(None),
            *_not_in(Call.account_holder_id, held.holders),
            *_not_in(Call.conversation_id, dict.fromkeys(kept_conversations)),
        )
        .values(remote_number_ct=None, remote_number_bidx=None, remote_number_last4=None),
    )
    await run(
        "callbacks",
        update(Callback)
        .where(
            or_(_of(subject, Callback), Callback.remote_number_bidx.in_(bidx)),
            held.free(Callback.patient_id, Callback.account_holder_id),
            Callback.remote_number_bidx.is_not(None),
        )
        .values(
            remote_number_ct=None,
            remote_number_bidx=None,
            remote_number_last4=None,
            status=func.coalesce(
                func.nullif(func.nullif(Callback.status, "open"), "attempted"),
                literal("cancelled"),
            ),
        ),
    )
    await run(
        "notifications",
        update(Notification)
        .where(
            scope.rows(Notification),
            Notification.staff_user_id.is_(None),
            Notification.variables_ct.is_not(None),
        )
        .values(variables_ct=None, enc_key_version=None),
    )
    if h is not None:
        await run("channel_opt_outs", delete(ChannelOptOut).where(ChannelOptOut.account_holder_id == h))
    alerts = [EmergencyAlert.conversation_id.in_(conversations)] if conversations else []
    await run(
        "emergency_alerts",
        update(EmergencyAlert)
        .where(
            or_(_of(subject, EmergencyAlert), *alerts),
            held.free(EmergencyAlert.patient_id, EmergencyAlert.account_holder_id),
            EmergencyAlert.telegram_user_id.is_not(None),
        )
        .values(telegram_user_id=None),
    )
    if p is not None:  # describes another person, so it goes even with the retained teleconsult
        await run(
            "teleconsults",
            update(Teleconsult)
            .where(Teleconsult.patient_id == p, Teleconsult.accompanying_adult_ct.is_not(None))
            .values(accompanying_adult_ct=None),
        )

    # Engagement: survey comments go (scores stay for NABH counts), and so do invitations and enquiries
    # that nothing else needs.
    invitations = select(SurveyInvitation.id).where(scope.rows(SurveyInvitation))
    answered = select(SurveyResponse.id).where(SurveyResponse.survey_invitation_id.in_(invitations))
    await _erase_append_only(
        session, counts, "survey_responses", list(await session.scalars(answered)), erasure_job_id
    )
    await run(
        "survey_invitations",
        delete(SurveyInvitation).where(
            scope.rows(SurveyInvitation),
            ~exists().where(SurveyResponse.survey_invitation_id == SurveyInvitation.id),
        ),
    )
    await run(
        "enquiries",
        delete(Enquiry).where(scope.rows(Enquiry), ~exists().where(Referral.enquiry_id == Enquiry.id)),
    )

    counts["consent_records"] = await _withdraw_consents(session, subject, erasure_job_id, actor_id)

    if p is not None:
        named: dict[str, Any] = {} if retained else {"full_name": ERASED_NAME, "date_of_birth": None}
        await run(
            "patients",
            update(Patient)
            .where(Patient.id == p)
            .values(
                **named,
                phone=None,
                phone_ct=None,
                phone_bidx=None,
                phone_last4=None,
                telegram_user_id=None,
                sex=None,
                preferred_locale=None,
                pincode=None,
                name_phonetic=None,
                name_translit=None,
                consent_review_due_at=None,
                deleted_at=func.coalesce(Patient.deleted_at, now),
            ),
        )
    if h is not None:
        await run(
            "account_holders",
            update(AccountHolder)
            .where(AccountHolder.id == h)
            .values(
                phone_ct=None,
                phone_bidx=None,
                phone_last4=None,
                phone_verified_at=None,
                whatsapp_wa_id_ct=None,
                whatsapp_wa_id_bidx=None,
                telegram_user_id=None,
                email_ct=None,
                email_bidx=None,
                email_verified_at=None,
                display_name=None,
                status="erased",
                erased_at=func.coalesce(AccountHolder.erased_at, now),
            ),
        )
    return RowsErased(identity_retained=retained, counts=counts, kept_for_holds=kept)


async def identifiers_left(
    session: AsyncSession, subject: Subject, *, identity_retained: bool, now: datetime
) -> dict[str, int]:
    """Per table, the rows that still carry one of the subject's identifiers (the step's verification): every
    count is 0 after `erase_rows`, apart from what the retained records keep."""
    p, h = subject.patient_id, subject.account_holder_id
    held = await held_parties(session)
    scope = _Scope(subject, held)
    conversations = scope.conversations()
    runs = select(AgentRun.id).where(AgentRun.conversation_id.in_(conversations))
    checks: dict[str, Any] = {
        "profile_claims": select(ProfileClaim.id).where(
            scope.pair(ProfileClaim.patient_id, ProfileClaim.claimant_id)
        ),
        "family_links": select(FamilyLink.id).where(scope.rows(FamilyLink)),
        "abdm_transactions": select(AbdmTransaction.id).where(
            scope.rows(AbdmTransaction), AbdmTransaction.gateway_txn_id.is_not(None)
        ),
        "scan_share_tokens": select(ScanShareToken.id).where(
            or_(
                ScanShareToken.patient_id == p if p is not None else false(),
                ScanShareToken.id.in_(_unlinked_scans(scope)),
            )
        ),
        "waitlist_entries": select(WaitlistEntry.id).where(scope.rows(WaitlistEntry)),
        "messages": select(Message.id).where(Message.conversation_id.in_(conversations)),
        "reply_drafts": select(ReplyDraft.id).where(ReplyDraft.conversation_id.in_(conversations)),
        "conversations": select(Conversation.id).where(
            Conversation.id.in_(conversations), Conversation.external_thread_key_bidx.is_not(None)
        ),
        "agent_interrupts": select(AgentInterrupt.id).where(
            AgentInterrupt.agent_run_id.in_(runs), AgentInterrupt.payload_ct.is_not(None)
        ),
        "answer_feedback": select(AnswerFeedback.id).where(AnswerFeedback.agent_run_id.in_(runs)),
        "calls": select(Call.id).where(
            or_(
                Call.account_holder_id == h if h is not None else false(),
                Call.conversation_id.in_(conversations),
            ),
            Call.remote_number_bidx.is_not(None),
            *_not_in(Call.account_holder_id, held.holders),
            Call.conversation_id.not_in(scope.kept_conversations()),
        ),
        "callbacks": select(Callback.id).where(
            scope.rows(Callback), Callback.remote_number_bidx.is_not(None)
        ),
        "notifications": select(Notification.id).where(
            scope.rows(Notification),
            Notification.staff_user_id.is_(None),
            Notification.variables_ct.is_not(None),
        ),
        "emergency_alerts": select(EmergencyAlert.id).where(
            scope.rows(EmergencyAlert), EmergencyAlert.telegram_user_id.is_not(None)
        ),
        "survey_responses": select(SurveyResponse.id).where(
            SurveyResponse.survey_invitation_id.in_(
                select(SurveyInvitation.id).where(scope.rows(SurveyInvitation))
            ),
            SurveyResponse.comment_ct.is_not(None),
        ),
    }
    if p is not None:
        booker_free = _not_in(Appointment.booked_by_account_holder_id, held.holders)
        numbers = select(PersonIdentifier.id).where(PersonIdentifier.patient_id == p)
        if identity_retained:
            numbers = numbers.where(PersonIdentifier.kind.not_in(RECORD_NUMBERS))
        named = (
            [Patient.full_name != ERASED_NAME, Patient.date_of_birth.is_not(None)]
            if not identity_retained
            else []
        )
        checks |= {
            "patients": select(Patient.id).where(
                Patient.id == p,
                or_(
                    *named,
                    Patient.phone.is_not(None),
                    Patient.phone_bidx.is_not(None),
                    Patient.telegram_user_id.is_not(None),
                    Patient.pincode.is_not(None),
                    Patient.name_phonetic.is_not(None),
                    Patient.name_translit.is_not(None),
                ),
            ),
            "person_identifiers": numbers,
            "patient_change_requests": select(PatientChangeRequest.id).where(
                PatientChangeRequest.patient_id == p
            ),
            "appointments": select(Appointment.id).where(
                Appointment.patient_id == p, Appointment.cancel_reason.is_not(None), *booker_free
            ),
            "future_visits": select(Appointment.id).where(_future_visit(p, now), *booker_free),
            "no_show_scores": select(NoShowScore.id)
            .join(Appointment, Appointment.id == NoShowScore.appointment_id)
            .where(Appointment.patient_id == p, *booker_free),
            "teleconsults": select(Teleconsult.id).where(
                Teleconsult.patient_id == p, Teleconsult.accompanying_adult_ct.is_not(None)
            ),
        }
    if h is not None:
        checks |= {
            "account_holders": select(AccountHolder.id).where(
                AccountHolder.id == h,
                or_(
                    AccountHolder.phone_bidx.is_not(None),
                    AccountHolder.whatsapp_wa_id_bidx.is_not(None),
                    AccountHolder.email_bidx.is_not(None),
                    AccountHolder.telegram_user_id.is_not(None),
                    AccountHolder.display_name.is_not(None),
                    AccountHolder.status != "erased",
                ),
            ),
            "patient_sessions": select(PatientSession.id).where(PatientSession.account_holder_id == h),
            "otp_challenges": select(OtpChallenge.id).where(OtpChallenge.account_holder_id == h),
            "channel_opt_outs": select(ChannelOptOut.id).where(ChannelOptOut.account_holder_id == h),
        }
    left: dict[str, int] = {}
    for name, rows in checks.items():
        left[name] = int(await session.scalar(select(func.count()).select_from(rows.subquery())) or 0)
    return left


def _of(subject: Subject, model: Any) -> ColumnElement[bool]:
    """The model's rows that name the subject's patient or account holder."""
    return _either(model.patient_id, subject.patient_id, model.account_holder_id, subject.account_holder_id)


def _either(
    patient: Any, patient_id: UUID | None, holder: Any, holder_id: UUID | None
) -> ColumnElement[bool]:
    named = [
        column == value for column, value in ((patient, patient_id), (holder, holder_id)) if value is not None
    ]
    return or_(false(), *named)


def _not_in(column: Any, ids: Mapping[UUID, object]) -> list[ColumnElement[bool]]:
    """`column` is NULL or none of `ids`; nothing to add when there are none."""
    return [or_(column.is_(None), column.not_in(list(ids)))] if ids else []


async def _kept_for_holds(session: AsyncSession, scope: _Scope) -> dict[str, int]:
    """Per table, the subject's rows the cascade leaves alone because they also name a held party."""
    kept_conversations = scope.kept_conversations()
    checks: dict[str, Any] = {
        "conversations": kept_conversations,
        "messages": select(Message.id).where(Message.conversation_id.in_(kept_conversations)),
        "family_links": select(FamilyLink.id).where(
            scope.kept(FamilyLink.patient_id, FamilyLink.account_holder_id)
        ),
        "waitlist_entries": select(WaitlistEntry.id).where(
            scope.kept(WaitlistEntry.patient_id, WaitlistEntry.account_holder_id)
        ),
        "callbacks": select(Callback.id).where(scope.kept(Callback.patient_id, Callback.account_holder_id)),
        "notifications": select(Notification.id).where(
            scope.kept(Notification.patient_id, Notification.account_holder_id)
        ),
        "survey_invitations": select(SurveyInvitation.id).where(
            scope.kept(SurveyInvitation.patient_id, SurveyInvitation.account_holder_id)
        ),
        "enquiries": select(Enquiry.id).where(scope.kept(Enquiry.patient_id, Enquiry.account_holder_id)),
        "profile_claims": select(ProfileClaim.id).where(
            scope.kept(ProfileClaim.patient_id, ProfileClaim.claimant_id)
        ),
        "abdm_transactions": select(AbdmTransaction.id).where(
            scope.kept(AbdmTransaction.patient_id, AbdmTransaction.account_holder_id)
        ),
    }
    if (patient_id := scope.subject.patient_id) is not None and scope.held.holders:
        by_held = Appointment.booked_by_account_holder_id.in_(list(scope.held.holders))
        checks["appointments"] = select(Appointment.id).where(Appointment.patient_id == patient_id, by_held)
        checks["no_show_scores"] = (
            select(NoShowScore.id)
            .join(Appointment, Appointment.id == NoShowScore.appointment_id)
            .where(Appointment.patient_id == patient_id, by_held)
        )
    kept: dict[str, int] = {}
    for name, rows in checks.items():
        if count := int(await session.scalar(select(func.count()).select_from(rows.subquery())) or 0):
            kept[name] = count
    return kept


async def _has_retained_records(session: AsyncSession, patient_id: UUID) -> bool:
    tables = Base.metadata.tables
    for name in RETAINED_TABLES:
        table = tables[name]
        kept = [table.c.kind.not_in(ERASABLE_DOCUMENTS)] if name == "documents" else []
        if await session.scalar(select(exists().where(table.c.patient_id == patient_id, *kept))):
            return True
    return False


async def _blind_indexes(session: AsyncSession, subject: Subject) -> list[bytes]:
    """The subject's phone, WhatsApp and email blind indexes, read before they are cleared: codes and
    callbacks sent to those numbers without an account holder are found by them."""
    found: list[bytes | None] = []
    if subject.patient_id is not None:
        found.append(await session.scalar(select(Patient.phone_bidx).where(Patient.id == subject.patient_id)))
    if subject.account_holder_id is not None:
        row = (
            await session.execute(
                select(
                    AccountHolder.phone_bidx, AccountHolder.whatsapp_wa_id_bidx, AccountHolder.email_bidx
                ).where(AccountHolder.id == subject.account_holder_id)
            )
        ).first()
        if row is not None:
            found += list(row)
    return [value for value in found if value is not None]


async def _cancel_future_visits(
    session: AsyncSession,
    patient_id: UUID,
    now: datetime,
    counts: dict[str, int],
    booker_free: Sequence[ColumnElement[bool]],
) -> None:
    """Every visit still holding a slot (awaiting payment or the HIS, booked, pay at the counter) is
    cancelled, apart from one a held account holder booked: that one is kept with the hold."""
    upcoming = (
        await session.scalars(
            select(Appointment).where(_future_visit(patient_id, now), *booker_free).with_for_update()
        )
    ).all()
    for appointment in upcoming:
        appointment.status = "cancelled"
        appointment.cancelled_at = now
        appointment.cancelled_by_kind = "system"
        await end_open_intents(session, appointment.id, actor="system")
    await session.flush()
    counts["appointments_cancelled"] = len(upcoming)


def _future_visit(patient_id: UUID, now: datetime) -> ColumnElement[bool]:
    return and_(
        Appointment.patient_id == patient_id,
        Appointment.status.in_(SLOT_HOLDING),
        Appointment.start_time > now,
    )


async def _erase_append_only(
    session: AsyncSession, counts: dict[str, int], table: str, ids: Sequence[UUID], erasure_job_id: UUID
) -> None:
    """Revision 0058's function for template T5 tables, which refuse UPDATE and DELETE to everyone else."""
    if not ids:
        counts[table] = counts.get(table, 0)
        return
    schema = str(session.get_bind().get_execution_options()["schema_translate_map"][None])
    erased = await session.scalar(
        select(
            getattr(func, schema).erase_append_only(
                literal(table),
                literal(list(ids), ARRAY(PG_UUID(as_uuid=True))),
                literal(erasure_job_id),
                type_=Integer(),
            )
        )
    )
    counts[table] = counts.get(table, 0) + int(erased or 0)


async def _withdraw_consents(
    session: AsyncSession, subject: Subject, erasure_job_id: UUID, actor_id: UUID
) -> int:
    """A withdrawn row for every purpose whose newest row is still `given`: the patient's rows, and the
    holder's own rows (no person on them)."""
    subjects: list[ColumnElement[bool]] = []
    if subject.patient_id is not None:
        subjects.append(ConsentRecord.patient_id == subject.patient_id)
    if subject.account_holder_id is not None:
        subjects.append(
            (ConsentRecord.account_holder_id == subject.account_holder_id)
            & ConsentRecord.patient_id.is_(None)
        )
    added = 0
    for who in subjects:
        newest = (
            await session.scalars(
                select(ConsentRecord)
                .where(who)
                .ext(distinct_on(ConsentRecord.purpose))
                .order_by(ConsentRecord.purpose, ConsentRecord.recorded_at.desc(), ConsentRecord.id.desc())
            )
        ).all()
        for row in newest:
            if row.action != "given":
                continue
            session.add(
                ConsentRecord(
                    id=uuid7(),
                    patient_id=row.patient_id,
                    account_holder_id=row.account_holder_id,
                    purpose=row.purpose,
                    action="withdrawn",
                    notice_version_id=row.notice_version_id,
                    locale=row.locale,
                    channel=row.channel,
                    actor_kind="staff_verbal",
                    actor_id=actor_id,
                    on_behalf_of_minor=False,
                    evidence_ref=f"erasure:{erasure_job_id}",
                )
            )
            added += 1
    await session.flush()
    return added
