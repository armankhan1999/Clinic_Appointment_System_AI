"""Verifying and deciding data rights requests (E02-S04-T03; E02-S04-AC2, AC4 to AC6; backend LLD 7.3 POST
/rights-requests/{request_id}/verify-identity and /decide; data LLD 3.15).

Identity (AC2). A request from the patient app starts verified: its session signed in with a one-time code
(P8-S03). A desk, email or chat request is verified when the DPO records it, and only after the requester has
signed in to the patient app with a code since the request was logged. The requester is the request's account
holder. A desk request about a person may name none: then it is the person's only linked holder, or the one
the DPO names among several, and with several linked and none named the check is refused (`holder_not_named`)
rather than any one of them counting. A holder counts only if their link existed when the request was logged
and is still active, so someone who joined the family afterwards cannot verify it. Only that holder's sign-in
counts, and the request then shows who it was (`account_holder_id`). "Since" is the row's own
`created_at`, which the database stamps, never `received_at`, which the desk may set into the past: a
back-dated request must not let an older sign-in count. The holder who matched is recorded on the request and
in the event note. Nothing is shared or changed before; a decision on an unverified request is refused.

The family link. A request names a person and the holder who asked for them. If that link has ended since the
request arrived, the holder may no longer act for the person: the identity check and an approval are refused
(`link_ended`), the export is not built, and a rejection closes the request without telling the former holder
the reason, which may be about the person.

Decisions (re-authentication within the step-up window, against the version read; the person deciding has
`rights_requests.manage`):

- A rejection needs a reason. It closes the request, is audited, and sends the account holder the reason with
  the grievance route: the hospital's DPO, then the Data Protection Board of India (AC6). Without a saved
  DPO contact a rejection is refused, since the route could not be given.
- An approved access request gets an export job, and `rights_request.export_requested` has the file built on
  the `exports` queue (`rights_export.py`, AC4). The request stays `in_progress` until the export is
  delivered through the link and OTP viewer (P8-S05).
- A correction to name or date of birth is decided by a person with a reason (AC5). An approval carries the
  corrected values and makes them through the patients context's identity correction, the desk's own
  service, with its permission check, version check, audit and `person.updated`; it then closes the request.
  No AI tool reaches either service.
- An approved erasure waits as `approved` for the erasure cascade (E02-S06).
- Other kinds are closed as `completed` with the decision.

The audit rows and events never carry the reason text: it may hold personal data, and stays on the request.
"""

from collections.abc import Callable
from dataclasses import dataclass
from datetime import date, datetime, timedelta
from typing import Final, Literal, Protocol
from uuid import UUID, uuid7

import structlog
from sqlalchemy import ColumnElement, select
from sqlalchemy.ext.asyncio import AsyncSession

from clinic.analytics.infra.models import ExportJob
from clinic.channels.app.outbound import Notice, Sent
from clinic.channels.domain.errors import TemplateRenderFailed
from clinic.compliance.app import erasure
from clinic.compliance.app.rights import CLOSED, PRINCIPAL_KINDS, RightsView, _event, _view, require_principal
from clinic.compliance.infra.models import PrivacyContact, RightsRequest
from clinic.identity.app.access import HOSPITAL, StaffPrincipal
from clinic.identity.app.staff_auth import Client
from clinic.identity.domain.permissions import Permission
from clinic.identity.infra.models import PatientSession
from clinic.patients.app.family_edits import MemberEdit
from clinic.patients.contracts import linked
from clinic.patients.infra.models import FamilyLink
from clinic.payments.app.common import require_fresh_sign_in
from clinic.services.availability import utc_now
from clinic.shared.db.unit_of_work import SessionSource, UnitOfWork
from clinic.shared.errors import Conflict, FieldProblem, NotFound, PreconditionFailed, ValidationProblem
from clinic.shared.events import RIGHTS_EXPORT_REQUESTED
from clinic.shared.origin import Origin
from clinic.shared.outbox import DomainEvent
from clinic.shared.ports import AuditEntry, AuditWriter
from clinic.shared.tenancy import current_tenant

