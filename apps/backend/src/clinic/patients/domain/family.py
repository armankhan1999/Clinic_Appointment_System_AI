"""Family rules: who can be added to a number, and each hospital's family policy (E06-S02, E06-S10; data LLD
3.5; backend LLD 11.5). Pure rules, no I/O.

The relationship codes are fixed for every tenant (the CHECK on `family_links.relationship`). A hospital
chooses which codes it offers and may relabel them in English and Hindi together; without its own labels the
apps show the standard ones from their message catalogue. A hospital's member limit is 1 to 6, matching the
six ABHA numbers ABDM allows per mobile number (ABDM-1124).
"""

import unicodedata
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from datetime import date
from typing import Any, Final, Literal, TypeIs, get_args

from clinic.domain.patients import InvalidNameError, normalise_name
from clinic.shared.errors import FieldProblem

type Relationship = Literal["self", "spouse", "child", "parent", "sibling", "grandparent", "other"]
type Sex = Literal["female", "male", "other", "undisclosed"]

RELATIONSHIPS: Final[tuple[Relationship, ...]] = get_args(Relationship.__value__)
SEXES: Final[tuple[Sex, ...]] = get_args(Sex.__value__)
MAX_MEMBERS_CAP: Final = 6
DEFAULT_MAX_MEMBERS: Final = 6
NAME_MAX: Final = 100
LABEL_MAX: Final = 40
OLDEST_YEARS: Final = 120
AGE_OF_MAJORITY: Final = 18  # DPDP Act 2023 s.2(f); a younger person's data needs a guardian (s.9)
# Where the family policy lives in `clinic_settings.settings_doc` (backend LLD 11.5: family.relationships,
# family.max_members).
DOC_SECTION: Final = "family"


@dataclass(frozen=True, slots=True)
class RelationshipSetting:
    code: Relationship
    offered: bool
    label_en: str | None = None
    label_hi: str | None = None


@dataclass(frozen=True, slots=True)
class FamilyPolicy:
    relationships: tuple[RelationshipSetting, ...]
    max_members: int

    def offers(self, code: str) -> bool:
        return any(setting.code == code and setting.offered for setting in self.relationships)

    def to_doc(self) -> dict[str, Any]:
        return {
            "relationships": {
                s.code: {"offered": s.offered, "label_en": s.label_en, "label_hi": s.label_hi}
                for s in self.relationships
            },
            "max_members": self.max_members,
        }


DEFAULT_POLICY: Final = FamilyPolicy(
    tuple(RelationshipSetting(code, offered=True) for code in RELATIONSHIPS), DEFAULT_MAX_MEMBERS
)


def policy_from_doc(settings_doc: Mapping[str, Any] | None) -> FamilyPolicy:
    """The stored policy, with the defaults of E06-S10-AC1 for anything a hospital never set."""
    section = (settings_doc or {}).get(DOC_SECTION)
    if not isinstance(section, Mapping):
        return DEFAULT_POLICY
    stored = section.get("relationships")
    stored = stored if isinstance(stored, Mapping) else {}
    relationships = []
    for code in RELATIONSHIPS:
        entry = stored.get(code)
        entry = entry if isinstance(entry, Mapping) else {}
        relationships.append(
            RelationshipSetting(
                code,
                offered=entry.get("offered") is not False,
                label_en=_text_or_none(entry.get("label_en")),
                label_hi=_text_or_none(entry.get("label_hi")),
            )
        )
    limit = section.get("max_members")
    if isinstance(limit, bool) or not isinstance(limit, int) or not 1 <= limit <= MAX_MEMBERS_CAP:
        limit = DEFAULT_MAX_MEMBERS
    return FamilyPolicy(tuple(relationships), limit)


def _text_or_none(value: object) -> str | None:
    return value if isinstance(value, str) and value else None


@dataclass(frozen=True, slots=True)
class RelationshipChange:
    code: str
    offered: bool
    label_en: str | None = None
    label_hi: str | None = None


