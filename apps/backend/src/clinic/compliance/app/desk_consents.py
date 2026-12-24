"""Consent heard at the front desk, and a person's consent ledger (E02-S02-T04; E02-S02-AC5 to AC7; backend
LLD 7.3 compliance).

A front-desk executive or registrar (`consents.record`) records the consent a person gave at the counter or on
the phone. The ledger row has actor `staff_verbal`, the staff member and the notice version they read out,
which must be the version published now, of the kind the purpose and the person's age need. The person is
then sent the notice by message (purpose `privacy_notice`) in the same transaction, so the row, its audit and
the message commit together; a hospital without the message template still gets the row, and the skip is
logged.

For a person under 18 the consent is the guardian's (actor `guardian`, revision 0012's rule) and needs the
guardian consent text. Marketing and surveys are refused for them: the desk cannot verify a parent's
consent, which the DPDP Rules need for those (CTL-44), while health-service purposes are recorded as usual.
Without a date of birth the person counts as an adult, except for those two purposes, which need one.

A person outside the staff member's reach (another legal entity's record, or another tenant's) is 404.
"""

from collections.abc import Mapping
from dataclasses import dataclass
from datetime import date, datetime
from typing import Final, Literal, Protocol
from uuid import UUID

import structlog
from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from clinic.channels.app.outbound import Notice as Message
from clinic.channels.app.outbound import Sent
from clinic.channels.domain.errors import TemplateRenderFailed
from clinic.compliance.infra.models import ConsentRecord
from clinic.db.models import Patient
from clinic.identity.app.access import Reach, StaffPrincipal
from clinic.identity.domain.permissions import Permission
from clinic.patients.app.chain_record import reaches_group
from clinic.patients.app.family import hospital_today
from clinic.patients.contracts import reminder_recipients
from clinic.patients.domain.family import AGE_OF_MAJORITY, age_on
from clinic.shared.db.unit_of_work import SessionSource, UnitOfWork
from clinic.shared.errors import FieldProblem, NotFound, ProblemError, ValidationProblem
from clinic.shared.origin import Origin
from clinic.shared.ports import (
    AuditEntry,
    AuditWriter,
    ConsentChecker,
    ConsentGiven,
    ConsentPurpose,
    NoticeKind,
)
from clinic.shared.tenancy import current_tenant

log = structlog.get_logger(__name__)

type DeskChannel = Literal["desk", "voice"]

RECORDED: Final = "consent.recorded"
# Marketing and "surveys and health tips" (E02-S02-AC2): optional, and for a child they need a parent's
# verifiable consent (DPDP Rules, Rule 10), which a desk cannot record.
CHILD_RESTRICTED: Final[frozenset[ConsentPurpose]] = frozenset({"marketing", "survey"})
NOTICE_FOR: Final[Mapping[ConsentPurpose, NoticeKind]] = {
    "call_recording": "recording_notice",
    "video_recording": "recording_notice",
    "teleconsult": "teleconsult_consent",
}
ADULT_TEXT: Final[NoticeKind] = "consent_text"
GUARDIAN_TEXT: Final[NoticeKind] = "guardian_consent"
NOTICE_CHANGED: Final = "That notice is not the one published now for this purpose. Read out the current one."


class ChildConsentNotVerifiable(ProblemError):  # noqa: N818  # problem names end without Error
    """Marketing or survey consent for a person under 18, or of unknown age, at the desk (E02-S02-AC6)."""

    code = "CHILD_CONSENT_NOT_VERIFIABLE"
    status = 422
    title = "This consent needs a parent's verifiable consent"


class Notifier(Protocol):
    async def notify(self, uow: UnitOfWork, notice: Message) -> Sent: ...


@dataclass(frozen=True, slots=True)
class DeskConsent:
    purpose: ConsentPurpose
    notice_version_id: UUID
    channel: DeskChannel = "desk"


@dataclass(frozen=True, slots=True)
class ConsentView:
    id: UUID
    purpose: str
    action: str
    notice_version_id: UUID
    locale: str
    channel: str
    actor_kind: str
    actor_id: UUID | None
    on_behalf_of_minor: bool
    recorded_at: datetime


@dataclass(frozen=True, slots=True)
class ConsentPage:
    items: tuple[ConsentView, ...]
    page: int
    page_size: int
    total: int


def _view(row: ConsentRecord) -> ConsentView:
    return ConsentView(
        row.id,
        row.purpose,
        row.action,
        row.notice_version_id,
        row.locale,
        row.channel,
        row.actor_kind,
        row.actor_id,
        row.on_behalf_of_minor,
        row.recorded_at,
    )


