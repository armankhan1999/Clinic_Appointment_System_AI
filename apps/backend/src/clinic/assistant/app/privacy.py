"""The privacy steps of a chat turn, before the assistant answers (E02-S02-T03, E02-S04-T02; backend LLD 9.1
routing rule 4; D-93).

The turn runner calls them right after the emergency filter, which comes first whatever the state of the chat
(E10-S02-AC1), so they sit there rather than in the inbox processor (inbound.py only stores the message).

1. A data request, typed ("send me my data") or tapped (`v1:rights:<kind>`), is logged with the compliance
   service in the turn's transaction, and the reference and due date go back at once (E02-S04-AC1). A chat
   proves no identity, so the request waits for the OTP check (AC2). It runs even when staff own the chat.
2. On WhatsApp the assistant may ask nothing personal until the contact agreed to the hospital's privacy
   notice for booking and reminders (E02-S02-AC1). Until then each message gets the published notice in the
   contact's language (English when there is none in it), in full the first time and then as a reminder, with
   'I agree' and 'Talk to staff'. 'I agree' names the notice version it was shown with: a version no longer
   published shows the current one instead. The tap finds or creates the account holder of the number through
   the patients registry (`register_verified_phone`: WhatsApp has proven the number) and records the consent
   on that holder, actor `patient`, channel `whatsapp`. Without a published notice the assistant stays silent
   and offers staff: it may not collect without one.
3. Surveys and health tips (E02-S02-AC2) are offered on their own after that, only to a contact who says they
   are 18 or older and whose own record, if any, is not a child's. No answer leaves them off: nothing is
   recorded until 'Yes'.

A Phase 1 patient whose consent was migrated (notice `phase1-v1`) counts as agreed through their own record.
Untrusted text never reaches the ledger: a button payload is only ever compared with what this module built.
"""

import json
import re
import unicodedata
import uuid
from collections.abc import Mapping, Sequence
from dataclasses import dataclass, field
from datetime import datetime, tzinfo
from typing import Final

import structlog
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from clinic.assistant.graph.nodes import HANDOFF, staff_button, text_for
from clinic.channels.app.conversations import BODY, CONTACT
from clinic.channels.infra.models import Conversation, Message
from clinic.compliance.app.rights import ChatChannel, RightsKind, RightsRequests
from clinic.db.models import Patient
from clinic.domain.slots import format_date_long
from clinic.identity.app.patient_ports import AccountHolders
from clinic.identity.domain.patient_otp import NotAMobileNumberError, mobile_number
from clinic.patients.app.family import hospital_today
from clinic.patients.domain.family import AGE_OF_MAJORITY, age_on
from clinic.patients.infra.models import AccountHolder, FamilyLink
from clinic.shared.crypto import Crypto, TenantKeys
from clinic.shared.db.unit_of_work import UnitOfWork
from clinic.shared.ports import AuditEntry, AuditWriter, ConsentChecker, ConsentGiven, ConsentPurpose, Notice

log = structlog.get_logger(__name__)

BOOKING: Final[ConsentPurpose] = "booking_and_reminders"
SURVEY: Final[ConsentPurpose] = "survey"
RECORDED: Final = "consent.recorded"  # the desk's audit action (desk_consents.py)
AGREE: Final = "v1:consent:agree:"  # + the notice version shown
SURVEY_YES: Final = "v1:consent:survey:"  # + the notice version shown
SURVEY_NO: Final = "v1:consent:survey_no"
RIGHTS: Final = "v1:rights:"  # + a rights kind
NOTICE_LOCALES: Final = ("en", "hi")  # the languages notices are published in (E02-S01)
MAX_PART: Final = 3_500  # one chat message of the notice; the assistant's reply bound (nodes.MAX_REPLY_CHARS)
_KIND_NAMES: Final[Mapping[str, RightsKind]] = {
    "access": "access",
    "correction": "correction",
    "erasure": "erasure",
    "grievance": "grievance",
    "nomination": "nomination",
    "withdrawal": "withdrawal",
}
_CHAT_CHANNELS: Final[Mapping[str, ChatChannel]] = {"whatsapp": "whatsapp", "telegram": "telegram"}

