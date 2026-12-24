"""`Outbound`: every patient-facing send (P4-S07-T01, T02, T04; E03-S04-T03; E03-S06-T04; backend LLD 6.9,
10.1 "Outbound path").

`notify` runs LLD 10.1's checks in order, inside the caller's unit of work, and records each attempt as a
`notifications` row with its `messages` row:

1. Tenant and channel: the channel switched on for the branch (E03-S10-AC1) and an active channel account.
2. Consent (P4-S07-AC2, E02-S02-AC2): a message about booking and reminders is refused once the person or the
   recipient holder withdrew that consent; a waitlist offer, survey, journey step or marketing message needs
   a consent given by either, and none withdrawn. Marketing never
   goes to anyone under 18, judged on the send's day (E03-S04-AC4). Skip reason `consent_withdrawn` or
   `minor_marketing`.
3. Opt-out (E03-S06-AC6): a channel the person opted out of is skipped, except for an urgent alert.
4. Quiet hours (P4-S07-AC3): a non-urgent message is held until the window ends in the branch's zone.
5. Template (E03-S04-AC2, AC3): WhatsApp and SMS notices use the channel account's template named after the
   purpose in the person's language (English when there is none); WhatsApp needs it `approved`, SMS needs a
   DLT-registered text (`sms_template_not_registered`, E03-S06-AC4). Otherwise the next channel.
6. Render (P4-S07-AC5): a missing variable raises TEMPLATE_RENDER_FAILED and nothing is written.
7. Queue: the rows and `message.queued` commit with the caller's change.

`reply` sends text inside a conversation (assistant and staff replies). On WhatsApp it needs the 24-hour
customer service window open, else OUTSIDE_SERVICE_WINDOW (E03-S04-AC2).

`fall_back` (P4-S07-T02, the single owner of the WhatsApp-to-SMS fallback) sends the same notice once on the
next channel of its chain after a permanent failure, linked to the first attempt.

Logs carry ids and codes only, never an address, a name or the text (CTL-37).
"""

import json
import uuid
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass, field
from datetime import datetime, timedelta
from typing import Final, Literal, Protocol

import structlog
from sqlalchemy import select, update
from sqlalchemy.dialects.postgresql import insert

from clinic.channels.app.conversations import BODY, open_conversation
from clinic.channels.domain.errors import OutsideServiceWindow
from clinic.channels.domain.outbound import (
    CONSENT_FOR,
    CONVERSATION_PURPOSES,
    FALLBACK_ORDER,
    NOTICE_KIND,
    SECURITY_PURPOSES,
    STORED_PURPOSE,
    Purpose,
    QuietHours,
    SendChannel,
    SkipReason,
    channel_order,
    marketing_refusal,
    render_template,
)
from clinic.channels.infra.models import ChannelAccount, ChannelOptOut, Conversation, Message, MessageTemplate
from clinic.db.models import Notification, Patient
from clinic.patients.contracts import linked
from clinic.patients.infra.models import AccountHolder
from clinic.services.availability import utc_now
from clinic.services.clinic_settings import ClinicSettingsView
from clinic.shared.crypto import Crypto, Field, TenantKeys
from clinic.shared.db.unit_of_work import UnitOfWork
from clinic.shared.events import MESSAGE_QUEUED
from clinic.shared.outbox import DomainEvent
from clinic.shared.ports import ConsentChecker, ConsentPurpose

log = structlog.get_logger(__name__)

# Notices about a person that only a holder still linked to them may get, checked again at send.
LINKED_PURPOSES: Final = frozenset({"family_update", "rights_update"})

