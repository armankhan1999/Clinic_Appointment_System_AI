"""A hospital's settings with branch overrides (P2-S06; data LLD 3.4; E03-S10; E09-S08).

Pure rules, no I/O. The hospital's values are the `clinic_settings` row: Phase 1 columns plus sections of its
`settings_doc`. A branch stores only the values that differ, in `branch_settings.overrides_doc`; a value the
branch does not store is inherited. Keys are dotted paths into the documents, so `channels.web_chat` is
`{"channels": {"web_chat": ...}}`; the database checks `cutoff_minutes` and `booking_window_days` at the top
of the overrides document (revision 0011), which is why those keep their column names.
"""

from collections.abc import Iterable, Mapping
from dataclasses import dataclass
from typing import Any, Final, Literal

type Source = Literal["tenant", "branch"]

SCHEMA_VERSION: Final = 1

# Booking bounds of P2-S06-AC3 (Proposed): the API refuses values outside them at both levels.
CUTOFF_MINUTES: Final = (0, 1440)
BOOKING_WINDOW_DAYS: Final = (1, 365)
ESCALATION_MINUTES: Final = (1, 60)
# Minimum gap between one doctor's sessions at two branches (data LLD 3.4, range Proposed; E01-S04-AC2).
TRAVEL_BUFFER_MINUTES: Final = (0, 240)
DEFAULT_TRAVEL_BUFFER_MINUTES: Final = 30  # Proposed
# The OPD queue (plan feature F13), backend LLD settings rows queue.token_prefix and queue.interleave_ratio.
QUEUE: Final = "F13"
LABEL_PREFIX: Final = r"^[A-Z0-9]{1,4}$"
DEFAULT_LABEL_PREFIX: Final = "OPD"  # Proposed
INTERLEAVE_RATIO: Final = (1, 5)  # range Proposed
DEFAULT_INTERLEAVE_RATIO: Final = 2
# Only a chain has sessions at more than one branch, so only a chain sets the buffer (backend LLD 11.3).
CHAIN: Final = "F1.chain"
SHARE_RECORD_ACROSS_BRANCHES: Final = "share_patient_record_across_branches"
# The tenant-wide work queue that takes handoffs from chats with no branch chosen yet (E01-S06-AC2).
CENTRAL_QUEUE: Final = "handoff.central_queue_id"
# Document settings of e-prescriptions and reports (E15-S11; backend LLD 11.3 care.signature_tier,
# care.delivery_mode, alerts.on_call_doctor_staff_user_id). F15 gates them; the on-call doctor is also F17's.
DOCUMENTS: Final = "F15"
JOURNEYS: Final = "F17"
SIGNATURE_TIER: Final = "care.signature_tier"
DELIVERY_MODE: Final = "care.delivery_mode"
ON_CALL_DOCTOR: Final = "alerts.on_call_doctor_staff_user_id"
SIGNATURE_TIERS: Final = ("image_signature", "dsc", "esign")
DELIVERY_MODES: Final = ("otp_link", "pdf")

# BCP 47 primary tags the product offers (Proposed, decision D-82). English and Hindi are in every plan; the
# others are regional languages, feature F10.regional (backend LLD 11.3).
LOCALES: Final = ("en", "hi", "bn", "gu", "kn", "ml", "mr", "or", "pa", "ta", "te")
LOCALES_IN_EVERY_PLAN: Final = frozenset({"en", "hi"})
REGIONAL_LANGUAGES: Final = "F10.regional"

CHANNELS: Final = ("whatsapp", "sms", "email", "telegram", "web_chat")
# Channels are in every plan (BRD "Three plans"; backend LLD 11.3: F3 is never a gate). Defaults keep what a
# Phase 1 hospital has: Telegram on, and web chat off until a hospital turns its widget on.
DEFAULT_CHANNELS: Final[Mapping[str, bool]] = {
    "whatsapp": True,
    "sms": True,
    "email": True,
    "telegram": True,
    "web_chat": False,
}

# Doctor-profile fields patients may see (E09-S08). The name is always shown. Registration details cannot be
# hidden: the factual directory needs them (E09-S08-AC3).
PROFILE_FIELDS: Final = (
    "photo",
    "qualifications",
    "specialty",
    "department",
    "languages",
    "consult_modes",
    "bio",
    "fee",
    "hpr_id",
    "registration_council",
    "registration_number",
)
REQUIRED_PROFILE_FIELDS: Final = frozenset({"registration_council", "registration_number"})
DEFAULT_ESCALATION_MINUTES: Final = 2  # E01-S06-AC3, Proposed


@dataclass(frozen=True, slots=True)
class SettingKey:
    """One setting: where the hospital keeps it, and whether a branch may override it."""

    name: str  # dotted path; also the audit and event vocabulary
    section: str  # lower snake case code for audit actions and events
    column: str | None  # the clinic_settings column, or None for a settings_doc path
    branch: bool  # a branch may override it


