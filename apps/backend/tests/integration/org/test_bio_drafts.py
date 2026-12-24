"""Doctor bio drafts (E09-S05): the model reads only the profile's fields (AC1); an ungrounded draft is asked
for once more, then the admin writes the bio (AC2); a published bio is approved by a second person, keeps the
AI-assisted label on the directory and stores who approved it and when (AC3); a model failure leaves a
"Draft not available" answer (AC4). The model boundary is a stub: what it is sent and what it answers."""

import json
import uuid
from datetime import UTC, datetime, timedelta

import pytest
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from clinic.assistant.contracts import AiTask, AiTaskInput, AiTaskResult
from clinic.assistant.domain.errors import AiDisabled
from clinic.db.models import Doctor, StaffUser
from clinic.identity.app.access import Access, RoleGrant, SessionFacts, StaffPrincipal
from clinic.org.app.profiles import DoctorProfiles
from clinic.shared.errors import Conflict, ProviderUnavailable
from clinic.shared.origin import Origin
from clinic.shared.ports import AuditEntry
from clinic.shared.tenancy import current_tenant

from ..api_harness import add_staff
from ..scheduling.chain import NOW, build_chain

Factory = async_sessionmaker[AsyncSession]
pytestmark = pytest.mark.usefixtures("seeded_platform")
ORIGIN = Origin(ip="203.0.113.7", user_agent="bio-draft-test")
GOOD = json.dumps(
    {
        "en": "Dr. Kavya Rao is an Orthopaedics doctor. She speaks English and Kannada.",
        "hi": "डॉ. कव्या राव अस्थि रोग की डॉक्टर हैं। वे अंग्रेज़ी और कन्नड़ बोलती हैं।",
    },
    ensure_ascii=False,
)


class KeptAudit:
    def __init__(self) -> None:
        self.entries: list[AuditEntry] = []

    def write(self, session: AsyncSession, entry: AuditEntry) -> None:
        self.entries.append(entry)


class Model:
    """Answers in turn; records every input it was sent."""

    def __init__(self, *answers: AiTaskResult) -> None:
        self.answers = list(answers)
        self.sent: list[tuple[AiTask, AiTaskInput]] = []

    async def run(self, task: AiTask, inputs: AiTaskInput) -> AiTaskResult:
        self.sent.append((task, inputs))
        return self.answers.pop(0)


def principal(user: uuid.UUID, permissions: set[str]) -> StaffPrincipal:
    now = datetime.now(UTC)
    grant = RoleGrant("admin", frozenset(permissions), None)
    return StaffPrincipal(
        user, "qa", "QA", "admin", uuid.uuid7(), current_tenant().tenant_id, Access([grant]),
        SessionFacts("passkey", now + timedelta(hours=8), mfa_at=now),
    )  # fmt: skip


async def staff(session_factory: Factory, name: str) -> uuid.UUID:
    await add_staff(session_factory, name, "admin")
    async with session_factory() as session:
        found = await session.scalar(select(StaffUser.id).where(StaffUser.username == name))
    assert found is not None
    return found


async def test_a_grounded_draft_is_labelled_and_a_second_person_approves_the_bio(
    session_factory: Factory,
) -> None:
    chain = await build_chain(session_factory, patients=0)
    editor = principal(await staff(session_factory, "boss"), {"doctors.read", "doctors.manage"})
    approver = principal(await staff(session_factory, "second"), {"doctors.read", "profile.publish"})
    ungrounded = AiTaskResult("ungrounded", model="flash-lite")
    model = Model(ungrounded, AiTaskResult("ok", GOOD, model="flash-lite", prompt_version=None))
    audit = KeptAudit()
    profiles = DoctorProfiles(session_factory, audit, lambda: NOW, tasks=model)

    draft = await profiles.draft_bio(editor, chain.rao, ORIGIN)

    assert (draft.label, draft.en) == ("AI-generated draft", json.loads(GOOD)["en"])
    assert len(model.sent) == 2, "AC2: an ungrounded draft is asked for once more"
    task, sent = model.sent[0]
    assert (task.name, task.patient_text) == ("bio_draft", False)
    assert json.loads(sent.text) == {
        "name": "Dr. Kavya Rao", "specialty": "Orthopaedics", "department": "Orthopaedics",
        "languages": ["English", "Kannada"], "consultation": ["in person"],
    }, "AC1: the profile's fields and nothing else"  # fmt: skip
    assert [entry.action for entry in audit.entries] == ["doctor.bio_drafted"]

    view = await profiles.read(editor, chain.rao, ORIGIN)
    edited = await profiles.change(editor, chain.rao, view.version, {"bio": draft.en}, ORIGIN)
    assert (edited.bio_status, edited.bio_ai_assisted) == ("draft", True)
    published = await profiles.publish(approver, chain.rao, edited.version, ORIGIN)
    assert (published.status, published.bio_status, published.bio_ai_assisted) == (
        "published",
        "approved",
        True,
    )
    async with session_factory() as session:
        row = await session.get(Doctor, chain.rao)
    assert row is not None
    assert (row.bio_approved_by, row.bio_approved_at) == (approver.user_id, NOW), "AC3: who and when"