log = structlog.get_logger(__name__)

type Decision = Literal["approved", "rejected"]

REASON_MAX: Final = 1000
BOARD: Final = "Data Protection Board of India"
VERIFIED: Final = "rights_request.verified"
DECIDED: Final = "rights_request.decided"
CHANGED_MEANWHILE: Final = "This request was changed by someone else. Reload it and try again."
NOT_AWAITING: Final = "This request is not waiting for an identity check."
NOT_SIGNED_IN: Final = (
    "The requester has not signed in to the patient app with a one-time code since the request arrived. "
    "Ask them to sign in, then record the check."
)
NOT_VERIFIED: Final = "Verify the requester's identity before deciding."
HOLDER_NOT_NAMED: Final = (
    "Several family accounts are linked to this person. Choose the one who made the request, then record the "
    "check."
)
NO_HOLDER: Final = "No family account is linked to this person, so no sign-in can prove who asked."
OTHER_HOLDER: Final = "This request names another account holder."
NOT_LINKED: Final = "This account is not linked to the person."
LINK_ENDED: Final = (
    "The requester is no longer linked to this person in their family account, so they cannot act for them. "
    "Reject the request, or log a new one from someone who can."
)
DECIDED_ALREADY: Final = "This request has already been decided."
NO_DPO: Final = "Save the DPO contact in the privacy settings first: a refusal must name it."
STEP_UP: Final = "Please sign in again to decide this request."
NO_PERSON: Final = "This correction names no person. Reject it, or log a request for the person."
NO_SUBJECT: Final = "This erasure names no person or account. Reject it, or log a request for the person."


@dataclass(frozen=True, slots=True)
class Correction:
    """The corrected values of an approved correction, against the person version read."""

    person_version: int
    full_name: str | None = None
    date_of_birth: date | None = None


class Notifier(Protocol):
    async def notify(self, uow: UnitOfWork, notice: Notice) -> Sent: ...


class IdentityCorrector(Protocol):
    """The patients context's desk correction (backend LLD 7.3 PATCH /persons/{person_id})."""

    async def correct_person(
        self,
        principal: StaffPrincipal,
        person_id: UUID,
        change: MemberEdit,
        expected_version: int,
        client: Client,
    ) -> object: ...