VARIABLES: Final = Field("notifications", "variables_ct")
HOLDER_PHONE: Final = Field("account_holders", "phone_ct")
HOLDER_WA_ID: Final = Field("account_holders", "whatsapp_wa_id_ct")
HOLDER_EMAIL: Final = Field("account_holders", "email_ct")
BODY_DAYS: Final = 365
ENGLISH: Final = "en"
# Consents a person must have given; for booking and reminders only a withdrawal stops the message.
OPT_IN_PURPOSES: Final[frozenset[ConsentPurpose]] = frozenset(
    {"waitlist_offers", "survey", "journey", "marketing"}
)
CHANNEL_SETTING: Final[Mapping[SendChannel, str]] = {
    "whatsapp": "whatsapp",
    "telegram": "telegram",
    "sms": "sms",
    "email": "email",
}
# Templates must be approved by Meta before a WhatsApp send; an SMS text exists only once DLT-registered.
SENDABLE: Final[Mapping[SendChannel, frozenset[str]]] = {
    "whatsapp": frozenset({"approved"}),
    "sms": frozenset({"approved"}),
    "telegram": frozenset({"draft", "submitted", "approved"}),
    "email": frozenset({"draft", "submitted", "approved"}),
}
_MISSING_TEMPLATE: Final[Mapping[SendChannel, SkipReason]] = {
    "whatsapp": "template_not_approved",
    "sms": "sms_template_not_registered",
    "telegram": "template_not_approved",
    "email": "template_not_approved",
}

type Outcome = Literal["queued", "held", "skipped"]


class BranchSettings(Protocol):
    """The settings a branch works with (P2-S06): channel switches and time zone. ClinicSettingsService."""

    async def get(self, branch_id: uuid.UUID | None = None) -> ClinicSettingsView: ...


@dataclass(frozen=True, slots=True)
class Notice:
    """A notice for one account holder. `values` fills the template's named variables; `patient_id` is the
    person the notice is about, whose consent is checked."""

    purpose: Purpose
    account_holder_id: uuid.UUID
    values: Mapping[str, str] = field(default_factory=dict, repr=False)
    patient_id: uuid.UUID | None = None
    branch_id: uuid.UUID | None = None
    appointment_id: uuid.UUID | None = None
    urgent: bool = False
    idempotency_key: str | None = None


@dataclass(frozen=True, slots=True)
class Sent:
    outcome: Outcome
    notification_id: uuid.UUID | None
    message_id: uuid.UUID | None = None
    channel: str | None = None
    skip_reason: SkipReason | None = None


@dataclass(frozen=True, slots=True)
class _Route:
    channel: SendChannel
    account: ChannelAccount
    contact: str = field(repr=False)


@dataclass(frozen=True, slots=True)
class _Rendered:
    template: MessageTemplate
    text: str = field(repr=False)
    params: tuple[str, ...] = field(repr=False)


