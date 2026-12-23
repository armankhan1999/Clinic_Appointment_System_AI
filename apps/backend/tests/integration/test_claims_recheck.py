"""The daily re-check of published profiles (E09-S06-AC4): a profile whose text the list in force bans goes
back to unpublished, with the rule and list version audited; a clean one and a draft are left alone."""

from datetime import UTC, datetime

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from clinic.db.models import AuditLog, Doctor
from clinic.org.app.claims_recheck import recheck_published
from clinic.org.domain.banned_phrases import VERSION
from clinic.shared.db.unit_of_work import UnitOfWork
from clinic.shared.tenancy import current_tenant

from .factories import make_doctor

Factory = async_sessionmaker[AsyncSession]


async def test_a_published_profile_the_list_bans_is_taken_down_once(session_factory: Factory) -> None:
    async with session_factory() as session, session.begin():
        banned = await make_doctor(session, name="Dr. Rao")
        clean = await make_doctor(session, name="Dr. Iyer")
        draft = await make_doctor(session, name="Dr. Mehta")
        banned.bio, clean.bio, draft.bio = "The best cardiologist in town.", "Treats knees.", "Best doctor."
        banned.profile_status = clean.profile_status = "published"
        ids = banned.id, clean.id, draft.id

    for expected in (1, 0):  # the second run finds nothing left to take down
        async with UnitOfWork(session_factory, current_tenant()) as uow:
            assert await recheck_published(uow, datetime.now(UTC)) == expected

    async with session_factory() as session:
        statuses = dict((await session.execute(select(Doctor.id, Doctor.profile_status))).tuples().all())
        [entry] = (
            await session.scalars(select(AuditLog).where(AuditLog.action == "doctor.profile_published"))
        ).all()
    assert [statuses[i] for i in ids] == ["unpublished", "published", "draft"]
    assert entry.args_json == {
        "doctor_id": str(banned.id), "change": "unpublished_banned_claim", "status": "unpublished",
        "fields": ["bio"], "rules": ["superlative"], "list_version": VERSION,
    }  # fmt: skip