class RightsDecisions:
    def __init__(
        self,
        sessions: SessionSource,
        audit: AuditWriter,
        notifier: Notifier,
        identity: IdentityCorrector,
        *,
        step_up_max_age: timedelta,
        clock: Callable[[], datetime] = utc_now,
    ) -> None:
        self._sessions = sessions
        self._audit = audit
        self._notifier = notifier
        self._identity = identity
        self._step_up_max_age = step_up_max_age
        self._clock = clock

    async def verify_identity(
        self,
        principal: StaffPrincipal,
        request_id: UUID,
        expected_version: int,
        origin: Origin,
        *,
        account_holder_id: UUID | None = None,
    ) -> RightsView:
        """`account_holder_id`: the holder the DPO names as the requester, for a desk request about a person
        that names none."""
        principal.access.authorize(Permission.RIGHTS_REQUESTS_MANAGE, HOSPITAL)
        async with UnitOfWork(self._sessions, current_tenant()) as uow:
            row = await _locked(uow.session, request_id)
            if row.version != expected_version:
                raise PreconditionFailed(CHANGED_MEANWHILE)
            if row.status != "awaiting_verification":
                raise Conflict(NOT_AWAITING, reason="not_awaiting_verification")
            if await link_ended(uow.session, row):
                raise Conflict(LINK_ENDED, reason="link_ended")
            holder_id = await _requester(uow.session, row, account_holder_id)
            if row.kind in PRINCIPAL_KINDS and row.patient_id is not None:
                await require_principal(uow.session, holder_id, row.patient_id, self._clock())
            if not await _signed_in_since(uow.session, holder_id, row.created_at):
                raise Conflict(NOT_SIGNED_IN, reason="not_signed_in")
            row.account_holder_id = holder_id
            row.status, row.verified_at = "verified", self._clock()
            row.version += 1
            note = f"patient_otp_sign_in holder:{holder_id}"
            uow.session.add(_event(row.id, "verified", f"staff:{principal.user_id}", note))
            await uow.session.flush()
            self._audit.write(
                uow.session,
                AuditEntry(
                    VERIFIED,
                    "rights_requests",
                    str(row.id),
                    patient_id=row.patient_id,
                    args={"method": "patient_otp_sign_in", "account_holder_id": str(holder_id)},
                    ip=origin.ip,
                    user_agent=origin.user_agent,
                ),
            )
            log.info(VERIFIED, kind=row.kind)
            return _view(row)

    async def decide(
        self,
        principal: StaffPrincipal,
        request_id: UUID,
        decision: Decision,
        expected_version: int,
        origin: Origin,
        *,
        reason: str | None = None,
        correction: Correction | None = None,
    ) -> RightsView:
        principal.access.authorize(Permission.RIGHTS_REQUESTS_MANAGE, HOSPITAL)
        async with UnitOfWork(self._sessions, current_tenant()) as uow:
            await require_fresh_sign_in(uow, principal, self._step_up_max_age, STEP_UP)
            row = await _locked(uow.session, request_id)
            reason = _checked(row, decision, expected_version, reason, correction)
            if decision == "approved" and await link_ended(uow.session, row):
                raise Conflict(LINK_ENDED, reason="link_ended")
            if decision == "approved":
                await _principal_check(uow.session, row, self._clock())
            person_id = row.patient_id
        if decision == "approved" and correction is not None and person_id is not None:
            # The desk's service, in its own transaction: a failure there leaves the request undecided.
            change = MemberEdit(full_name=correction.full_name, date_of_birth=correction.date_of_birth)
            await self._identity.correct_person(
                principal, person_id, change, correction.person_version, Client(origin.ip, origin.user_agent)
            )
        async with UnitOfWork(self._sessions, current_tenant()) as uow:
            session = uow.session
            row = await _locked(session, request_id)
            reason = _checked(row, decision, expected_version, reason, correction)
            ended = await link_ended(session, row)
            if decision == "approved" and ended:
                raise Conflict(LINK_ENDED, reason="link_ended")
            if decision == "approved":
                await _principal_check(session, row, self._clock())
            dpo = await _dpo(session) if decision == "rejected" else None
            if decision == "rejected" and dpo is None:
                raise Conflict(NO_DPO, reason="dpo_contact_missing")
            now = self._clock()
            row.status = _status_after(row.kind, decision)
            row.decided_by, row.decision_reason = principal.user_id, reason
            if row.status in CLOSED:
                row.completed_at = now
            row.version += 1
            actor = f"staff:{principal.user_id}"
            session.add(_event(row.id, decision, actor))
            if row.kind == "access" and decision == "approved":
                await self._queue_export(uow, row, principal.user_id)
            if row.kind == "erasure" and decision == "approved":
                await erasure.start(uow, row, principal.user_id)  # the cascade runs on `erasure` (E02-S06)
            await session.flush()
            self._audit.write(
                session,
                AuditEntry(
                    DECIDED,
                    "rights_requests",
                    str(row.id),
                    patient_id=row.patient_id,
                    args={
                        "kind": row.kind,
                        "decision": decision,
                        "status": row.status,
                        "reason_given": reason is not None,
                        "corrected": correction is not None and decision == "approved",
                        "link_ended": ended,
                    },
                    ip=origin.ip,
                    user_agent=origin.user_agent,
                ),
            )
            if decision == "rejected" and ended:
                log.warning("rights_rejection_not_sent", reason="link_ended")
            elif decision == "rejected" and dpo is not None and reason is not None:
                await self._tell_rejection(uow, row, reason, dpo)
            log.info(DECIDED, kind=row.kind, decision=decision, status=row.status)
            return _view(row)

    async def _queue_export(self, uow: UnitOfWork, row: RightsRequest, staff_id: UUID) -> None:
        job = ExportJob(
            id=uuid7(),
            kind="rights_access",
            requested_by=staff_id,
            params_doc={"rights_request_id": str(row.id)},
            status="queued",
        )
        uow.session.add(job)
        await uow.session.flush()
        row.export_id = job.id
        uow.session.add(_event(row.id, "export_queued", "system"))
        uow.outbox.add(
            DomainEvent.of(
                RIGHTS_EXPORT_REQUESTED, row.id, {"rights_request_id": row.id, "export_job_id": job.id}
            )
        )

    async def _tell_rejection(
        self, uow: UnitOfWork, row: RightsRequest, reason: str, dpo: PrivacyContact
    ) -> None:
        """The reason and the grievance route to the holder (AC6), in the decision's transaction, so a
        decision rolled back sends nothing. A hospital with no approved `rights_update` template still
        decides: the skip is logged, and the request's history shows the decision."""
        if row.account_holder_id is None:
            log.warning("rights_rejection_not_sent", reason="no_account_holder")
            return
        values = {
            "reference": row.reference,
            "reason": reason,
            "dpo_name": dpo.name,
            "dpo_email": dpo.email,
            "board": BOARD,
        }
        try:
            async with uow.session.begin_nested():
                sent = await self._notifier.notify(
                    uow,
                    Notice(
                        purpose="rights_update",
                        account_holder_id=row.account_holder_id,
                        values=values,
                        patient_id=row.patient_id,
                        idempotency_key=f"rights_update:{row.id}:rejected",
                    ),
                )
        except TemplateRenderFailed:
            log.warning("rights_rejection_not_rendered")
            return
        log.info("rights_rejection_notice", outcome=sent.outcome, skip_reason=sent.skip_reason)