class Outbound:
    def __init__(
        self,
        crypto: Crypto,
        consents: ConsentChecker,
        settings: BranchSettings,
        *,
        quiet_hours: QuietHours | None = None,
        clock: Callable[[], datetime] = utc_now,
    ) -> None:
        self._crypto = crypto
        self._consents = consents
        self._settings = settings
        self._quiet = quiet_hours or QuietHours()
        self._clock = clock

    # --- notices ---

    async def notify(self, uow: UnitOfWork, notice: Notice) -> Sent:
        if notice.purpose in CONVERSATION_PURPOSES:
            raise ValueError("conversation replies go through reply()")
        session = uow.session
        if notice.idempotency_key is not None:
            earlier = await session.scalar(
                select(Notification).where(Notification.idempotency_key == notice.idempotency_key)
            )
            if earlier is not None:
                return Sent(_outcome_of(earlier), earlier.id, earlier.message_id, earlier.channel)
        now = self._clock()
        holder = await session.get(AccountHolder, notice.account_holder_id)
        keys = await self._crypto.keys(uow.context)
        refusal = await self._consent_refusal(uow, notice, now)
        if refusal is not None:
            return self._skip(uow, notice, refusal, keys, chain=())
        view = await self._settings.get(notice.branch_id)
        routes, blocked = await self._routes(uow, keys, holder, notice, view.channels)
        if not routes:
            return self._skip(uow, notice, blocked or "no_channel", keys, chain=())
        chain = tuple(route.channel for route in routes)
        held_until = None if notice.urgent else self._quiet.release_at(now, view.tz)
        skipped: SkipReason | None = None
        for route in routes:
            rendered = await self._render(uow, route, notice.purpose, holder, notice.values)
            if rendered is None:
                skipped = skipped or _MISSING_TEMPLATE[route.channel]
                continue
            return await self._queue(uow, keys, notice, holder, route, rendered, chain, held_until, now)
        log.warning("notice_without_template", purpose=notice.purpose, channels=list(chain))
        return self._skip(uow, notice, skipped or "template_not_approved", keys, chain=chain)

    async def fall_back(self, uow: UnitOfWork, failed_message_id: uuid.UUID) -> Sent | None:
        """After a permanent failure of a notice's attempt: the same notice once on the next channel of its
        chain (P4-S07-AC1, E03-S06-AC1). None when the message was not a notice or no channel is left."""
        session = uow.session
        first = await session.scalar(
            select(Notification).where(Notification.message_id == failed_message_id).with_for_update()
        )
        if first is None or first.status == "skipped":
            return None
        already = await session.scalar(
            select(Message.id).where(Message.fallback_of_message_id == failed_message_id).limit(1)
        )
        if already is not None:
            return None
        chain = list(first.fallback_chain)
        position = chain.index(first.channel) if first.channel in chain else len(chain)
        later = chain[position + 1 :]
        if not later or first.account_holder_id is None:
            return None
        branch_id = await session.scalar(
            select(Conversation.branch_id)
            .join(Message, Message.conversation_id == Conversation.id)
            .where(Message.id == failed_message_id)
        )
        keys = await self._crypto.keys(uow.context)
        values: dict[str, str] = {}
        if first.variables_ct is not None:
            values = json.loads(keys.open_text(VARIABLES, first.id, first.variables_ct))
        purpose = _purpose_of(first)
        holder = await session.get(AccountHolder, first.account_holder_id)
        # The first attempt's urgency, so only a genuinely urgent alert passes an opt-out or quiet hours.
        notice = Notice(
            purpose=purpose,
            account_holder_id=first.account_holder_id,
            values=values,
            patient_id=first.patient_id,
            branch_id=branch_id,
            appointment_id=first.appointment_id,
            urgent=first.urgency == "urgent",
        )
        now = self._clock()
        # Consent may have been withdrawn since the first attempt was queued (DPDP s.6(4)).
        refusal = await self._consent_refusal(uow, notice, now)
        if refusal is not None:
            log.info("fallback_refused", message_id=str(failed_message_id), reason=refusal)
            return self._skip(uow, notice, refusal, keys, chain=tuple(first.fallback_chain))
        view = await self._settings.get(branch_id)
        routes, _ = await self._routes(uow, keys, holder, notice, view.channels)
        held_until = None if notice.urgent else self._quiet.release_at(now, view.tz)
        for route in routes:
            if route.channel not in later:
                continue
            rendered = await self._render(uow, route, purpose, holder, values)
            if rendered is None:
                log.warning("fallback_without_template", channel=route.channel, purpose=purpose)
                continue
            sent = await self._queue(
                uow,
                keys,
                notice,
                holder,
                route,
                rendered,
                tuple(first.fallback_chain),
                held_until,
                now,
                fallback_of=failed_message_id,
            )
            log.info("notice_fallback", message_id=str(sent.message_id), channel=route.channel)
            return sent
        return None

    async def send_refusal(self, uow: UnitOfWork, row: Notification, channel: str) -> SkipReason | None:
        """Why a queued notice may no longer go out on `channel`, checked just before sending: consent can be
        withdrawn, or the channel opted out of, while the notice waits for quiet hours, a breaker or a retry
        (DPDP s.6(4); E03-S06-AC6). A genuinely urgent alert still passes an opt-out."""
        if row.account_holder_id is None:
            return "no_channel"
        if (
            _purpose_of(row) in LINKED_PURPOSES
            and row.patient_id is not None
            and not await linked(uow.session, row.account_holder_id, row.patient_id)
        ):
            return "link_ended"
        notice = Notice(
            purpose=_purpose_of(row),
            account_holder_id=row.account_holder_id,
            patient_id=row.patient_id,
            urgent=row.urgency == "urgent",
        )
        refusal = await self._consent_refusal(uow, notice, self._clock())
        if refusal is not None or _passes_opt_outs(notice):
            return refusal
        opted_out = await uow.session.scalar(
            select(ChannelOptOut.id).where(
                ChannelOptOut.account_holder_id == row.account_holder_id,
                ChannelOptOut.channel == channel,
                ChannelOptOut.opted_in_at.is_(None),
            )
        )
        return "opted_out" if opted_out is not None else None

    # --- conversation replies ---

    async def reply(
        self,
        uow: UnitOfWork,
        conversation_id: uuid.UUID,
        text: str,
        *,
        sender_kind: Literal["agent", "staff", "system"],
        staff_user_id: uuid.UUID | None = None,
        actions: Sequence[Sequence[Mapping[str, str]]] = (),
    ) -> uuid.UUID:
        """Queue `text` to the conversation's contact on its own channel. WhatsApp free text needs the window
        open (E03-S04-AC2): OUTSIDE_SERVICE_WINDOW otherwise, and nothing is written."""
        session = uow.session
        conversation = await session.get(Conversation, conversation_id)
        if conversation is None:
            raise LookupError("no such conversation")
        now = self._clock()
        if conversation.channel == "whatsapp" and (
            conversation.service_window_ends_at is None or conversation.service_window_ends_at <= now
        ):
            raise OutsideServiceWindow(
                "The patient last wrote more than 24 hours ago. Send an approved template instead."
            )
        keys = await self._crypto.keys(uow.context)
        message_id = uuid.uuid7()
        content: dict[str, object] = {"text": text}
        if actions:
            # Buttons as delivery reads them: rows of {label, payload}, payloads ids only (backend LLD 10.1).
            content["actions"] = [
                [{"label": a["label"], "payload": a["payload"]} for a in row] for row in actions
            ]
        sealed = keys.seal(BODY, message_id, json.dumps(content, ensure_ascii=False))
        await session.execute(
            insert(Message).values(
                id=message_id,
                conversation_id=conversation_id,
                direction="outbound",
                sender_kind=sender_kind,
                sender_staff_user_id=staff_user_id,
                kind="text",
                purpose="conversation",
                body_ct=sealed.ciphertext,
                enc_key_version=sealed.key_version,
                status="queued",
                body_purge_after=now + timedelta(days=BODY_DAYS),
            )
        )
        await session.execute(
            update(Conversation).where(Conversation.id == conversation_id).values(last_outbound_at=now)
        )
        uow.outbox.add(
            DomainEvent.of(
                MESSAGE_QUEUED, message_id, {"message_id": message_id, "channel": conversation.channel}
            )
        )
        log.info("reply_queued", message_id=str(message_id), channel=conversation.channel, sender=sender_kind)
        return message_id

    # --- steps ---

    async def _consent_refusal(self, uow: UnitOfWork, notice: Notice, now: datetime) -> SkipReason | None:
        purpose = CONSENT_FOR[notice.purpose]
        if purpose is None:
            return None
        # The person's own answer and the recipient holder's own (a WhatsApp 'I agree', D-93): a withdrawal of
        # either stops the message, and an opt-in purpose needs one of them given (E02-S02-AC2).
        states = [await self._consents.holder_consent_state(uow.session, notice.account_holder_id, purpose)]
        if notice.patient_id is not None:
            states.append(await self._consents.consent_state(uow.session, notice.patient_id, purpose))
        if "withdrawn" in states or (purpose in OPT_IN_PURPOSES and "given" not in states):
            return "consent_withdrawn"
        if notice.purpose == "marketing":
            born = None
            if notice.patient_id is not None:
                born = await uow.session.scalar(
                    select(Patient.date_of_birth).where(Patient.id == notice.patient_id)
                )
            return marketing_refusal("marketing", consented=True, born=born, today=now.date())
        return None

    async def _routes(
        self,
        uow: UnitOfWork,
        keys: TenantKeys,
        holder: AccountHolder | None,
        notice: Notice,
        switches: Mapping[str, bool],
    ) -> tuple[list[_Route], SkipReason | None]:
        if holder is None or holder.status != "active":
            return [], "no_channel"
        contacts = _contacts(keys, holder)
        opted_out = set(
            await uow.session.scalars(
                select(ChannelOptOut.channel).where(
                    ChannelOptOut.account_holder_id == holder.id, ChannelOptOut.opted_in_at.is_(None)
                )
            )
        )
        overrides = _passes_opt_outs(notice)
        reachable = [
            channel
            for channel in contacts
            if switches.get(CHANNEL_SETTING[channel], False) and (overrides or channel not in opted_out)
        ]
        accounts = await _active_accounts(uow, notice.branch_id)
        routes = [
            _Route(channel, accounts[channel], contacts[channel])
            for channel in channel_order(holder.preferred_channel, reachable)
            if channel in accounts
        ]
        blocked: SkipReason | None = "opted_out" if any(c in opted_out for c in contacts) else None
        return routes, blocked

    async def _render(
        self,
        uow: UnitOfWork,
        route: _Route,
        purpose: Purpose,
        holder: AccountHolder | None,
        values: Mapping[str, str],
    ) -> _Rendered | None:
        locale = holder.preferred_locale if holder is not None else ENGLISH
        rows = (
            await uow.session.scalars(
                select(MessageTemplate).where(
                    MessageTemplate.channel_account_id == route.account.id,
                    MessageTemplate.name == purpose,
                    MessageTemplate.locale.in_({locale, ENGLISH}),
                )
            )
        ).all()
        usable = [row for row in rows if row.approval_status in SENDABLE[route.channel]]
        usable.sort(key=lambda row: row.locale != locale)
        if not usable:
            return None
        template = usable[0]
        text, params = render_template(template.name, template.body_text, template.variables_doc, values)
        return _Rendered(template, text, tuple(params))

    async def _queue(
        self,
        uow: UnitOfWork,
        keys: TenantKeys,
        notice: Notice,
        holder: AccountHolder | None,
        route: _Route,
        rendered: _Rendered,
        chain: Sequence[str],
        held_until: datetime | None,
        now: datetime,
        *,
        fallback_of: uuid.UUID | None = None,
    ) -> Sent:
        session = uow.session
        conversation_id = await open_conversation(
            uow,
            keys,
            account_id=route.account.id,
            branch_id=notice.branch_id or route.account.branch_id,
            channel=route.channel,
            contact=route.contact,
            account_holder_id=holder.id if holder is not None else None,
        )
        message_id = uuid.uuid7()
        body = {
            "text": rendered.text,
            "template": rendered.template.name,
            "locale": rendered.template.locale,
            "params": list(rendered.params),
        }
        sealed = keys.seal(BODY, message_id, json.dumps(body, ensure_ascii=False))
        await session.execute(
            insert(Message).values(
                id=message_id,
                conversation_id=conversation_id,
                direction="outbound",
                sender_kind="system",
                kind="template" if route.channel in ("whatsapp", "sms") else "text",
                purpose=STORED_PURPOSE[notice.purpose],
                template_id=rendered.template.id,
                fallback_of_message_id=fallback_of,
                body_ct=sealed.ciphertext,
                enc_key_version=sealed.key_version,
                status="queued",
                body_purge_after=now + timedelta(days=BODY_DAYS),
            )
        )
        notification_id = uuid.uuid7()
        variables = keys.seal(VARIABLES, notification_id, json.dumps(dict(notice.values), ensure_ascii=False))
        session.add(
            Notification(
                id=notification_id,
                appointment_id=notice.appointment_id,
                patient_id=notice.patient_id,
                account_holder_id=notice.account_holder_id,
                kind=NOTICE_KIND[notice.purpose],
                reason=notice.purpose,
                status="pending" if held_until is not None else "sending",
                next_attempt_at=held_until or now,
                channel=route.channel,
                fallback_chain=list(chain),
                template_id=rendered.template.id,
                variables_ct=variables.ciphertext,
                enc_key_version=variables.key_version,
                message_id=message_id,
                idempotency_key=notice.idempotency_key if fallback_of is None else None,
                urgency="urgent" if notice.urgent else "normal",
                not_before=held_until,
            )
        )
        if held_until is None:
            uow.outbox.add(
                DomainEvent.of(
                    MESSAGE_QUEUED, message_id, {"message_id": message_id, "channel": route.channel}
                )
            )
        outcome: Outcome = "held" if held_until is not None else "queued"
        log.info(
            "notice_queued",
            notification_id=str(notification_id),
            message_id=str(message_id),
            channel=route.channel,
            purpose=notice.purpose,
            outcome=outcome,
        )
        return Sent(outcome, notification_id, message_id, route.channel)

    def _skip(
        self, uow: UnitOfWork, notice: Notice, reason: SkipReason, keys: TenantKeys, *, chain: Sequence[str]
    ) -> Sent:
        notification_id = uuid.uuid7()
        uow.session.add(
            Notification(
                id=notification_id,
                appointment_id=notice.appointment_id,
                patient_id=notice.patient_id,
                account_holder_id=notice.account_holder_id,
                kind=NOTICE_KIND[notice.purpose],
                reason=reason,
                status="skipped",
                last_error=reason,
                fallback_chain=list(chain),
                idempotency_key=notice.idempotency_key,
                urgency="urgent" if notice.urgent else "normal",
            )
        )
        log.info(
            "notice_skipped", notification_id=str(notification_id), purpose=notice.purpose, reason=reason
        )
        return Sent("skipped", notification_id, skip_reason=reason)