def changed_policy(
    current: FamilyPolicy, relationships: Sequence[RelationshipChange] | None, max_members: int | None
) -> tuple[FamilyPolicy, list[FieldProblem]]:
    """The policy after an admin's change, and what is wrong with the change (E06-S10-AC2, AC4)."""
    problems: list[FieldProblem] = []
    limit = current.max_members
    if max_members is not None:
        if not 1 <= max_members <= MAX_MEMBERS_CAP:
            problems.append(
                FieldProblem(
                    "/max_members",
                    "out_of_range",
                    f"The limit is 1 to {MAX_MEMBERS_CAP}: ABDM allows six ABHA numbers per mobile number "
                    "(ABDM-1124).",
                )
            )
        else:
            limit = max_members
    settings = {setting.code: setting for setting in current.relationships}
    seen: set[str] = set()
    for index, change in enumerate(relationships or ()):
        pointer = f"/relationships/{index}"
        if change.code not in settings:
            problems.append(
                FieldProblem(
                    f"{pointer}/code", "unknown_code", "Relationship codes cannot be added or renamed."
                )
            )
            continue
        if change.code in seen:
            problems.append(FieldProblem(f"{pointer}/code", "duplicate", "Each code may appear once."))
            continue
        seen.add(change.code)
        if (change.label_en is None) != (change.label_hi is None):
            problems.append(
                FieldProblem(
                    f"{pointer}/{'label_hi' if change.label_hi is None else 'label_en'}",
                    "label_needs_both_languages",
                    "A label needs both English and Hindi text.",
                )
            )
            continue
        settings[change.code] = RelationshipSetting(
            settings[change.code].code, change.offered, change.label_en, change.label_hi
        )
    after = FamilyPolicy(tuple(settings[code] for code in RELATIONSHIPS), limit)
    if not any(setting.offered for setting in after.relationships):
        problems.append(FieldProblem("/relationships", "none_offered", "Offer at least one relationship."))
    return after, problems


# --- members ---


@dataclass(frozen=True, slots=True)
class NewMember:
    full_name: str
    date_of_birth: date
    sex: Sex
    relationship: Relationship


def is_sex(value: str) -> TypeIs[Sex]:
    return value in SEXES


def is_relationship(value: str) -> TypeIs[Relationship]:
    return value in RELATIONSHIPS


def member_problems(
    full_name: str,
    date_of_birth: date,
    sex: str,
    relationship: str,
    *,
    today: date,
    policy: FamilyPolicy,
) -> NewMember | list[FieldProblem]:
    """A member to add, or the field problems of E06-S02-AC2. `today` is the hospital's date."""
    problems: list[FieldProblem] = []
    name = ""
    try:
        name = normalise_name(full_name, max_length=NAME_MAX)
    except InvalidNameError:
        problems.append(_NAME_PROBLEM)
    if (late := _birth_problem(date_of_birth, today)) is not None:
        problems.append(late)
    if not is_sex(sex):
        problems.append(_SEX_PROBLEM)
    # "self" once per number is the service's check: it needs the members already linked.
    offered = is_relationship(relationship) and policy.offers(relationship)
    if not offered:
        problems.append(
            FieldProblem("/relationship", "invalid_choice", "Choose one of the offered relationships.")
        )
    if problems or not is_sex(sex) or not is_relationship(relationship):
        return problems
    return NewMember(name, date_of_birth, sex, relationship)


@dataclass(frozen=True, slots=True)
class MemberChange:
    """The fields a correction sets (E06-S08); None leaves a field as it is."""

    full_name: str | None
    date_of_birth: date | None
    sex: Sex | None


def change_problems(
    full_name: str | None, date_of_birth: date | None, sex: str | None, *, today: date
) -> MemberChange | list[FieldProblem]:
    """A correction of a member, checked by the rules of an add for the fields it sets."""
    problems: list[FieldProblem] = []
    name: str | None = None
    if full_name is not None:
        try:
            name = normalise_name(full_name, max_length=NAME_MAX)
        except InvalidNameError:
            problems.append(_NAME_PROBLEM)
    if date_of_birth is not None and (late := _birth_problem(date_of_birth, today)) is not None:
        problems.append(late)
    checked_sex: Sex | None = None
    if sex is not None:
        if is_sex(sex):
            checked_sex = sex
        else:
            problems.append(_SEX_PROBLEM)
    if problems:
        return problems
    return MemberChange(name, date_of_birth, checked_sex)