# Whole messages only, after case folding and with spaces and end punctuation tidied, so a sentence that
# merely mentions data ("don't share my data") goes to the assistant.
_REQUESTS: Final[Mapping[str, RightsKind]] = {
    "send me my data": "access",
    "send my data": "access",
    "my data": "access",
    "access my data": "access",
    "download my data": "access",
    "copy of my data": "access",
    "delete my data": "erasure",
    "erase my data": "erasure",
    "correct my data": "correction",
    "mera data": "access",
    "mera data bhejo": "access",
    "mera data bhejiye": "access",
    "mera data delete karo": "erasure",
    "मेरा डेटा": "access",
    "मेरा डेटा भेजो": "access",
    "मेरा डेटा भेजें": "access",
    "मेरा डेटा भेजिए": "access",
    "मेरा डेटा हटाओ": "erasure",
    "मेरा डेटा हटाएं": "erasure",
    "मेरा डेटा सुधारें": "correction",
}
_POLITE: Final = re.compile(r"^(please|pls|kripya|कृपया)\s+|\s+(please|pls|kripya|कृपया)$")
_TIDY: Final = re.compile(r"\s+")
_PUNCTUATION: Final = re.compile(r"[,.!?।]+")

TEXTS: Final[Mapping[str, Mapping[str, str]]] = {
    "en": {
        "agree": "I agree",
        "question": "To book appointments and send you reminders, we need your agreement to the privacy "
        "notice above. Tap 'I agree' to continue, or 'Talk to staff'.",
        "reminder": "Please read our privacy notice above and tap 'I agree' to continue, or 'Talk to staff'.",
        "given": "Thank you, your agreement is recorded.",
        "survey": "If you are 18 or older, would you also like surveys and health tips from us? This is "
        "optional, and you can change it any time.",
        "survey_yes": "Yes, I am 18+",
        "survey_no": "No, thanks",
        "survey_given": "Thank you. We will also send you surveys and health tips.",
        "survey_declined": "No problem. We will only send you messages about your bookings.",
        "ready": "How can we help you today?",
        "closed": "Your account with us is closed, so we cannot continue on this chat. Please contact the "
        "hospital directly.",
        "access": "a copy of your data",
        "correction": "a correction to your data",
        "erasure": "deletion of your data",
        "grievance": "your complaint",
        "nomination": "your nomination",
        "withdrawal": "withdrawing your consent",
        "rights_logged": "We have logged your request for {what}. Your reference is {reference}. We will "
        "answer by {due}. Before we share or change anything, we will confirm your mobile number with a "
        "one-time code.",
    },
    "hi": {
        "agree": "मैं सहमत हूँ",
        "question": "अपॉइंटमेंट बुक करने और आपको रिमाइंडर भेजने के लिए हमें ऊपर दी गई गोपनीयता सूचना पर आपकी "
        "सहमति चाहिए। आगे बढ़ने के लिए 'मैं सहमत हूँ' पर टैप करें, या 'कर्मचारी से बात करें'।",
        "reminder": "कृपया ऊपर दी गई गोपनीयता सूचना पढ़ें और आगे बढ़ने के लिए 'मैं सहमत हूँ' पर टैप करें, या 'कर्मचारी से "
        "बात करें'।",
        "given": "धन्यवाद, आपकी सहमति दर्ज हो गई है।",
        "survey": "अगर आपकी उम्र 18 साल या उससे ज़्यादा है, तो क्या आप हमसे सर्वे और स्वास्थ्य सुझाव भी पाना चाहेंगे? यह "
        "वैकल्पिक है, और आप इसे कभी भी बदल सकते हैं।",
        "survey_yes": "हाँ, मैं 18+ हूँ",
        "survey_no": "नहीं, धन्यवाद",
        "survey_given": "धन्यवाद। हम आपको सर्वे और स्वास्थ्य सुझाव भी भेजेंगे।",
        "survey_declined": "ठीक है। हम आपको केवल आपकी बुकिंग से जुड़े संदेश भेजेंगे।",
        "ready": "आज हम आपकी क्या मदद कर सकते हैं?",
        "closed": "हमारे यहाँ आपका खाता बंद है, इसलिए हम इस चैट पर आगे नहीं बढ़ सकते। कृपया सीधे अस्पताल से संपर्क करें।",
        "access": "आपके डेटा की कॉपी",
        "correction": "आपके डेटा में सुधार",
        "erasure": "आपका डेटा हटाने",
        "grievance": "आपकी शिकायत",
        "nomination": "आपके नामांकन",
        "withdrawal": "आपकी सहमति वापस लेने",
        "rights_logged": "{what} के लिए आपका अनुरोध दर्ज हो गया है। आपका संदर्भ नंबर {reference} है। हम {due} "
        "तक जवाब देंगे। कुछ भी साझा करने या बदलने से पहले हम एक बार के कोड से आपका मोबाइल नंबर पक्का करेंगे।",
    },
}

