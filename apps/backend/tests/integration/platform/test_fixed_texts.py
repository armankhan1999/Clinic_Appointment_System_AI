"""Fixed texts reach patients only once a second person approves them (E10-S05-AC2, AC3; E10-S05-T02, T07;
CTL-49).

The hospital words its "assistant unavailable" text in English; the model's Hindi draft of it waits. A
patient writing in Hindi gets the hospital's English meanwhile, read from the messages actually sent, and
the Hindi only after someone approves it. The turn runner, the reply path and the database are real; the
model gateway, the AI gate and the translation model are test doubles.
"""

import uuid
from datetime import UTC, datetime, timedelta

import pytest
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from clinic.assistant.wiring import fixed_text_catalogue
from clinic.identity.app.access import Access, RoleGrant, SessionFacts, StaffPrincipal
from clinic.knowledge.domain.errors import SegregationOfDuties
from clinic.platform.app.texts import Catalogue, FixedTexts
from clinic.platform.infra.models import TranslationString
from clinic.shared.db.unit_of_work import UnitOfWork
from clinic.shared.errors import PreconditionFailed, ValidationProblem
from clinic.shared.origin import Origin
from clinic.shared.ports import AuditEntry
from clinic.shared.tenancy import current_tenant
from tests.unit.assistant.test_chat_graph import Gate, Script

from ..factories import make_clinic_settings
from ..test_assistant_turns import enable_assistant, handle, inbound, replies, runner
from ..test_consent_at_send import World, world
from ..test_inbox_isolation import conversation_at_main_branch

pytestmark = pytest.mark.usefixtures("clean_db")

ORIGIN = Origin(ip="203.0.113.9", user_agent="fixed-texts-test")
ENGLISH = "Our assistant is resting. Tap 'Talk to staff' and our front desk will reply within the hour."
HINDI = "हमारा सहायक अभी आराम कर रहा है। 'कर्मचारी से बात करें' पर टैप करें, फ्रंट डेस्क एक घंटे में जवाब देगा।"
HINDI_MESSAGE = "मुझे कल डॉक्टर को दिखाना है"
PERMISSIONS = frozenset({"tenant.texts.read", "tenant.texts.write", "tenant.texts.approve"})


class Translator:
    """Stands in for the translation_draft task; counts its calls."""

    def __init__(self) -> None:
        self.asked: list[tuple[str, str]] = []

    async def __call__(self, english: str, locale: str) -> str | None:
        self.asked.append((english, locale))
        return HINDI


def staff(name: str) -> StaffPrincipal:
    now = datetime.now(UTC)
    return StaffPrincipal(
        uuid.uuid7(), name, name.title(), "admin", uuid.uuid7(), current_tenant().tenant_id,
        Access([RoleGrant("chain_admin", PERMISSIONS, None)]),
        SessionFacts("passkey", now + timedelta(hours=8), mfa_at=now),
    )  # fmt: skip


@pytest.fixture
async def chat(session_factory: async_sessionmaker[AsyncSession]) -> tuple[World, uuid.UUID]:
    async with session_factory() as session, session.begin():
        await make_clinic_settings(session)
    w = await world(session_factory)
    return w, await conversation_at_main_branch(w)


async def enabled(_uow: UnitOfWork) -> tuple[str, ...]:
    return ("en", "hi")


async def test_a_hindi_patient_gets_the_hospitals_english_until_someone_approves_the_hindi(
    chat: tuple[World, uuid.UUID],
) -> None:
    w, conversation = chat
    await enable_assistant(w)
    translator = Translator()
    texts = FixedTexts(w.factory, _Audit(), _catalogue(), translator, enabled)
    asha, ravi = staff("asha"), staff("ravi")

    proposed = await texts.propose(asha, "menu", "en", ENGLISH, ORIGIN)
    draft = proposed.english.draft
    assert draft is not None
    with pytest.raises(SegregationOfDuties):
        await texts.approve(asha, draft.id, ORIGIN, draft.version)
    with pytest.raises(PreconditionFailed):
        await texts.approve(ravi, draft.id, ORIGIN, draft.version + 1)
    turns = runner(w, Script(), Gate("ai_off"))  # the gate's refusal sends the "menu" text
    await handle(w, turns, await inbound(w, conversation, HINDI_MESSAGE))  # nothing approved yet

    approved = await texts.approve(ravi, draft.id, ORIGIN, draft.version)
    assert approved.translations == {"hi": "drafted"}
    assert translator.asked == [(ENGLISH, "hi")]
    [view] = [v for v in await texts.list(ravi, "hi") if v.key == "menu"]
    assert view.stand_in
    assert view.translation is not None
    machine = view.translation.draft
    assert machine is not None
    assert (machine.status, machine.text) == ("machine_draft", HINDI)
    await handle(w, turns, await inbound(w, conversation, HINDI_MESSAGE))  # English stands in

    await texts.approve(ravi, machine.id, ORIGIN, machine.version)
    await handle(w, turns, await inbound(w, conversation, HINDI_MESSAGE))

    product_hindi = _catalogue().texts["hi"]["menu"]
    assert await replies(w, conversation) == [product_hindi, ENGLISH, HINDI]


