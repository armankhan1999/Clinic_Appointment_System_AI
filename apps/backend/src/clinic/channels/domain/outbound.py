"""The rules of a patient message before it leaves (P4-S07, E03-S04, E03-S06; backend LLD 10.1 "Outbound
policy checks"). Pure: no I/O, so each rule is tested on its own.

- Purposes use the backlog's names on the wire and the `messages.purpose` vocabulary of revision 0014 in
  storage (`STORED_PURPOSE`); each names the consent it needs, or none for a reply to the patient's own
  message, an OTP the patient asked for, and alerts.
- Channels are tried in the patient's preferred order, then WhatsApp, Telegram, SMS, email.
- Quiet hours hold a non-urgent message until the window ends in the branch's time zone (default 21:00-08:00,
  Proposed in P4-S07-AC3); urgent messages (emergency replies, same-day changes, OTPs) go at once.
- A template body has numbered placeholders `{{1}}`, `{{2}}` named by `variables_doc.variables`; every one
  must have a non-empty value, or nothing is sent (P4-S07-AC5).
"""

import re
from collections.abc import Iterable, Mapping, Sequence
from dataclasses import dataclass
from datetime import UTC, date, datetime, time, timedelta
from typing import Final, Literal
from zoneinfo import ZoneInfo

from clinic.channels.domain.errors import TemplateRenderFailed
from clinic.shared.ports import ConsentPurpose

type Purpose = Literal[
    "reply",
    "staff_reply",
    "confirmation",
    "reminder",
    "otp",
    "waitlist_offer",
    "queue_update",
    "delay_alert",
    "document_link",
    "payment_link",
    "receipt",
    "survey",
    "journey_step",
    "alert",
    "marketing",
    "family_update",  # the desk approved or rejected the holder's family change request (E06-S08-AC3)
    "profile_claim",  # a claim of a person was made, disputed, decided, cancelled or completed (E06-S06)
    "privacy_notice",  # the notice a person agreed to at the desk (E02-S02-AC5)
    "rights_update",  # the decision on a data rights request, with the grievance route (E02-S04-AC6)
]
type SendChannel = Literal["whatsapp", "telegram", "sms", "email"]
type SkipReason = Literal[
    "consent_withdrawn",
    "minor_marketing",
    "opted_out",
    "no_channel",
    "quiet_hours",
    "template_not_approved",
    "sms_template_not_registered",
    "outside_service_window",
    "link_ended",  # a family or rights notice whose holder is no longer linked to the person when it goes out
]

PURPOSES: Final[tuple[Purpose, ...]] = (
    "reply",
    "staff_reply",
    "confirmation",
    "reminder",
    "otp",
    "waitlist_offer",
    "queue_update",
    "delay_alert",
    "document_link",
    "payment_link",
    "receipt",
    "survey",
    "journey_step",
    "alert",
    "marketing",
    "family_update",
    "profile_claim",
    "privacy_notice",
    "rights_update",
)
FALLBACK_ORDER: Final[tuple[SendChannel, ...]] = ("whatsapp", "telegram", "sms", "email")
CONVERSATION_PURPOSES: Final = frozenset({"reply", "staff_reply"})
URGENT_PURPOSES: Final = frozenset({"otp", "alert", "reply", "staff_reply"})
MARKETING_MIN_AGE: Final = 18
DEFAULT_QUIET_START: Final = time(21, 0)
DEFAULT_QUIET_END: Final = time(8, 0)

# Revision 0014's `messages.purpose` values; usage reports keep the backlog's names (backend LLD 10.1).
STORED_PURPOSE: Final[Mapping[Purpose, str]] = {
    "reply": "conversation",
    "staff_reply": "conversation",
    "confirmation": "booking",
    "reminder": "reminder",
    "otp": "otp",
    "waitlist_offer": "waitlist_offer",
    "queue_update": "queue_update",
    "delay_alert": "delay_alert",
    "document_link": "document_delivery",
    "payment_link": "payment",
    "receipt": "payment",
    "survey": "survey",
    "journey_step": "journey",
    "alert": "notification",
    "marketing": "other",
    "family_update": "notification",
    "profile_claim": "notification",
    "privacy_notice": "notification",
    "rights_update": "notification",
}
# Revision 0016's `notifications.kind` values for the sends that are notices, not conversation replies.
NOTICE_KIND: Final[Mapping[Purpose, str]] = {
    "confirmation": "booking_confirmed",
    "reminder": "reminder",
    "otp": "otp",
    "waitlist_offer": "waitlist_offer",
    "queue_update": "queue_update",
    "delay_alert": "delay_alert",
    "document_link": "document_ready",
    "payment_link": "payment_link",
    "receipt": "receipt",
    "survey": "survey",
    "journey_step": "journey_step",
    "alert": "staff_alert",
    "marketing": "staff_alert",
    "family_update": "family_update",  # revision 0043
    "profile_claim": "profile_claim",  # revision 0046
    "privacy_notice": "privacy_notice",  # revision 0048
    "rights_update": "rights_update",  # revision 0052
}
CONSENT_FOR: Final[Mapping[Purpose, ConsentPurpose | None]] = {
    "reply": None,
    "staff_reply": None,
    "otp": None,
    "alert": None,
    "confirmation": "booking_and_reminders",
    "reminder": "booking_and_reminders",
    "queue_update": "booking_and_reminders",
    "delay_alert": "booking_and_reminders",
    "document_link": "booking_and_reminders",
    "payment_link": "booking_and_reminders",
    "receipt": "booking_and_reminders",
    "waitlist_offer": "waitlist_offers",
    "survey": "survey",
    "journey_step": "journey",
    "marketing": "marketing",
    # The outcome of a change the holder asked for: like a booking notice, only a withdrawal stops it.
    "family_update": "booking_and_reminders",
    # Who may take over a person's record is a security notice: no consent choice stops it (D-92).
    "profile_claim": None,
    # The notice of what the person just agreed to: part of recording that consent, not a use of it.
    "privacy_notice": None,
    # The answer to a request under the DPDP Act the person made: owed to them whatever they consented to.
    "rights_update": None,
}
# Notices that tell a holder about a change to who controls a record, which they must be able to object to:
# no channel opt-out stops them (D-92; security review of the claim window).
SECURITY_PURPOSES: Final[frozenset[Purpose]] = frozenset({"profile_claim"})