type Buttons = list[list[dict[str, str]]]


@dataclass(frozen=True, slots=True)
class Say:
    text: str = field(repr=False)
    buttons: Buttons = field(default_factory=list)


@dataclass(frozen=True, slots=True)
class Handled:
    """The turn's replies, in order, and its `agent_runs` outcome; the assistant does not run."""

    replies: tuple[Say, ...]
    outcome: str


def _text(key: str, language: str) -> str:
    return TEXTS.get(language, TEXTS["en"]).get(key) or TEXTS["en"][key]


def requested_kind(text: str, action: object) -> RightsKind | None:
    """The rights kind a message asks for, or None when it asks for none."""
    if isinstance(action, str) and action.startswith(RIGHTS):
        return _KIND_NAMES.get(action.removeprefix(RIGHTS))
    folded = _PUNCTUATION.sub(" ", unicodedata.normalize("NFC", text).casefold())
    folded = _POLITE.sub("", _TIDY.sub(" ", folded).strip())
    return _REQUESTS.get(folded)


def notice_parts(body: str) -> tuple[str, ...]:
    """The notice in chat-sized messages, cut at paragraph or line ends where it can be."""
    parts: list[str] = []
    rest = body.strip()
    while len(rest) > MAX_PART:
        cut = max(
            rest.rfind("\n\n", 0, MAX_PART), rest.rfind("\n", 0, MAX_PART), rest.rfind(" ", 0, MAX_PART)
        )
        cut = cut if cut > 0 else MAX_PART
        parts.append(rest[:cut].rstrip())
        rest = rest[cut:].lstrip()
    return (*parts, rest) if rest else tuple(parts)


