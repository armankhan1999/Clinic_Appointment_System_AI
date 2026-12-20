"""E01-S01 holidays: a branch admin adds and sees their branch's holidays and the hospital's, never another
branch's; a holiday of every branch needs organisation.manage; one holiday per place and day."""

import uuid
from datetime import date, time

import pytest
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from clinic.compliance.infra.audit_log import SqlAuditWriter
from clinic.identity.app.access import Access, RoleGrant, StaffPrincipal
from clinic.identity.domain.permissions import Permission
from clinic.org.app.holidays import HolidayDraft, Holidays
from clinic.org.domain.errors import HolidayExistsError
from clinic.shared.errors import Forbidden, NotFound, ValidationProblem

from ..scheduling.chain import AUDIT_KEY, build_chain

Factory = async_sessionmaker[AsyncSession]
DIWALI = date(2031, 11, 14)
BRANCH = frozenset({Permission.ORGANISATION_READ.value, Permission.BRANCHES_MANAGE.value})
HOSPITAL = BRANCH | {Permission.ORGANISATION_MANAGE.value}


def person(permissions: frozenset[str], branch: uuid.UUID | None = None) -> StaffPrincipal:
    return StaffPrincipal(
        user_id=uuid.uuid7(),
        username="admin",
        display_name="Admin",
        role="admin",
        session_id=uuid.uuid7(),
        access=Access([RoleGrant("branch_admin", permissions, branch)]),
    )


async def test_holidays_follow_the_branch_scope(session_factory: Factory) -> None:
    chain = await build_chain(session_factory, patients=0)
    service = Holidays(session_factory, SqlAuditWriter(AUDIT_KEY))
    whitefield, koramangala, chain_admin = (
        person(BRANCH, chain.whitefield),
        person(BRANCH, chain.koramangala),
        person(HOSPITAL),
    )

    everywhere = await service.create(chain_admin, HolidayDraft(None, DIWALI, "Diwali", "closed"))
    short = await service.create(
        whitefield,
        HolidayDraft(chain.whitefield, date(2031, 11, 15), "Bhai Dooj", "reduced_hours", time(9), time(13)),
    )
    with pytest.raises(Forbidden):
        await service.create(whitefield, HolidayDraft(None, date(2031, 12, 25), "Christmas", "closed"))
    with pytest.raises(NotFound):
        await service.create(whitefield, HolidayDraft(chain.koramangala, DIWALI, "Diwali", "closed"))
    with pytest.raises(HolidayExistsError):
        await service.create(chain_admin, HolidayDraft(None, DIWALI, "Deepavali", "closed"))
    with pytest.raises(ValidationProblem):
        await service.create(whitefield, HolidayDraft(chain.whitefield, DIWALI, "Half day", "reduced_hours"))

    span = (date(2031, 11, 1), date(2031, 11, 30))
    assert [each.id for each in await service.list(whitefield, *span)] == [everywhere.id, short.id]
    assert [each.id for each in await service.list(koramangala, *span)] == [everywhere.id]
    with pytest.raises(NotFound):
        await service.delete(koramangala, short.id)
    with pytest.raises(Forbidden):
        await service.delete(whitefield, everywhere.id)
    await service.delete(whitefield, short.id)
    assert [each.id for each in await service.list(chain_admin, *span)] == [everywhere.id]