def _status_after(kind: str, decision: Decision) -> str:
    if decision == "rejected":
        return "rejected"
    if kind == "access":
        return "in_progress"  # until the export is delivered (P8-S05)
    if kind == "erasure":
        return "approved"  # the erasure cascade takes it from here (E02-S06)
    return "completed"


def _checked(
    row: RightsRequest,
    decision: Decision,
    expected_version: int,
    reason: str | None,
    correction: Correction | None,
) -> str | None:
    """The cleaned reason, or the refusal: run before the correction and again under the lock."""
    if row.version != expected_version:
        raise PreconditionFailed(CHANGED_MEANWHILE)
    if row.status in CLOSED or row.status == "approved" or row.decided_by is not None:
        raise Conflict(DECIDED_ALREADY, reason="already_decided")
    if row.status == "awaiting_verification":
        raise Conflict(NOT_VERIFIED, reason="not_verified")
    cleaned = " ".join((reason or "").split()) or None
    problems: list[FieldProblem] = []
    needs_reason = decision == "rejected" or row.kind == "correction"
    if needs_reason and cleaned is None:
        problems.append(FieldProblem("/reason", "required", "Give the reason for this decision."))
    if cleaned is not None and len(cleaned) > REASON_MAX:
        problems.append(
            FieldProblem("/reason", "too_long", f"Keep the reason within {REASON_MAX} characters.")
        )
    approving_correction = decision == "approved" and row.kind == "correction"
    if approving_correction and (
        correction is None or (correction.full_name is None and correction.date_of_birth is None)
    ):
        problems.append(
            FieldProblem("/correction", "required", "Give the corrected name or date of birth to approve.")
        )
    if correction is not None and not approving_correction:
        problems.append(
            FieldProblem("/correction", "not_allowed", "Only an approved correction carries values.")
        )
    if problems:
        raise ValidationProblem("Check the decision.", problems)
    if approving_correction and row.patient_id is None:
        raise Conflict(NO_PERSON, reason="no_person")
    no_subject = row.patient_id is None and row.account_holder_id is None
    if decision == "approved" and row.kind == "erasure" and no_subject:
        raise Conflict(NO_SUBJECT, reason="no_subject")
    return cleaned


