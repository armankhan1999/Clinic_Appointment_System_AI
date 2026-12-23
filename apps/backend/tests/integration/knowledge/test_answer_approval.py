"""An answer is served, and changes, only after a second staff member approves it (E10-S12-AC4, AC5;
E10-S12-T03; revision 0038).

Runs the service against the test schema, so revision 0027's check (an approved answer is approved by
someone other than its author) and the one-approved-version index are exercised as production uses them.
"""

import uuid
from datetime import UTC, datetime, timedelta

import pytest
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from clinic.db.models import ClinicInfo, StaffUser
from clinic.identity.app.access import Access, RoleGrant, SessionFacts, StaffPrincipal
from clinic.identity.infra.staff_sessions import SqlStaffSessions
from clinic.knowledge.app.answers import AnswerApprovals
from clinic.knowledge.domain.errors import SegregationOfDuties
from clinic.platform.infra.models import TranslationString
from clinic.services.admin import AdminService
from clinic.services.clinic_settings import ClinicSettingsService
from clinic.services.faq import FaqEntry, FaqService
from clinic.services.staff_auth import StaffAuthService
from clinic.shared.db import tenant_session
from clinic.shared.errors import PreconditionFailed
from clinic.shared.origin import Origin
from clinic.shared.ports import AuditEntry
from clinic.shared.tenancy import current_tenant

ORIGIN = Origin(ip="203.0.113.7", user_agent="answer-approval-test")
OLD = "Parking is free for patients in the basement."
NEW = "Parking is free for patients for the first two hours, in the basement."


class KeptAudit:
    def __init__(self) -> None:
        self.entries: list[AuditEntry] = []

    def write(self, session: AsyncSession, entry: AuditEntry) -> None:
        self.entries.append(entry)


async def staff(sessions: async_sessionmaker[AsyncSession], name: str) -> StaffPrincipal:
    """A real staff user, as answers name their proposer and editor by key."""
    now, user = datetime.now(UTC), uuid.uuid7()
    async with tenant_session(sessions) as session:
        session.add(
            StaffUser(
                id=user,
                username=f"{name}-{user.hex[-8:]}",
                display_name=name,
                password_hash="x",
                role="admin",
            )
        )
    grant = RoleGrant("chain_admin", frozenset({"answers.manage"}), None)
    return StaffPrincipal(
        user, name, name.title(), "admin", uuid.uuid7(), current_tenant().tenant_id, Access([grant]),
        SessionFacts("passkey", now + timedelta(hours=8), mfa_at=now),
    )  # fmt: skip


async def an_answer(sessions: async_sessionmaker[AsyncSession]) -> ClinicInfo:
    async with tenant_session(sessions) as session:
        entry = ClinicInfo(topic="parking", aliases=["car park"], answer=OLD)
        session.add(entry)
        await session.flush()
        await session.refresh(entry)
        return entry


async def test_an_edit_is_used_only_after_someone_else_approves_it_and_the_old_text_is_kept(
    session_factory: async_sessionmaker[AsyncSession],
) -> None:
    audit = KeptAudit()
    answers = AnswerApprovals(session_factory, audit)
    author, approver = await staff(session_factory, "asha"), await staff(session_factory, "ravi")
    entry = await an_answer(session_factory)

    drafted = await answers.propose(author, entry.id, NEW, ORIGIN, entry.version)

    assert drafted.text == OLD  # patients still get the approved text
    assert drafted.draft is not None
    assert drafted.draft.by_you
    with pytest.raises(SegregationOfDuties):
        await answers.approve(author, entry.id, drafted.draft.id, ORIGIN, drafted.version)
    with pytest.raises(PreconditionFailed):
        await answers.approve(approver, entry.id, drafted.draft.id, ORIGIN, drafted.version + 1)

    approved = await answers.approve(approver, entry.id, drafted.draft.id, ORIGIN, drafted.version)

    assert (approved.text, approved.version, approved.draft) == (NEW, entry.version + 1, None)
    history = await answers.versions(approver, entry.id)
    assert [(v.status, v.text) for v in history] == [("approved", NEW), ("retired", OLD)]
    assert (history[0].created_by, history[0].approved_by) == (author.user_id, approver.user_id)
    assert [e.args["step"] for e in audit.entries] == ["draft", "approve"]
    assert {e.action for e in audit.entries} == {"settings.assistant.updated"}

    # A second edit retires the first approved version; both stay in the history.
    again = await answers.propose(approver, entry.id, OLD, ORIGIN, approved.version)
    assert again.draft is not None
    await answers.approve(author, entry.id, again.draft.id, ORIGIN, again.version)
    async with tenant_session(session_factory) as session:
        rows = (await session.scalars(select(TranslationString.status))).all()
    assert sorted(rows) == ["approved", "retired", "retired"]


async def test_an_faq_entry_saved_through_the_phase_1_path_is_served_only_after_someone_else_approves_it(
    session_factory: async_sessionmaker[AsyncSession],
) -> None:
    auth = StaffAuthService(session_factory, secret=bytes(32))
    staff_sessions = SqlStaffSessions(session_factory, "platform")  # a FAQ save ends no session
    admin = AdminService(session_factory, ClinicSettingsService(session_factory), auth, staff_sessions)
    answers, faq = AnswerApprovals(session_factory, KeptAudit()), FaqService(session_factory)
    asha, ravi = await staff(session_factory, "asha"), await staff(session_factory, "ravi")

    saved = await admin.save_faq(asha, None, {"topic": "parking", "aliases": ["car park"], "answer": OLD})

    assert saved.status == "pending"
    assert await faq.find("parking") is None
    with pytest.raises(SegregationOfDuties):
        await answers.approve_change(asha, saved.id, ORIGIN, saved.version)
    await answers.approve_change(ravi, saved.id, ORIGIN, saved.version)
    assert await faq.find("car park") == FaqEntry("parking", OLD)

    # Changing or deleting the approved entry through the same path waits too; patients keep the old answer.
    changed = await admin.save_faq(asha, saved.id, {"answer": NEW, "aliases": ["car park", "parking lot"]})
    await admin.delete_faq(asha, saved.id)
    assert changed.status == "approved"
    assert await faq.find("parking lot") is None
    assert await faq.find("parking") == FaqEntry("parking", OLD)
    [view] = await answers.list(ravi)
    assert view.draft is not None
    assert view.draft.text == NEW
    assert view.pending_change == {"delete": True}
    assert not view.proposed_by_you