KEYS: Final[tuple[SettingKey, ...]] = (
    SettingKey("clinic_name", "general", "clinic_name", branch=False),
    SettingKey("phone", "general", "phone", branch=False),
    SettingKey("address", "general", "address", branch=False),
    SettingKey("timezone", "general", "timezone", branch=False),
    SettingKey("staff_hours_text", "general", "staff_hours_text", branch=True),
    SettingKey("emergency.casualty_number", "emergency", "emergency_number", branch=True),
    SettingKey("emergency_phrases", "emergency", "emergency_phrases", branch=True),
    SettingKey("emergency.escalation_minutes", "emergency", None, branch=True),
    SettingKey("cutoff_minutes", "booking", "cutoff_minutes", branch=True),
    SettingKey("booking_window_days", "booking", "booking_window_days", branch=True),
    SettingKey("max_upcoming_per_patient", "booking", "max_upcoming_per_patient", branch=True),
    SettingKey("max_per_doctor_per_day", "booking", "max_per_doctor_per_day", branch=True),
    SettingKey("morning_end", "booking", "morning_end", branch=False),
    SettingKey("afternoon_end", "booking", "afternoon_end", branch=False),
    SettingKey("default_language", "language", "default_locale", branch=True),
    SettingKey("enabled_languages", "language", "enabled_locales", branch=False),
    *(SettingKey(f"channels.{name}", "channels", None, branch=True) for name in CHANNELS),
    SettingKey("profiles.visible_fields", "profiles", None, branch=False),
    SettingKey("roster.travel_buffer_minutes", "roster", None, branch=False),
    SettingKey("queue.token_prefix", "queue", None, branch=True),
    SettingKey("queue.interleave_ratio", "queue", None, branch=True),
    # Read by record_group_for() (revision 0034) under this exact name; off until the chain's DPO confirms
    # the legal basis for one record across legal entities (E01-S07-AC5).
    SettingKey(SHARE_RECORD_ACROSS_BRANCHES, "patients", None, branch=False),
    SettingKey(CENTRAL_QUEUE, "handoff", None, branch=False),
    SettingKey(SIGNATURE_TIER, "documents", None, branch=True),
    SettingKey(DELIVERY_MODE, "documents", None, branch=True),
    # Set per branch only: the hospital's value stays null (the settings API offers it on branches).
    SettingKey(ON_CALL_DOCTOR, "documents", None, branch=True),
)
BY_NAME: Final[Mapping[str, SettingKey]] = {key.name: key for key in KEYS}
BRANCH_KEYS: Final = tuple(key.name for key in KEYS if key.branch)

DOC_DEFAULTS: Final[Mapping[str, object]] = {
    "emergency.escalation_minutes": DEFAULT_ESCALATION_MINUTES,
    **{f"channels.{name}": on for name, on in DEFAULT_CHANNELS.items()},
    "profiles.visible_fields": list(PROFILE_FIELDS),
    "roster.travel_buffer_minutes": DEFAULT_TRAVEL_BUFFER_MINUTES,
    "queue.token_prefix": DEFAULT_LABEL_PREFIX,
    "queue.interleave_ratio": DEFAULT_INTERLEAVE_RATIO,
    SHARE_RECORD_ACROSS_BRANCHES: False,
    CENTRAL_QUEUE: None,
    SIGNATURE_TIER: "image_signature",  # Proposed (backend LLD 11.3)
    DELIVERY_MODE: "otp_link",
    ON_CALL_DOCTOR: None,
}
# Not offered in R1 (E09-S06-AC3): stored off for every tenant, never part of the settings API.
RATING_SUMMARIES_PUBLIC: Final = False


def get_path(doc: Mapping[str, Any], name: str) -> object | None:
    node: object = doc
    for part in name.split("."):
        if not isinstance(node, Mapping) or part not in node:
            return None
        node = node[part]
    return node


def set_path(doc: dict[str, Any], name: str, value: object) -> None:
    *parents, leaf = name.split(".")
    node = doc
    for part in parents:
        child = node.get(part)
        if not isinstance(child, dict):
            child = {}
            node[part] = child
        node = child
    node[leaf] = value


def remove_path(doc: dict[str, Any], name: str) -> None:
    """Drops the value and any section it leaves empty."""
    *parents, leaf = name.split(".")
    trail: list[tuple[dict[str, Any], str]] = []
    node = doc
    for part in parents:
        child = node.get(part)
        if not isinstance(child, dict):
            return
        trail.append((node, part))
        node = child
    node.pop(leaf, None)
    for parent, part in reversed(trail):
        if parent[part]:
            break
        del parent[part]


@dataclass(frozen=True, slots=True)
class Effective:
    value: object
    source: Source
    tenant_value: object


def tenant_values(columns: Mapping[str, object], settings_doc: Mapping[str, Any]) -> dict[str, object]:
    """The hospital's value of every key; a document key the row lacks has its default."""
    values: dict[str, object] = {}
    for key in KEYS:
        if key.column is not None:
            values[key.name] = columns[key.column]
        else:
            stored = get_path(settings_doc, key.name)
            values[key.name] = DOC_DEFAULTS[key.name] if stored is None else stored
    return values


def branch_overrides(overrides_doc: Mapping[str, Any]) -> dict[str, object]:
    """The keys a branch overrides; unknown keys in the document are ignored."""
    found: dict[str, object] = {}
    for name in BRANCH_KEYS:
        value = get_path(overrides_doc, name)
        if value is not None:
            found[name] = value
    return found


def effective(tenant: Mapping[str, object], overrides: Mapping[str, object]) -> dict[str, Effective]:
    return {
        name: Effective(overrides[name], "branch", value)
        if name in overrides
        else Effective(value, "tenant", value)
        for name, value in tenant.items()
    }


def sections_of(names: Iterable[str]) -> list[str]:
    return sorted({BY_NAME[name].section for name in names})


def locales_needing_regional(languages: Iterable[str]) -> list[str]:
    return sorted(set(languages) - LOCALES_IN_EVERY_PLAN)
