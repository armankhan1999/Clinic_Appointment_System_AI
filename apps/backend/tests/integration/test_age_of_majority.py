"""The daily job `consent.age_of_majority` (E06-S07-AC3): a person consented for as a child who has turned 18
is flagged once; a child, a person never consented for as a child, and a new adult who has consented for
themselves since are not."""

import hashlib
import uuid
from datetime import UTC, date, datetime

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from clinic.compliance.infra.models import ConsentRecord, NoticeVersion
from clinic.db.models import Patient
from clinic.patients.app.majority import flag_new_adults
from clinic.shared.db.unit_of_work import UnitOfWork
from clinic.shared.tenancy import current_tenant

from .factories import make_clinic_settings, make_patient

Factory = async_sessionmaker[AsyncSession]
# 01:30 in Kolkata on 10 Jan 2031.
NOW = datetime(2031, 1, 9, 20, 0, tzinfo=UTC)


async def test_a_person_consented_for_as_a_child_is_flagged_once_on_turning_18(
    session_factory: Factory,
) -> None:
    notice = uuid.uuid7()
    async with session_factory() as session, session.begin():
        await make_clinic_settings(session)
        session.add(
            NoticeVersion(
                id=notice, kind="privacy_notice", locale="en", version_no=77, body_text="Notice",
                body_sha256=hashlib.sha256(b"Notice").digest(),
            )
        )  # fmt: skip
        people = {}
        for key, born in (
            ("today", date(2013, 1, 10)),  # 18 today in Kolkata (still 9 Jan in UTC)
            ("child", date(2013, 1, 11)),
            ("never_a_child", date(2013, 1, 1)),
            ("consented_since", date(2012, 6, 1)),
        ):
            people[key] = await make_patient(session, name=key)
            people[key].date_of_birth = born
        await session.flush()
        for key, actor, minor, at in (
            ("today", "guardian", True, datetime(2020, 1, 1, tzinfo=UTC)),
            ("child", "guardian", True, datetime(2020, 1, 1, tzinfo=UTC)),
            ("consented_since", "guardian", True, datetime(2020, 1, 1, tzinfo=UTC)),
            ("consented_since", "account_holder", False, datetime(2030, 7, 1, tzinfo=UTC)),
        ):
            session.add(
                ConsentRecord(
                    id=uuid.uuid7(), patient_id=people[key].id, purpose="booking_and_reminders",
                    action="given", notice_version_id=notice, locale="en", channel="web", actor_kind=actor,
                    on_behalf_of_minor=minor, recorded_at=at,
                )
            )  # fmt: skip
            await session.flush()
        ids = {key: person.id for key, person in people.items()}

    async with UnitOfWork(session_factory, current_tenant()) as uow:
        assert await flag_new_adults(uow, NOW) == 1
    async with UnitOfWork(session_factory, current_tenant()) as uow:
        assert await flag_new_adults(uow, NOW) == 0

    async with session_factory() as session:
        rows = await session.execute(select(Patient.id, Patient.consent_review_due_at))
        flagged = {row.id for row in rows if row.consent_review_due_at is not None}
    assert flagged == {ids["today"]}