async def _locked(session: AsyncSession, request_id: UUID) -> RightsRequest:
    row = await session.get(RightsRequest, request_id, with_for_update=True)
    if row is None:  # another tenant's id is hidden by row-level security
        raise NotFound()
    return row


async def _principal_check(session: AsyncSession, row: RightsRequest, now: datetime) -> None:
    """An erasure or access request about a named person is approved only for that person's own account or a
    child's guardian (D-99), checked again under the row's lock: a request logged before the rule, or a child
    who has turned 18 since, is refused here."""
    if row.kind in PRINCIPAL_KINDS and row.patient_id is not None and row.account_holder_id is not None:
        await require_principal(session, row.account_holder_id, row.patient_id, now)


async def link_ended(session: AsyncSession, row: RightsRequest) -> bool:
    """Whether the request's holder has lost the family link to the person it names (read under the row's
    lock): the holder may no longer act for them. A request about the holder's own data names no person."""
    if row.account_holder_id is None or row.patient_id is None:
        return False
    return not await linked(session, row.account_holder_id, row.patient_id)


async def _requester(session: AsyncSession, row: RightsRequest, named: UUID | None) -> UUID:
    """The one holder whose sign-in can prove the request: the request's own, else the person's only linked
    holder, else the linked holder the DPO named. Never "any linked holder", and never one linked after the
    request was logged (the row's database-stamped `created_at`)."""
    if row.account_holder_id is not None:
        if named is not None and named != row.account_holder_id:
            raise Conflict(OTHER_HOLDER, reason="other_holder")
        return row.account_holder_id
    if row.patient_id is None:
        raise Conflict(NOT_SIGNED_IN, reason="not_signed_in")
    holders = select(FamilyLink.account_holder_id).where(*linked_when_logged(row))
    if named is not None:
        if await session.scalar(holders.where(FamilyLink.account_holder_id == named).limit(1)) is None:
            problem = FieldProblem("/account_holder_id", "not_linked", NOT_LINKED)
            raise ValidationProblem("Check the requester.", [problem])
        return named
    found = (await session.scalars(holders.limit(2))).all()
    if not found:
        raise Conflict(NO_HOLDER, reason="no_linked_holder")
    if len(found) > 1:
        raise Conflict(HOLDER_NOT_NAMED, reason="holder_not_named")
    return found[0]


def linked_when_logged(row: RightsRequest) -> tuple[ColumnElement[bool], ...]:
    """Links to the request's person that existed when it was logged and are still active."""
    return (
        FamilyLink.patient_id == row.patient_id,
        FamilyLink.status == "active",
        FamilyLink.created_at <= row.created_at,
    )


async def _signed_in_since(session: AsyncSession, holder_id: UUID, logged_at: datetime) -> bool:
    """Whether the holder signed in with a code (P8-S03) after the request was logged. `logged_at` is the
    row's `created_at`, stamped by the database; `received_at` may be back-dated by the desk."""
    found = await session.scalar(
        select(PatientSession.id)
        .where(
            PatientSession.account_holder_id == holder_id,
            PatientSession.created_at >= logged_at,
            PatientSession.verified_by.like("otp_%"),
        )
        .limit(1)
    )
    return found is not None


async def _dpo(session: AsyncSession) -> PrivacyContact | None:
    return await session.scalar(select(PrivacyContact).where(PrivacyContact.role == "dpo").limit(1))
