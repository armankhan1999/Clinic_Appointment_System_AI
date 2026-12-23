"""Banned claims in doctor profile text (E09-S06-T01; NMC advertising rules).

Every free-text field is matched on whole phrases after the same `normalise` the emergency filter uses, in
English, Devanagari Hindi and romanised Hindi. A hit names the field, the phrase as written in the field
(its span), the rule key the editor explains, and the list version it was checked against.
"""

import re
from collections.abc import Mapping
from dataclasses import dataclass

from clinic.assistant.guards.emergency import normalise
from clinic.org.domain.banned_phrases import PHRASES, VERSION
from clinic.shared.errors import FieldProblem, ValidationProblem

RULE_TEXT = {
    "superlative": "A profile may not claim to be better than other doctors.",
    "guarantee": "A profile may not promise a cure or a result.",
    "testimonial": "A profile may not quote patients' praise.",
}


@dataclass(frozen=True, slots=True)
class BannedClaim:
    field: str
    phrase: str  # as written in the field
    start: int
    end: int
    rule: str
    version: str


def find_claims(fields: Mapping[str, str | None]) -> list[BannedClaim]:
    found = []
    for field, text in fields.items():
        if not text:
            continue
        padded = f" {normalise(text)} "
        for phrase, rule in PHRASES.items():
            wanted = normalise(phrase)
            if wanted and f" {wanted} " in padded:
                start, end = _span(text, wanted)
                found.append(BannedClaim(field, text[start:end], start, end, rule, VERSION))
    return found


def _span(text: str, wanted: str) -> tuple[int, int]:
    """Where the normalised phrase sits in the original text: its words, separated by anything that
    `normalise` turns into a space or drops."""
    words = [re.escape(word) for word in wanted.split()]
    pattern = r"[\W_']*".join(words)
    match = re.search(rf"(?<!\w){pattern}(?!\w)", text, re.IGNORECASE)
    return (match.start(), match.end()) if match else (0, len(text))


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