def _contacts(keys: TenantKeys, holder: AccountHolder) -> dict[SendChannel, str]:
    found: dict[SendChannel, str] = {}
    phone = keys.open_text(HOLDER_PHONE, holder.id, holder.phone_ct) if holder.phone_ct else None
    if holder.whatsapp_wa_id_ct is not None:
        found["whatsapp"] = keys.open_text(HOLDER_WA_ID, holder.id, holder.whatsapp_wa_id_ct)
    elif phone is not None:
        found["whatsapp"] = phone.lstrip("+")
    if holder.telegram_user_id is not None:
        found["telegram"] = str(holder.telegram_user_id)
    if phone is not None:
        found["sms"] = phone
    if holder.email_ct is not None and holder.email_verified_at is not None:
        found["email"] = keys.open_text(HOLDER_EMAIL, holder.id, holder.email_ct)
    return found


async def _active_accounts(uow: UnitOfWork, branch_id: uuid.UUID | None) -> dict[SendChannel, ChannelAccount]:
    """The active account per channel: the branch's own first, else the hospital-wide one."""
    rows = (
        await uow.session.scalars(
            select(ChannelAccount)
            .where(
                ChannelAccount.status == "active",
                ChannelAccount.channel.in_(("whatsapp", "telegram", "sms", "email")),
                (ChannelAccount.branch_id == branch_id) | ChannelAccount.branch_id.is_(None),
            )
            .order_by(ChannelAccount.branch_id.is_(None), ChannelAccount.created_at)
        )
    ).all()
    found: dict[SendChannel, ChannelAccount] = {}
    for row in rows:
        channel = _send_channel(row.channel)
        if channel is not None and channel not in found:
            found[channel] = row
    return found


def _send_channel(value: str) -> SendChannel | None:
    for channel in FALLBACK_ORDER:
        if value == channel:
            return channel
    return None


def _purpose_of(row: Notification) -> Purpose:
    for purpose, kind in NOTICE_KIND.items():
        if row.reason == purpose and kind == row.kind:
            return purpose
    raise LookupError("the notification names no purpose")


def _passes_opt_outs(notice: Notice) -> bool:
    """A genuinely urgent alert, or a security notice (SECURITY_PURPOSES), goes out on an opted-out
    channel."""
    return (notice.urgent and notice.purpose == "alert") or notice.purpose in SECURITY_PURPOSES


def _outcome_of(row: Notification) -> Outcome:
    if row.status == "skipped":
        return "skipped"
    if row.status == "pending" and row.not_before is not None:
        return "held"
    return "queued"
