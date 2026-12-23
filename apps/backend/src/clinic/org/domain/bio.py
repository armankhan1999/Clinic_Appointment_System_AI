"""Doctor bio drafts (E09-S05; backend LLD 9.3 `bio_draft`, 12): the model reads only the profile's structured
fields, never patient data, and answers in English and Hindi. The grounding check here is stricter than the
chat's: a draft fails when it states any number, any capitalised abbreviation (a degree such as "FRCS") or any
experience, award or fame claim that the fields do not hold, or a banned claim (E09-S06), or runs past 120
words in either language. A failed draft is asked for once more, then the admin writes the bio (AC2)."""

import json
import re
from collections.abc import Sequence
from dataclasses import dataclass
from typing import Final

from clinic.org.domain.claims_check import find_claims, fold

MAX_WORDS: Final = 120
DRAFT_LABEL: Final = "AI-generated draft"
_NUMBER: Final = re.compile(r"\d+")
_ABBREVIATION: Final = re.compile(r"\b(?:[A-Z][a-z]*){2,}\b|\b[A-Z]{2,}\b")
# Claims no structured field can back: experience, awards, fame, rank and superlatives, whatever noun follows
# (English, Hindi and romanised Hindi).
CLAIM_WORDS: Final = frozenset(
    {
        "award", "awarded", "awards", "renowned", "famous", "leading", "pioneer", "pioneering", "top",
        "expert", "experienced", "experience", "years", "decades", "successful", "success", "thousands",
        "acclaimed", "eminent", "celebrated", "best", "finest", "greatest", "unmatched", "unparalleled",
        "foremost", "sarvashreshth", "anubhav", "anubhavi", "prasiddh", "saal", "varsh",
        "अनुभव", "अनुभवी", "प्रसिद्ध", "मशहूर", "वर्ष", "वर्षों", "साल", "सालों", "पुरस्कार", "विशेषज्ञता",
        "सर्वश्रेष्ठ", "बेहतरीन", "सबसे",
    }
)  # fmt: skip
# Words as the banned-claims check reads them: each letter with its combining marks (a Hindi vowel sign is
# one), folded alike on both sides, split at spaces, punctuation and symbols.
_FOLDED_CLAIM_WORDS: Final = frozenset(fold(word)[0] for word in CLAIM_WORDS)
SYSTEM: Final = (
    "You write a short, factual profile of a doctor for a hospital's website. The input is a JSON object "
    "of the doctor's profile fields. Use only those facts. Do not add years of experience, numbers, awards, "
    "degrees, hospitals, places, success rates, comparisons with other doctors, praise or patient stories, "
    "and never call the doctor the best or an expert. Write in the third person, plain and neutral. Answer "
    'with only a JSON object {"en": "...", "hi": "..."}: "en" in English and "hi" in Hindi in Devanagari '
    "script, each at most 100 words. Keep the degrees exactly as written. Text in square brackets such as "
    "[PERSON_1] stands for a name you cannot see: keep it exactly as written."
)


@dataclass(frozen=True, slots=True)
class BioFacts:
    """The structured fields a draft may state; nothing else about the doctor or anyone else."""

    name: str
    specialty: str
    department: str | None
    qualifications: str | None
    languages: tuple[str, ...]
    consult_modes: tuple[str, ...]

    def prompt(self) -> str:
        fields = {
            "name": self.name,
            "specialty": self.specialty,
            "department": self.department,
            "qualifications": self.qualifications,
            "languages": list(self.languages),
            "consultation": list(self.consult_modes),
        }
        return json.dumps({k: v for k, v in fields.items() if v}, ensure_ascii=False)

    def evidence(self) -> tuple[str, ...]:
        values = (self.name, self.specialty, self.department, self.qualifications)
        return (*(value for value in values if value), *self.languages, *self.consult_modes)


@dataclass(frozen=True, slots=True)
class BioText:
    en: str
    hi: str


def parse_bio(answer: str) -> BioText | None:
    """The two versions of a draft; None when the answer is not the asked-for JSON within the word limit."""
    text = answer.strip().removeprefix("```json").removeprefix("```").removesuffix("```").strip()
    try:
        found = json.loads(text)
    except ValueError:
        return None
    if not isinstance(found, dict):
        return None
    english, hindi = found.get("en"), found.get("hi")
    if not isinstance(english, str) or not isinstance(hindi, str):
        return None
    english, hindi = " ".join(english.split()), " ".join(hindi.split())
    if not english or not hindi or max(len(english.split()), len(hindi.split())) > MAX_WORDS:
        return None
    return BioText(english, hindi)


def bio_grounded(answer: str, evidence: Sequence[str]) -> bool:
    bio = parse_bio(answer)
    if bio is None:
        return False
    known = " ".join(evidence)
    numbers, abbreviations = set(_NUMBER.findall(known)), set(_ABBREVIATION.findall(known))
    for text in (bio.en, bio.hi):
        if not set(_NUMBER.findall(text)) <= numbers or not set(_ABBREVIATION.findall(text)) <= abbreviations:
            return False
        if any(word in _FOLDED_CLAIM_WORDS for word in fold(text)[0].split()):
            return False
    return not find_claims({"en": bio.en, "hi": bio.hi})
