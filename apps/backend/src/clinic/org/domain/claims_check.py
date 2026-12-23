"""Banned claims in doctor profile text (E09-S06-T01; NMC advertising rules).

Every free-text field is matched on whole phrases in English, Devanagari Hindi and romanised Hindi. Text and
phrases are folded the same way first (security review): NFKC, so compatibility forms such as full-width
letters match their plain ones; invisible format characters (Unicode category Cf: zero-width joiner and
non-joiner, soft hyphen) removed, never turned into spaces, so they cannot split a word; case folded;
apostrophes dropped; other punctuation, symbols and spacing one space. ZWJ and ZWNJ only shape how Hindi is
drawn, so a phrase written with or without them is the same phrase. A hit names the field, the phrase as
written in the field (its span), the rule key the editor explains, and the list version.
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
_SEPARATORS: Final = ("P", "S", "Z", "C")  # punctuation, symbols, separators, controls; Cf is removed first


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
        group = "".join(c for c in text[index:end] if unicodedata.category(c) != "Cf")
        for character in unicodedata.normalize("NFKC", group).casefold():
            category = unicodedata.category(character)
            if category == "Cf" or character in _APOSTROPHES:
                continue
            if category.startswith(_SEPARATORS):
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


def _joins(character: str) -> bool:
    """A combining mark or a format character belongs to the character before it."""
    category = unicodedata.category(character)
    return category[0] == "M" or category == "Cf"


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