_NAME_PROBLEM: Final = FieldProblem(
    "/full_name", "invalid_name", f"Enter the full name, 2 to {NAME_MAX} letters."
)
_SEX_PROBLEM: Final = FieldProblem("/sex", "invalid_choice", "Choose one of the options.")


def _birth_problem(date_of_birth: date, today: date) -> FieldProblem | None:
    if date_of_birth > today:
        return FieldProblem("/date_of_birth", "in_future", "The date of birth cannot be in the future.")
    if date_of_birth < _years_before(today, OLDEST_YEARS):
        return FieldProblem(
            "/date_of_birth", "too_old", f"The date of birth cannot be more than {OLDEST_YEARS} years ago."
        )
    return None


def _years_before(day: date, years: int) -> date:
    try:
        return day.replace(year=day.year - years)
    except ValueError:  # 29 February
        return day.replace(year=day.year - years, day=28)


def age_on(date_of_birth: date, day: date) -> int:
    return day.year - date_of_birth.year - ((day.month, day.day) < (date_of_birth.month, date_of_birth.day))


def name_key(full_name: str) -> str:
    """How two spellings of one name compare (E06-S02-AC3): compatibility forms folded (NFKC), case folded
    in every script, and runs of spaces made one."""
    return " ".join(unicodedata.normalize("NFKC", full_name).casefold().split())


# --- the person picker (E06-S03) ---

type PickerLanguage = Literal["en", "hi"]

# The standard labels when a hospital has not set its own. A native speaker reviews the Hindi before release.
STANDARD_LABELS: Final[dict[PickerLanguage, dict[Relationship, str]]] = {
    "en": {
        "self": "self",
        "spouse": "spouse",
        "child": "child",
        "parent": "parent",
        "sibling": "sibling",
        "grandparent": "grandparent",
        "other": "other",
    },
    "hi": {
        "self": "स्वयं",
        "spouse": "पति/पत्नी",
        "child": "संतान",
        "parent": "माता/पिता",
        "sibling": "भाई/बहन",
        "grandparent": "दादा-दादी/नाना-नानी",
        "other": "अन्य",
    },
}
MONTHS: Final[dict[PickerLanguage, tuple[str, ...]]] = {
    "en": ("Jan", "Feb", "Mar", "Apr", "May", "Jun", "Jul", "Aug", "Sep", "Oct", "Nov", "Dec"),
    "hi": (
        "जनवरी",
        "फ़रवरी",
        "मार्च",
        "अप्रैल",
        "मई",
        "जून",
        "जुलाई",
        "अगस्त",
        "सितंबर",
        "अक्टूबर",
        "नवंबर",
        "दिसंबर",
    ),
}
SOMEONE_NEW: Final[dict[PickerLanguage, str]] = {"en": "Someone new", "hi": "कोई नया व्यक्ति"}


def picker_language(locale: str) -> PickerLanguage:
    """ "hi-IN" and "hi" read Hindi; every other language reads English until it has a catalogue."""
    return "hi" if locale.lower().split("-")[0] == "hi" else "en"


def relationship_label(policy: FamilyPolicy, code: Relationship, language: PickerLanguage) -> str:
    """The hospital's own label in the language, else the standard one (E06-S10-AC3)."""
    setting = next((s for s in policy.relationships if s.code == code), None)
    own = None if setting is None else (setting.label_hi if language == "hi" else setting.label_en)
    return own or STANDARD_LABELS[language][code]


def picker_label(
    full_name: str, relationship: str, date_of_birth: date | None, language: PickerLanguage
) -> str:
    """`Rohan Verma (son, 03 Jul 2015)` (E06-S03-AC1, AC3). Without a date of birth: `Rohan Verma (son)`."""
    if date_of_birth is None:
        return f"{full_name} ({relationship})"
    born = f"{date_of_birth.day:02d} {MONTHS[language][date_of_birth.month - 1]} {date_of_birth.year}"
    return f"{full_name} ({relationship}, {born})"
