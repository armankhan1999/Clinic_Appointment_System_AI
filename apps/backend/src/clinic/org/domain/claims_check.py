"""Banned claims in doctor profile text (E09-S06-T01; NMC advertising rules).

Every free-text field is matched on whole phrases in English, Devanagari Hindi and romanised Hindi. Text and
phrases are folded the same way first (security review): NFKC, so compatibility forms such as full-width
letters match their plain ones; invisible characters removed before and after NFKC, never turned into spaces,
so they cannot split a word (every format character, Unicode category Cf, such as the zero-width joiner and
non-joiner and the soft hyphen, and every other Default_Ignorable_Code_Point, such as the combining grapheme
joiner, variation selectors and Hangul fillers, which NFKC can produce from another filler); case folded;
apostrophes dropped; controls that are not whitespace (such as U+0001 and U+007F), surrogates, private-use and
unassigned code points removed, never turned into spaces (security review); other punctuation, symbols and
spacing, U+0085 among them, one space. ZWJ and ZWNJ only shape how Hindi is
drawn, so a phrase written with or without them is the same phrase. A hit names the field, the phrase as
written in the field (its span), the rule key the editor explains, and the list version.

The folding is the second guard. The first is at input (`hidden_characters`): profile text holding a character
that draws as nothing or as a blank that is not a space is refused, since a Hangul filler between two words
looks like a space but folds to none ("best" + U+3164 + "cardiologist"). So is every control, surrogate,
private-use or unassigned code point (categories Cc, Cs, Co, Cn), except a tab or newline in a field written
over several lines.
"""

import unicodedata
from collections.abc import Mapping
from dataclasses import dataclass
from typing import Final

from clinic.org.domain.banned_phrases import PHRASES, VERSION
from clinic.shared.errors import FieldProblem, ValidationProblem

RULE_TEXT = {
    "superlative": "A profile may not claim to be better than other doctors.",
    "guarantee": "A profile may not promise a cure or a result.",
    "testimonial": "A profile may not quote patients' praise.",
}
_APOSTROPHES: Final = frozenset("'`\N{RIGHT SINGLE QUOTATION MARK}\N{LEFT SINGLE QUOTATION MARK}")
_JOINERS: Final = frozenset("\N{ZERO WIDTH JOINER}\N{ZERO WIDTH NON-JOINER}")
_DEVANAGARI: Final = range(0x0900, 0x0980)
_SEPARATORS: Final = ("P", "S", "Z")  # punctuation, symbols, separators; whitespace controls join them
# Controls, surrogates, private-use and unassigned code points (Cf is checked as ignorable).
_UNPRINTABLE: Final = frozenset({"Cc", "Cs", "Co", "Cn"})
_LINE_CONTROLS: Final = frozenset("\t\n")
# Default_Ignorable_Code_Point (Unicode 16.0 DerivedCoreProperties) outside category Cf, removed whole.
_IGNORABLE: Final = (
    (0x034F, 0x034F),  # combining grapheme joiner
    (0x115F, 0x1160),  # Hangul choseong and jungseong fillers
    (0x17B4, 0x17B5),  # Khmer inherent vowels
    (0x180B, 0x180F),  # Mongolian free variation selectors and vowel separator
    (0x2065, 0x2065),
    (0x3164, 0x3164),  # Hangul filler
    (0xFE00, 0xFE0F),  # variation selectors
    (0xFFA0, 0xFFA0),  # half-width Hangul filler
    (0xFFF0, 0xFFF8),
    (0xE0000, 0xE0FFF),  # tags and variation selectors supplement, with their unassigned neighbours
)


@dataclass(frozen=True, slots=True)
class BannedClaim:
    field: str
    phrase: str  # as written in the field
    start: int
    end: int
    rule: str
    version: str


def fold(text: str) -> tuple[str, list[tuple[int, int]]]:
    """The folded text, and for each of its characters the span of the original text it came from.

    The text is read a character at a time with its combining marks (and any format characters among them),
    so NFKC composes within that group the same way for text and phrase."""
    folded: list[str] = []
    spans: list[tuple[int, int]] = []
    index = 0
    while index < len(text):
        end = index + 1
        while end < len(text) and _joins(text[end]):
            end += 1
        group = "".join(c for c in text[index:end] if not ignorable(c))
        for character in unicodedata.normalize("NFKC", group).casefold():
            if ignorable(character) or character in _APOSTROPHES:
                continue
            category = unicodedata.category(character)
            if category in _UNPRINTABLE and not character.isspace():
                continue
            if category.startswith(_SEPARATORS) or category in _UNPRINTABLE:
                if not folded or folded[-1] == " ":
                    continue
                character = " "
            folded.append(character)
            spans.append((index, end))
        index = end
    while folded and folded[-1] == " ":
        folded.pop()
        spans.pop()
    return "".join(folded), spans


def ignorable(character: str) -> bool:
    """Drawn as nothing: a format character or another Default_Ignorable_Code_Point."""
    if unicodedata.category(character) == "Cf":
        return True
    point = ord(character)
    return any(low <= point <= high for low, high in _IGNORABLE)


def hidden_characters(text: str, *, multiline: bool = False) -> bool:
    """Whether the text holds an ignorable character (every Default_Ignorable_Code_Point, the Hangul fillers
    among them, and every format character), other than ZWJ or ZWNJ between two Devanagari characters, where
    Hindi uses them to choose how a conjunct is drawn, or a control, surrogate, private-use or unassigned code
    point, other than a tab or newline in a `multiline` field."""
    for index, character in enumerate(text):
        if multiline and character in _LINE_CONTROLS:
            continue
        if unicodedata.category(character) in _UNPRINTABLE:
            return True
        if not ignorable(character):
            continue
        between = 0 < index < len(text) - 1 and all(
            ord(text[side]) in _DEVANAGARI for side in (index - 1, index + 1)
        )
        if not (character in _JOINERS and between):
            return True
    return False


def _joins(character: str) -> bool:
    """A combining mark or an ignorable character belongs to the character before it."""
    return unicodedata.category(character)[0] == "M" or ignorable(character)


def find_claims(fields: Mapping[str, str | None]) -> list[BannedClaim]:
    found = []
    for field, text in fields.items():
        if not text:
            continue
        folded, spans = fold(text)
        padded = f" {folded} "
        for phrase, rule in PHRASES.items():
            wanted = fold(phrase)[0]
            at = padded.find(f" {wanted} ") if wanted else -1
            if at < 0:
                continue
            start, end = spans[at][0], spans[at + len(wanted) - 1][1]
            found.append(BannedClaim(field, text[start:end], start, end, rule, VERSION))
    return found


class BannedClaimsError(ValidationProblem):  # a VALIDATION_ERROR, as backend LLD 7.3 says
    """422 with `errors[]` code `banned_claim` per hit and `claims[]` giving the span and the rule key."""

    def __init__(self, claims: list[BannedClaim]) -> None:
        super().__init__(
            "Remove the highlighted claims before publishing.",
            [FieldProblem(f"/{claim.field}", "banned_claim", RULE_TEXT[claim.rule]) for claim in claims],
        )
        self.extensions["claims"] = [
            {
                "pointer": f"/{claim.field}",
                "phrase": claim.phrase,
                "start": claim.start,
                "end": claim.end,
                "rule": claim.rule,
                "list_version": claim.version,
            }
            for claim in claims
        ]