_PLACEHOLDER: Final = re.compile(r"\{\{\s*([0-9]{1,2})\s*\}\}")


def channel_order(preferred: str | None, reachable: Iterable[SendChannel]) -> list[SendChannel]:
    """The channels to try, preferred first, among those the person can be reached on."""
    can = set(reachable)
    first: list[SendChannel] = [channel for channel in FALLBACK_ORDER if channel == preferred]
    ordered: list[SendChannel] = []
    for channel in (*first, *FALLBACK_ORDER):
        if channel in can and channel not in ordered:
            ordered.append(channel)
    return ordered


def age_on(born: date, day: date) -> int:
    return day.year - born.year - ((day.month, day.day) < (born.month, born.day))


def marketing_refusal(
    purpose: Purpose, *, consented: bool, born: date | None, today: date
) -> SkipReason | None:
    """Why a marketing message may not go (E03-S04-AC4): no purpose-level consent, or a minor today."""
    if purpose != "marketing":
        return None
    if not consented:
        return "consent_withdrawn"
    if born is None or age_on(born, today) < MARKETING_MIN_AGE:
        return "minor_marketing"
    return None


@dataclass(frozen=True, slots=True)
class QuietHours:
    start: time = DEFAULT_QUIET_START
    end: time = DEFAULT_QUIET_END

    def release_at(self, now: datetime, zone: ZoneInfo) -> datetime | None:
        """When a non-urgent message may go, in UTC, or None if it may go now."""
        local = now.astimezone(zone)
        start, end = self.start, self.end
        if start == end:
            return None
        clock = local.time()
        overnight = start > end
        inside = (clock >= start or clock < end) if overnight else (start <= clock < end)
        if not inside:
            return None
        release_day = local.date()
        if overnight and clock >= start:
            release_day += timedelta(days=1)
        released = datetime.combine(release_day, end, tzinfo=zone)
        return released.astimezone(UTC)


def template_variables(variables_doc: Mapping[str, object]) -> dict[int, str]:
    """Placeholder numbers to variable names: `variables_doc.variables` lists the names in order from 1."""
    names = variables_doc.get("variables")
    if not isinstance(names, list):
        return {}
    found: dict[int, str] = {}
    for index, entry in enumerate(names, start=1):
        name = entry.get("name") if isinstance(entry, Mapping) else entry
        if isinstance(name, str) and name:
            found[index] = name
    return found


def render_template(
    name: str, body_text: str, variables_doc: Mapping[str, object], values: Mapping[str, str]
) -> tuple[str, list[str]]:
    """The text a patient reads and the positional parameters, in placeholder order. A placeholder without a
    name or a value raises TEMPLATE_RENDER_FAILED naming the template and the variable (P4-S07-AC5)."""
    names = template_variables(variables_doc)
    numbers = [int(found) for found in _PLACEHOLDER.findall(body_text)]
    params: dict[int, str] = {}
    for number in numbers:
        variable = names.get(number, str(number))
        value = values.get(variable)
        if value is None or not value.strip():
            raise TemplateRenderFailed(
                f"Template {name} needs a value for {variable}.", template=name, variable=variable
            )
        params[number] = value.strip()
    text = _PLACEHOLDER.sub(lambda match: params[int(match.group(1))], body_text)
    return text, [params[number] for number in sorted(params)]


def required_variables(body_text: str, variables_doc: Mapping[str, object]) -> Sequence[str]:
    names = template_variables(variables_doc)
    return [names.get(int(found), found) for found in dict.fromkeys(_PLACEHOLDER.findall(body_text))]