class ChatPrivacy:
    def __init__(
        self,
        crypto: Crypto,
        consents: ConsentChecker,
        rights: RightsRequests,
        audit: AuditWriter,
        holders: AccountHolders,
    ) -> None:
        self._crypto = crypto
        self._consents = consents
        self._rights = rights
        self._audit = audit
        self._holders = holders

    async def data_request(
        self,
        uow: UnitOfWork,
        conversation: Conversation,
        text: str,
        action: object,
        language: str,
        zone: tzinfo,
    ) -> Handled | None:
        kind = requested_kind(text, action)
        channel = _CHAT_CHANNELS.get(conversation.channel)
        if kind is None or channel is None:
            return None
        holder_id = conversation.account_holder_id
        if holder_id is None and channel == "whatsapp":
            keys = await self._crypto.keys(uow.context)
            if (e164 := _number(keys, conversation)) is not None:
                found = await self._holders.find_by_phone(uow.session, keys, e164)
                holder_id = found.holder_id if found is not None else None
        view = await self._rights.log_in_chat(uow, kind, channel, holder_id, conversation.id)
        reply = (
            _text("rights_logged", language)
            .replace("{what}", _text(kind, language))
            .replace("{reference}", view.reference)
            .replace("{due}", _day(view.due_at, zone, language))
        )
        return Handled((Say(reply),), "privacy.rights_request")

    async def consent_gate(
        self,
        uow: UnitOfWork,
        conversation: Conversation,
        action: object,
        language: str,
        texts: Mapping[str, str],
    ) -> Handled | None:
        """None when the assistant may answer; otherwise what the contact is told instead. On every channel a
        blocked account (or one paused while an approved erasure runs) is told it is closed, so nothing new is
        kept about it; only WhatsApp asks for agreement to the privacy notice."""
        session = uow.session
        holder_id, status = await self._holder(uow, conversation)
        if status not in {None, "active"}:
            return Handled((Say(_text("closed", language)),), "privacy.account_closed")
        if conversation.channel != "whatsapp":
            return None
        keys = await self._crypto.keys(uow.context)
        e164 = _number(keys, conversation)
        tapped = action if isinstance(action, str) else ""
        agreed = holder_id is not None and await self._agreed(session, holder_id, conversation.patient_id)
        if agreed and holder_id is not None:
            if tapped.startswith(SURVEY_YES) or tapped == SURVEY_NO:
                return await self._survey(uow, holder_id, tapped, language)
            if tapped.startswith(AGREE):  # a second tap of an earlier notice
                return Handled((Say(_text("ready", language)),), "privacy.already_agreed")
            return None
        if tapped == HANDOFF:  # staff may still be asked for, before or without agreeing
            return None
        notice = await self._notice(session, language)
        if notice is None:
            log.warning("privacy_notice_missing", conversation_id=str(conversation.id))
            menu = Say(text_for("menu", language, texts), staff_button(language, texts))
            return Handled((menu,), "privacy.notice_missing")
        if tapped.startswith(AGREE) and tapped == AGREE + str(notice.notice_version_id):
            if e164 is None:  # not a mobile number: no holder can be made for it
                menu = Say(text_for("menu", language, texts), staff_button(language, texts))
                return Handled((menu,), "privacy.number_unusable")
            return await self._agree(uow, keys, conversation, e164, notice, language)
        return await self._show(session, keys, conversation, notice, language, texts)

    async def _holder(
        self, uow: UnitOfWork, conversation: Conversation
    ) -> tuple[uuid.UUID | None, str | None]:
        """The contact's account holder and its status: the one the conversation is linked to, else the one
        with the contact's WhatsApp number or Telegram user id. (None, None) for a contact with none."""
        session = uow.session
        holder_id = conversation.account_holder_id
        if holder_id is None and conversation.external_thread_key_ct is not None:
            keys = await self._crypto.keys(uow.context)
            if conversation.channel == "whatsapp" and (e164 := _number(keys, conversation)) is not None:
                found = await self._holders.find_by_phone(session, keys, e164)
                holder_id = found.holder_id if found is not None else None
            elif (
                conversation.channel == "telegram"
                and (user := _telegram_user(keys, conversation)) is not None
            ):
                # One holder per record group can carry the id; any of them closed closes the chat.
                holder_id = await session.scalar(
                    select(AccountHolder.id)
                    .where(AccountHolder.telegram_user_id == user)
                    .order_by(AccountHolder.status == "active", AccountHolder.id)
                    .limit(1)
                )
        if holder_id is None:
            return None, None
        return holder_id, await session.scalar(
            select(AccountHolder.status).where(AccountHolder.id == holder_id)
        )

    async def _agreed(
        self, session: AsyncSession, holder_id: uuid.UUID, patient_id: uuid.UUID | None
    ) -> bool:
        """The holder's own newest answer decides; without one, a consent on their own record (Phase 1's, or
        one given at the desk) counts."""
        state = await self._consents.holder_consent_state(session, holder_id, BOOKING)
        if state is not None:
            return state == "given"
        persons = {*(await _own_persons(session, holder_id)), *((patient_id,) if patient_id else ())}
        for person in persons:
            if await self._consents.consent_state(session, person, BOOKING) == "given":
                return True
        return False

    async def _notice(self, session: AsyncSession, language: str) -> Notice | None:
        locales = (language, "en") if language in NOTICE_LOCALES else ("en",)
        for locale in dict.fromkeys(locales):
            notice = await self._consents.published_notice(session, "privacy_notice", locale)
            if notice is not None:
                return notice
        return None

    async def _show(
        self,
        session: AsyncSession,
        keys: TenantKeys,
        conversation: Conversation,
        notice: Notice,
        language: str,
        texts: Mapping[str, str],
    ) -> Handled:
        agree = AGREE + str(notice.notice_version_id)
        buttons = [[{"label": _text("agree", language), "payload": agree}], *staff_button(language, texts)]
        if await _last_asked(session, keys, conversation.id, agree):
            return Handled((Say(_text("reminder", language), buttons),), "privacy.notice_reminded")
        parts = tuple(Say(part) for part in notice_parts(notice.body_text))
        return Handled((*parts, Say(_text("question", language), buttons)), "privacy.notice_shown")

    async def _agree(
        self,
        uow: UnitOfWork,
        keys: TenantKeys,
        conversation: Conversation,
        e164: str,
        notice: Notice,
        language: str,
    ) -> Handled:
        session = uow.session
        holder = await self._holders.register_verified_phone(session, keys, e164)
        if conversation.account_holder_id is None:
            conversation.account_holder_id = holder.holder_id
        await self._record(session, holder.holder_id, BOOKING, notice, "chat:i_agree")
        if await _is_child(session, holder.holder_id):
            return Handled(
                (Say(f"{_text('given', language)} {_text('ready', language)}"),), "privacy.consent_given"
            )
        survey = SURVEY_YES + str(notice.notice_version_id)
        buttons = [[{"label": _text("survey_yes", language), "payload": survey}]]
        buttons.append([{"label": _text("survey_no", language), "payload": SURVEY_NO}])
        reply = f"{_text('given', language)}\n\n{_text('survey', language)}"
        return Handled((Say(reply, buttons),), "privacy.consent_given")

    async def _survey(self, uow: UnitOfWork, holder_id: uuid.UUID, tapped: str, language: str) -> Handled:
        session = uow.session
        ready = _text("ready", language)
        if tapped == SURVEY_NO:
            return Handled((Say(f"{_text('survey_declined', language)} {ready}"),), "privacy.survey_declined")
        notice = await self._consents.published_by_id(session, _version_of(tapped.removeprefix(SURVEY_YES)))
        # Re-checked at the tap: the notice may have changed, or the holder's own record turned out a child's.
        if notice is None or notice.kind != "privacy_notice" or await _is_child(session, holder_id):
            return Handled((Say(ready),), "privacy.survey_refused")
        if await self._consents.holder_consent_state(session, holder_id, SURVEY) != "given":
            await self._record(session, holder_id, SURVEY, notice, "chat:adult_self_declared")
        return Handled((Say(f"{_text('survey_given', language)} {ready}"),), "privacy.survey_given")

    async def _record(
        self,
        session: AsyncSession,
        holder_id: uuid.UUID,
        purpose: ConsentPurpose,
        notice: Notice,
        evidence: str,
    ) -> None:
        record_id = await self._consents.record(
            session,
            ConsentGiven(
                purpose=purpose,
                notice=notice,
                channel="whatsapp",
                actor_kind="patient",
                account_holder_id=holder_id,
                evidence_ref=evidence,
            ),
        )
        self._audit.write(
            session,
            AuditEntry(
                RECORDED,
                "consent_records",
                str(record_id),
                args={"purpose": purpose, "channel": "whatsapp", "notice_version": notice.version_no},
            ),
        )
        log.info(RECORDED, purpose=purpose, channel="whatsapp", consent_record_id=str(record_id))