async def test_two_ungrounded_drafts_send_the_admin_to_write_it_and_failures_save_nothing(
    session_factory: Factory,
) -> None:
    chain = await build_chain(session_factory, patients=0)
    editor = principal(await staff(session_factory, "boss"), {"doctors.read", "doctors.manage"})
    ungrounded = AiTaskResult("ungrounded")

    async def attempt(*answers: AiTaskResult) -> Exception:
        profiles = DoctorProfiles(session_factory, KeptAudit(), lambda: NOW, tasks=Model(*answers))
        with pytest.raises((Conflict, ProviderUnavailable, AiDisabled)) as raised:
            await profiles.draft_bio(editor, chain.rao, ORIGIN)
        return raised.value

    twice = await attempt(ungrounded, ungrounded)
    timed_out = await attempt(AiTaskResult("model_unavailable"))
    switched_off = await attempt(AiTaskResult("ai_off"))
    not_json = await attempt(AiTaskResult("ok", "Dr. Kavya Rao is a doctor."))

    assert isinstance(twice, Conflict)
    assert twice.extensions == {"reason": "bio_draft_ungrounded"}
    assert isinstance(timed_out, ProviderUnavailable)
    assert str(timed_out.detail) == "Draft not available, try again."
    assert isinstance(switched_off, AiDisabled)
    assert isinstance(not_json, ProviderUnavailable)
    async with session_factory() as session:
        row = await session.get(Doctor, chain.rao)
    assert row is not None
    assert (row.bio, row.bio_ai_assisted) == (None, False), "no draft, no mark"


async def test_a_draft_marks_only_a_bio_saved_after_it_and_removing_the_mark_is_an_edit(
    session_factory: Factory,
) -> None:
    """Security review: a draft changes nothing patients see, not even on a live approved bio; the mark comes
    with a changed bio saved after it, survives clearing, and only an explicit, audited edit removes it."""
    chain = await build_chain(session_factory, patients=0)
    editor = principal(await staff(session_factory, "boss"), {"doctors.read", "doctors.manage"})
    approver = principal(await staff(session_factory, "second"), {"doctors.read", "profile.publish"})
    audit = KeptAudit()
    model = Model(*(AiTaskResult("ok", GOOD, model="flash-lite") for _ in range(2)))
    profiles = DoctorProfiles(session_factory, audit, lambda: NOW, tasks=model)
    written = "Dr. Kavya Rao treats bones and joints."

    view = await profiles.read(editor, chain.rao, ORIGIN)
    saved = await profiles.change(editor, chain.rao, view.version, {"bio": written}, ORIGIN)
    live = await profiles.publish(approver, chain.rao, saved.version, ORIGIN)
    assert (live.bio_status, live.bio_ai_assisted) == ("approved", False)

    await profiles.draft_bio(editor, chain.rao, ORIGIN)
    after_draft = await profiles.read(editor, chain.rao, ORIGIN)
    assert (after_draft.version, after_draft.bio_status, after_draft.bio_ai_assisted) == (
        live.version, "approved", False,
    ), "the live bio and its label are untouched by a draft"  # fmt: skip

    same = await profiles.change(editor, chain.rao, live.version, {"bio": f"  {written} "}, ORIGIN)
    assert (same.version, same.bio_status, same.status) == (live.version, "approved", "published"), (
        "the same text again is no edit"
    )
    changed = await profiles.change(editor, chain.rao, live.version, {"bio": json.loads(GOOD)["en"]}, ORIGIN)
    assert (changed.bio_status, changed.bio_ai_assisted) == ("draft", True)
    cleared = await profiles.change(editor, chain.rao, changed.version, {"bio": ""}, ORIGIN)
    assert (cleared.bio, cleared.bio_ai_assisted) == (None, True), "clearing keeps the mark"

    edits = len(audit.entries)
    removed = await profiles.change(editor, chain.rao, cleared.version, {"bio_ai_assisted": False}, ORIGIN)
    assert (removed.bio_ai_assisted, removed.version) == (False, cleared.version + 1)
    assert [entry.action for entry in audit.entries[edits:]] == ["doctor.profile_published"]
    rewritten = await profiles.change(editor, chain.rao, removed.version, {"bio": written}, ORIGIN)
    # Security review: a removal covers only the text current then; the draft stays recorded.
    assert rewritten.bio_ai_assisted is True, "a changed bio after a draft is marked again"