async def test_a_new_english_text_retires_the_approved_hindi_and_keeps_its_placeholders(
    chat: tuple[World, uuid.UUID],
) -> None:
    w, _ = chat
    texts = FixedTexts(w.factory, _Audit(), _catalogue(), None, enabled)  # no model: no machine draft
    asha, ravi = staff("asha"), staff("ravi")

    with pytest.raises(ValidationProblem):
        await texts.propose(asha, "emergency", "en", "Please call the casualty desk now.", ORIGIN)
    for dropped in ("Call {number} or 108 now.", "Call {number}, 1080 or 112 now."):  # 112, then 108
        with pytest.raises(ValidationProblem) as refused:
            await texts.propose(asha, "emergency", "en", dropped, ORIGIN)
        assert refused.value.extensions["errors"][0]["code"] == "numbers"
    kept = await texts.propose(asha, "emergency", "hi", "अभी {number}, १०८ या ११२ पर कॉल करें।", ORIGIN)
    assert kept.translation is not None
    assert kept.translation.draft is not None
    hindi = (await texts.propose(asha, "handoff", "hi", "धन्यवाद, हम जल्द जवाब देंगे।", ORIGIN)).translation
    assert hindi is not None
    assert hindi.draft is not None
    await texts.approve(ravi, hindi.draft.id, ORIGIN, hindi.draft.version)
    english = (await texts.propose(ravi, "handoff", "en", "Thank you, we will reply soon.", ORIGIN)).english
    assert english.draft is not None
    approved = await texts.approve(asha, english.draft.id, ORIGIN, english.draft.version)

    assert approved.translations == {"hi": "unavailable"}
    async with UnitOfWork(w.factory, current_tenant()) as uow:
        rows = (
            await uow.session.execute(
                select(TranslationString.locale, TranslationString.status).where(
                    TranslationString.message_key == "handoff"
                )
            )
        ).all()
    assert sorted(rows) == [("en", "approved"), ("hi", "retired")]


class _Audit:
    def write(self, session: AsyncSession, entry: AuditEntry) -> None:
        return None


def _catalogue() -> Catalogue:
    return fixed_text_catalogue()


async def test_only_a_message_in_a_language_not_offered_gets_the_list_of_languages(
    chat: tuple[World, uuid.UUID],
) -> None:
    w, conversation = chat
    await enable_assistant(w)
    texts = FixedTexts(w.factory, _Audit(), _catalogue(), None, enabled)
    asha, ravi = staff("asha"), staff("ravi")
    # A hospital's own wording of the offer line is a text like any other: it never triggers the offer.
    worded = (await texts.propose(asha, "languages_offered", "en", "We speak: {languages}.", ORIGIN)).english
    assert worded.draft is not None
    await texts.approve(ravi, worded.draft.id, ORIGIN, worded.draft.version)
    turns = runner(w, Script(), Gate("ai_off"))

    await handle(w, turns, await inbound(w, conversation, "I need to see a doctor tomorrow"))
    await handle(w, turns, await inbound(w, conversation, "நாளை மருத்துவரை பார்க்க வேண்டும்"))

    menu = _catalogue().texts["en"]["menu"]
    assert await replies(w, conversation) == [menu, f"We speak: English, हिन्दी.\n\n{menu}"]


class _Recorded(_Audit):
    def __init__(self) -> None:
        self.steps: list[tuple[str, str]] = []

    def write(self, session: AsyncSession, entry: AuditEntry) -> None:
        self.steps.append((str(entry.args["step"]), str(entry.args["locale"])))


async def test_a_machine_draft_never_replaces_a_draft_a_person_wrote_while_it_ran(
    chat: tuple[World, uuid.UUID],
) -> None:
    w, _ = chat
    asha, ravi = staff("asha"), staff("ravi")
    audit = _Recorded()
    texts: FixedTexts

    async def slow_translator(english: str, locale: str) -> str | None:
        await texts.propose(asha, "handoff", locale, "धन्यवाद, कर्मचारी जल्द जवाब देंगे।", ORIGIN)
        return HINDI

    texts = FixedTexts(w.factory, audit, _catalogue(), Translator(), enabled)
    menu = (await texts.propose(asha, "menu", "en", ENGLISH, ORIGIN)).english.draft
    assert menu is not None
    assert (await texts.approve(ravi, menu.id, ORIGIN, menu.version)).translations == {"hi": "drafted"}
    assert ("machine_draft", "hi") in audit.steps  # the stored draft is audited

    texts = FixedTexts(w.factory, audit, _catalogue(), slow_translator, enabled)
    proposed = await texts.propose(ravi, "handoff", "en", "Thank you, we will reply soon.", ORIGIN)
    handoff = proposed.english.draft
    assert handoff is not None
    approved = await texts.approve(asha, handoff.id, ORIGIN, handoff.version)

    assert approved.translations == {"hi": "skipped"}
    async with UnitOfWork(w.factory, current_tenant()) as uow:
        rows = (
            await uow.session.execute(
                select(TranslationString.locale, TranslationString.status).where(
                    TranslationString.message_key == "handoff"
                )
            )
        ).all()
    assert sorted(rows) == [("en", "approved"), ("hi", "draft")]