def _number(keys: TenantKeys, conversation: Conversation) -> str | None:
    """The contact's number in E.164: a WhatsApp id is the number without its '+'."""
    if conversation.external_thread_key_ct is None:
        return None
    wa_id = keys.open_text(CONTACT, conversation.id, conversation.external_thread_key_ct)
    try:
        return mobile_number("+" + wa_id.lstrip("+"))
    except NotAMobileNumberError:
        return None


def _telegram_user(keys: TenantKeys, conversation: Conversation) -> int | None:
    """A private chat's id is its user's id; a group's is negative and names no one."""
    if conversation.external_thread_key_ct is None:
        return None
    chat = keys.open_text(CONTACT, conversation.id, conversation.external_thread_key_ct)
    return int(chat) if chat.isdecimal() else None


def _version_of(value: str) -> uuid.UUID:
    try:
        return uuid.UUID(value)
    except ValueError:
        return uuid.UUID(int=0)  # no notice has it


def _day(at: datetime, zone: tzinfo, language: str) -> str:
    day = at.astimezone(zone).date()
    return format_date_long(day) if language == "en" else day.strftime("%d-%m-%Y")


async def _own_persons(session: AsyncSession, holder_id: uuid.UUID) -> Sequence[uuid.UUID]:
    rows = await session.scalars(
        select(FamilyLink.patient_id).where(
            FamilyLink.account_holder_id == holder_id,
            FamilyLink.relationship == "self",
            FamilyLink.status == "active",
        )
    )
    return rows.all()


async def _is_child(session: AsyncSession, holder_id: uuid.UUID) -> bool:
    """Whether the holder's own record says they are under 18 (no record: they declare their age on the
    button)."""
    persons = await _own_persons(session, holder_id)
    if not persons:
        return False
    births = await session.scalars(
        select(Patient.date_of_birth).where(Patient.id.in_(persons), Patient.date_of_birth.is_not(None))
    )
    today = await hospital_today(session)
    return any(age_on(born, today) < AGE_OF_MAJORITY for born in births if born is not None)


async def _last_asked(
    session: AsyncSession, keys: TenantKeys, conversation_id: uuid.UUID, payload: str
) -> bool:
    """Whether the conversation's newest outbound message is the question with this notice's 'I agree'."""
    last = (
        await session.execute(
            select(Message.id, Message.body_ct)
            .where(Message.conversation_id == conversation_id, Message.direction == "outbound")
            .order_by(Message.created_at.desc(), Message.id.desc())
            .limit(1)
        )
    ).first()
    if last is None or last.body_ct is None:
        return False
    body = json.loads(keys.open_text(BODY, last.id, last.body_ct))
    actions = body.get("actions") if isinstance(body, dict) else None
    return isinstance(actions, list) and any(
        isinstance(a, dict) and a.get("payload") == payload
        for row in actions
        if isinstance(row, list)
        for a in row
    )