async def test_a_draft_pasted_with_the_label_removed_is_refused_and_a_removal_is_shown_to_the_publisher(
    session_factory: Factory,
) -> None:
    """Security review (AI disclosure): the bio is set before the label is removed, so an AI draft saved in
    the same edit that removes the label is 409 and nothing changes; a removal in its own edit is recorded
    and shown to the publisher until they publish."""
    chain = await build_chain(session_factory, patients=0)
    editor = principal(await staff(session_factory, "boss"), {"doctors.read", "doctors.manage"})
    approver = principal(await staff(session_factory, "second"), {"doctors.read", "profile.publish"})
    model = Model(AiTaskResult("ok", GOOD, model="flash-lite"))
    profiles = DoctorProfiles(session_factory, KeptAudit(), lambda: NOW, tasks=model)
    drafted = json.loads(GOOD)["en"]

    view = await profiles.read(editor, chain.rao, ORIGIN)
    await profiles.draft_bio(editor, chain.rao, ORIGIN)
    with pytest.raises(Conflict) as refused:
        await profiles.change(
            editor, chain.rao, view.version, {"bio": drafted, "bio_ai_assisted": False}, ORIGIN
        )
    assert refused.value.extensions["reason"] == "ai_label_with_new_bio"
    unchanged = await profiles.read(editor, chain.rao, ORIGIN)
    assert (unchanged.version, unchanged.bio, unchanged.bio_ai_unmarked_at) == (view.version, view.bio, None)

    saved = await profiles.change(editor, chain.rao, view.version, {"bio": drafted}, ORIGIN)
    assert (saved.bio_ai_assisted, saved.bio_ai_unmarked_at) == (True, None)
    removed = await profiles.change(editor, chain.rao, saved.version, {"bio_ai_assisted": False}, ORIGIN)
    assert (removed.bio_ai_assisted, removed.bio_ai_unmarked_at) == (False, NOW)
    seen = await profiles.read(approver, chain.rao, ORIGIN)
    assert seen.bio_ai_unmarked_at == NOW, "the publisher sees the removal before approving"
    published = await profiles.publish(approver, chain.rao, removed.version, ORIGIN)
    assert (published.status, published.bio_ai_assisted, published.bio_ai_unmarked_at) == (
        "published",
        False,
        None,
    )


async def test_a_draft_pasted_back_after_a_removal_and_a_publish_is_labelled_again(
    session_factory: Factory,
) -> None:
    """Security review (AI disclosure): draft, remove the label, publish, paste the old draft back: the label
    is back, because a removal covers only the text current then and the draft stays recorded."""
    chain = await build_chain(session_factory, patients=0)
    editor = principal(await staff(session_factory, "boss"), {"doctors.read", "doctors.manage"})
    approver = principal(await staff(session_factory, "second"), {"doctors.read", "profile.publish"})
    model = Model(AiTaskResult("ok", GOOD, model="flash-lite"))
    profiles = DoctorProfiles(session_factory, KeptAudit(), lambda: NOW, tasks=model)
    drafted = json.loads(GOOD)["en"]

    view = await profiles.read(editor, chain.rao, ORIGIN)
    await profiles.draft_bio(editor, chain.rao, ORIGIN)
    own = await profiles.change(
        editor, chain.rao, view.version, {"bio": "Dr. Kavya Rao treats bones."}, ORIGIN
    )
    removed = await profiles.change(editor, chain.rao, own.version, {"bio_ai_assisted": False}, ORIGIN)
    published = await profiles.publish(approver, chain.rao, removed.version, ORIGIN)
    assert (published.bio_ai_assisted, published.bio_ai_unmarked_at) == (False, None)

    pasted = await profiles.change(editor, chain.rao, published.version, {"bio": drafted}, ORIGIN)
    assert (pasted.bio, pasted.bio_status, pasted.bio_ai_assisted) == (drafted, "draft", True)
