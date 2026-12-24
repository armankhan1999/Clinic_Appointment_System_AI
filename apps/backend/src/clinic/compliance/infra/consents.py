"""The consent ledger as the `ConsentChecker` port (E02-S02; data LLD 3.15): published texts and
append-only consent rows, in the caller's transaction. The privacy build adds withdrawal and the ledger
screens on top of the same tables."""

import uuid
from typing import TypeIs, get_args
from uuid import UUID

from sqlalchemy import ColumnElement, select
from sqlalchemy.ext.asyncio import AsyncSession

from clinic.compliance.infra.models import ConsentRecord, NoticeVersion
from clinic.shared.ports import ConsentGiven, ConsentPurpose, ConsentState, Notice, NoticeKind


class SqlConsents:
    async def published_notice(self, session: AsyncSession, kind: NoticeKind, locale: str) -> Notice | None:
        row = await session.scalar(
            select(NoticeVersion).where(
                NoticeVersion.kind == kind,
                NoticeVersion.locale == locale,
                NoticeVersion.status == "published",
            )
        )
        if row is None:
            return None
        return Notice(row.id, kind, row.locale, row.version_no, row.body_text)

    async def published_by_id(self, session: AsyncSession, notice_version_id: UUID) -> Notice | None:
        row = await session.scalar(
            select(NoticeVersion).where(
                NoticeVersion.id == notice_version_id, NoticeVersion.status == "published"
            )
        )
        if row is None or not _is_kind(row.kind):
            return None
        return Notice(row.id, row.kind, row.locale, row.version_no, row.body_text)

    async def record(self, session: AsyncSession, consent: ConsentGiven) -> UUID:
        record_id = uuid.uuid7()
        session.add(
            ConsentRecord(
                id=record_id,
                patient_id=consent.patient_id,
                account_holder_id=consent.account_holder_id,
                purpose=consent.purpose,
                action="given",
                notice_version_id=consent.notice.notice_version_id,
                locale=consent.notice.locale,
                channel=consent.channel,
                actor_kind=consent.actor_kind,
                actor_id=consent.actor_id,
                on_behalf_of_minor=consent.on_behalf_of_minor,
                evidence_ref=consent.evidence_ref,
            )
        )
        await session.flush()
        return record_id

    async def has_consent(self, session: AsyncSession, patient_id: UUID, purpose: ConsentPurpose) -> bool:
        newest = await session.scalar(
            select(ConsentRecord.action)
            .where(ConsentRecord.patient_id == patient_id, ConsentRecord.purpose == purpose)
            .order_by(ConsentRecord.recorded_at.desc(), ConsentRecord.id.desc())
            .limit(1)
        )
        return newest == "given"

    async def consent_state(
        self, session: AsyncSession, patient_id: UUID, purpose: ConsentPurpose
    ) -> ConsentState | None:
        return await _newest(session, ConsentRecord.patient_id == patient_id, purpose)

    async def holder_consent_state(
        self, session: AsyncSession, account_holder_id: UUID, purpose: ConsentPurpose
    ) -> ConsentState | None:
        """Only the holder's own rows (no person on them): a family member's consent is that person's."""
        return await _newest(
            session,
            (ConsentRecord.account_holder_id == account_holder_id) & ConsentRecord.patient_id.is_(None),
            purpose,
        )


async def _newest(
    session: AsyncSession, subject: ColumnElement[bool], purpose: ConsentPurpose
) -> ConsentState | None:
    newest = await session.scalar(
        select(ConsentRecord.action)
        .where(subject, ConsentRecord.purpose == purpose)
        .order_by(ConsentRecord.recorded_at.desc(), ConsentRecord.id.desc())
        .limit(1)
    )
    if newest == "given":
        return "given"
    if newest == "withdrawn":
        return "withdrawn"
    return None


def _is_kind(value: str) -> TypeIs[NoticeKind]:
    return value in get_args(NoticeKind.__value__)
