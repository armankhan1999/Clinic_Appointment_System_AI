"""E09-S06-AC1: banned claims are found on whole words in English, Devanagari Hindi and romanised Hindi,
with the field, the phrase as written, the rule and the list version."""

import pytest

from clinic.org.domain.banned_phrases import VERSION
from clinic.org.domain.claims_check import BannedClaimsError, find_claims


@pytest.mark.parametrize(
    ("text", "phrase", "rule"),
    [
        ("Dr Rao is the best cardiologist in Pune.", "best cardiologist", "superlative"),
        ("Rated No. 1 for knee surgery", "No. 1", "superlative"),
        ("A guaranteed cure for back pain", "guaranteed cure", "guarantee"),
        ("Testimonial: he changed my life", "Testimonial", "testimonial"),
        ("शहर के सर्वश्रेष्ठ हृदय रोग विशेषज्ञ", "सर्वश्रेष्ठ", "superlative"),
        ("घुटने का पक्का इलाज", "पक्का इलाज", "guarantee"),
        ("Pune ke sabse accha doctor", "sabse accha", "superlative"),
        ("100% cure of migraines", "100% cure", "guarantee"),
    ],
)
def test_a_banned_claim_is_found_with_its_span_and_rule(text: str, phrase: str, rule: str) -> None:
    [claim] = find_claims({"bio": text})
    assert (claim.field, claim.phrase, claim.rule, claim.version) == ("bio", phrase, rule, VERSION)
    assert text[claim.start : claim.end] == phrase


def test_plain_facts_pass_and_parts_of_words_do_not_match() -> None:
    facts = {
        "bio": "Consultant orthopaedic surgeon with 12 years of practice; sees adults and children.",
        "qualifications": "MBBS, MS (Orthopaedics), DNB",
        "specialty": "Cardiology",
    }
    assert find_claims(facts) == []
    assert find_claims({"bio": "Nobody 1st"}) == [], "whole words only"


def test_the_refusal_is_a_validation_error_naming_every_field() -> None:
    claims = find_claims({"bio": "The best doctor", "qualifications": "MBBS (testimonials available)"})
    error = BannedClaimsError(claims)
    assert (error.status, error.code) == (422, "VALIDATION_ERROR")
    assert [(e["pointer"], e["code"]) for e in error.extensions["errors"]] == [
        ("/bio", "banned_claim"),
        ("/qualifications", "banned_claim"),
    ]
    assert [c["phrase"] for c in error.extensions["claims"]] == ["best doctor", "testimonials"]