class DeskConsents:
    def __init__(
        self,
        sessions: SessionSource,
        consents: ConsentChecker,
        audit: AuditWriter,
        notifier: Notifier,
    ) -> None:
        self._sessions = sessions
        self._consents = consents
        self._audit = audit
        self._notifier = notifier

    async def record(
        self, principal: StaffPrincipal, person_id: UUID, consent: DeskConsent, origin: Origin
    ) -> ConsentView:
        reach = principal.access.authorize(Permission.CONSENTS_RECORD)
        async with UnitOfWork(self._sessions, current_tenant()) as uow:
            session = uow.session
            person = await _person_in_reach(session, reach, person_id, Permission.CONSENTS_RECORD)
            minor = await self._is_minor(session, person, consent.purpose)
            notice = await self._consents.published_by_id(session, consent.notice_version_id)
            needed = GUARDIAN_TEXT if minor else NOTICE_FOR.get(consent.purpose, ADULT_TEXT)
            if notice is None or notice.kind != needed:
                raise ValidationProblem(
                    NOTICE_CHANGED, [FieldProblem("/notice_version_id", "consent_changed", NOTICE_CHANGED)]
                )
            record_id = await self._consents.record(
                session,
                ConsentGiven(
                    purpose=consent.purpose,
                    notice=notice,
                    channel=consent.channel,
                    actor_kind="guardian" if minor else "staff_verbal",
                    patient_id=person.id,
                    actor_id=principal.user_id,
                    on_behalf_of_minor=minor,
                    evidence_ref="desk:guardian_verbal" if minor else "desk:verbal",
                ),
            )
            self._audit.write(
                session,
                AuditEntry(
                    RECORDED,
                    "consent_records",
                    str(record_id),
                    patient_id=person.id,
                    args={
                        "purpose": consent.purpose,
                        "channel": consent.channel,
                        "notice_version_id": str(notice.notice_version_id),
                        "on_behalf_of_minor": minor,
                    },
                    ip=origin.ip,
                    user_agent=origin.user_agent,
                ),
            )
            await self._send_notice(uow, person.id, record_id, notice.version_no)
            row = await session.get(ConsentRecord, record_id)
            if row is None:  # written above in this transaction
                raise RuntimeError("the consent row was not written")
            log.info(RECORDED, purpose=consent.purpose, channel=consent.channel, minor=minor)
            return _view(row)

    async def ledger(
        self, principal: StaffPrincipal, person_id: UUID, *, page: int, page_size: int
    ) -> ConsentPage:
        reach = principal.access.authorize(Permission.CONSENTS_READ)
        async with UnitOfWork(self._sessions, current_tenant()) as uow:
            session = uow.session
            await _person_in_reach(session, reach, person_id, Permission.CONSENTS_READ)
            mine = ConsentRecord.patient_id == person_id
            total = await session.scalar(select(func.count()).select_from(ConsentRecord).where(mine)) or 0
            rows = await session.scalars(
                select(ConsentRecord)
                .where(mine)
                .order_by(ConsentRecord.recorded_at.desc(), ConsentRecord.id.desc())
                .offset((page - 1) * page_size)
                .limit(page_size)
            )
            return ConsentPage(tuple(_view(row) for row in rows), page, page_size, total)

    async def _is_minor(self, session: AsyncSession, person: Patient, purpose: ConsentPurpose) -> bool:
        born: date | None = person.date_of_birth
        if born is None:
            if purpose in CHILD_RESTRICTED:
                raise ChildConsentNotVerifiable(
                    "Record the person's date of birth first: marketing and survey consent is only taken "
                    "from adults at the desk."
                )
            return False
        if age_on(born, await hospital_today(session)) >= AGE_OF_MAJORITY:
            return False
        if purpose in CHILD_RESTRICTED:
            raise ChildConsentNotVerifiable(
                "Marketing and survey consent for someone under 18 needs a parent's verifiable consent, "
                "which the desk cannot record. Health-service messages continue."
            )
        return True

    async def _send_notice(self, uow: UnitOfWork, person_id: UUID, record_id: UUID, version_no: int) -> None:
        recipients = (await reminder_recipients(uow.session, [person_id])).of(person_id)
        if not recipients:
            log.info("privacy_notice_not_sent", reason="no_contact")
            return
        try:
            async with uow.session.begin_nested():
                sent = await self._notifier.notify(
                    uow,
                    Message(
                        purpose="privacy_notice",
                        account_holder_id=recipients[0].account_holder_id,
                        values={"notice_version": str(version_no)},
                        patient_id=person_id,
                        idempotency_key=f"privacy_notice:{record_id}",
                    ),
                )
        except TemplateRenderFailed:
            log.warning("privacy_notice_not_rendered")
            return
        log.info("privacy_notice", outcome=sent.outcome, skip_reason=sent.skip_reason)


async def _person_in_reach(
    session: AsyncSession, reach: Reach, person_id: UUID, permission: Permission
) -> Patient:
    person = await session.scalar(
        select(Patient).where(Patient.id == person_id, Patient.deleted_at.is_(None))
    )
    if person is None or not await reaches_group(session, reach, person.record_group, permission):
        raise NotFound()
    return person
