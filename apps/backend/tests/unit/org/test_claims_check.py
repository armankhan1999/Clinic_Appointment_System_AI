"""E09-S06-AC1: banned claims are found on whole words in English, Devanagari Hindi and romanised Hindi,
with the field, the phrase as written, the rule and the list version."""

import pytest

from clinic.org.domain.banned_phrases import VERSION
from clinic.org.domain.claims_check import BannedClaimsError, find_claims, hidden_characters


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


ZWJ, ZWNJ, SOFT_HYPHEN = "\N{ZERO WIDTH JOINER}", "\N{ZERO WIDTH NON-JOINER}", "\N{SOFT HYPHEN}"
VIRAMA = "\N{DEVANAGARI SIGN VIRAMA}"
CGJ, VS16 = "\N{COMBINING GRAPHEME JOINER}", "\N{VARIATION SELECTOR-16}"
HANGUL_FILLER = "\N{HALFWIDTH HANGUL FILLER}"  # NFKC turns it into U+1160, another filler


def full_width(text: str) -> str:
    """The compatibility form a filter that skips NFKC would not recognise (U+FF42 for b)."""
    return "".join(chr(ord(c) + 0xFEE0) if "!" <= c <= "~" else c for c in text)


@pytest.mark.parametrize(
    ("text", "phrase"),
    [
        (f"the be{ZWJ}st cardi{SOFT_HYPHEN}ologist", f"be{ZWJ}st cardi{SOFT_HYPHEN}ologist"),
        (f"guaran{ZWNJ}teed cure", f"guaran{ZWNJ}teed cure"),
        (full_width("best cardiologist") + " in town", full_width("best cardiologist")),
        (f"शहर के सर्व{ZWNJ}श्रेष्ठ डॉक्टर", f"सर्व{ZWNJ}श्रेष्ठ"),
    ],
)
def test_invisible_format_characters_and_compatibility_forms_do_not_hide_a_claim(
    text: str, phrase: str
) -> None:
    """Security review: a zero-width joiner, a soft hyphen or full-width letters inside a phrase still match,
    and the span covers the phrase as the editor wrote it."""
    [claim] = find_claims({"bio": text})
    assert claim.phrase == phrase
    assert text[claim.start : claim.end] == phrase


@pytest.mark.parametrize(
    ("text", "phrase"),
    [
        (f"the be{CGJ}st cardiologist in Pune", f"be{CGJ}st cardiologist"),
        (f"a guaran{VS16}teed cure", f"guaran{VS16}teed cure"),
        (f"the bes{HANGUL_FILLER}t cardiologist", f"bes{HANGUL_FILLER}t cardiologist"),
        (f"शहर के सर्व{CGJ}श्रेष्ठ डॉक्टर", f"सर्व{CGJ}श्रेष्ठ"),
    ],
)
def test_other_default_ignorable_characters_do_not_hide_a_claim(text: str, phrase: str) -> None:
    """Security review: the combining grapheme joiner (U+034F), a variation selector (U+FE0F) and a Hangul
    filler draw nothing and are not category Cf, so they are removed by the Default_Ignorable list."""
    [claim] = find_claims({"bio": text})
    assert claim.phrase == phrase
    assert text[claim.start : claim.end] == phrase


def test_hindi_written_with_an_explicit_half_form_still_matches() -> None:
    """ZWJ after a virama asks for the half form; Hindi uses it legitimately and the phrase is the same."""
    written = f"पक{VIRAMA}{ZWJ}का इलाज"
    text = f"घुटने का {written}"
    [claim] = find_claims({"bio": text})
    assert claim.rule == "guarantee"
    assert text[claim.start : claim.end] == written


@pytest.mark.parametrize(
    ("text", "hidden"),
    [
        ("best\N{HANGUL FILLER}cardiologist", True),
        ("best\N{HALFWIDTH HANGUL FILLER}cardiologist", True),
        ("be\N{COMBINING GRAPHEME JOINER}st", True),
        ("guaran\N{VARIATION SELECTOR-16}teed", True),
        ("\N{ZERO WIDTH NO-BREAK SPACE}Dr. Rao", True),
        ("be\N{ZERO WIDTH JOINER}st", True),
        ("पक्\N{ZERO WIDTH JOINER}", True),
        ("पक्\N{ZERO WIDTH JOINER}का इलाज", False),
        ("सर्व\N{ZERO WIDTH NON-JOINER}श्रेष्ठ", False),
        ("MBBS, MS (Orthopaedics)", False),
        ("best\x01cardiologist", True),
        ("be\x7fst cardiologist", True),
        ("best\x85cardiologist", True),
        ("best\tcardiologist", True),
        ("Dr. Rao\U000f0000", True),
    ],
)
def test_hidden_characters_are_found_except_hindi_joiners(text: str, hidden: bool) -> None:
    """Security review: refused at input; ZWJ and ZWNJ are kept only between two Devanagari characters, and
    every control (U+0001, U+007F, U+0085, a tab), surrogate, private-use or unassigned code point too."""
    assert hidden_characters(text) is hidden


@pytest.mark.parametrize(
    ("text", "hidden"),
    [
        ("Consultant surgeon.\n\tSees adults.", False),
        ("Consultant surgeon.\r\nSees adults.", True),
        ("Consultant\x01 surgeon.\nSees adults.", True),
        ("Consultant\x85surgeon.", True),
    ],
)
def test_a_text_over_several_lines_keeps_only_its_tabs_and_newlines(text: str, hidden: bool) -> None:
    assert hidden_characters(text, multiline=True) is hidden


@pytest.mark.parametrize(
    ("text", "phrase"),
    [
        ("the be\x01st cardiologist", "be\x01st cardiologist"),
        ("the best cardio\x7flogist", "best cardio\x7flogist"),
        ("the best\x85cardiologist", "best\x85cardiologist"),
    ],
)
def test_a_control_character_neither_hides_a_claim_nor_splits_a_word(text: str, phrase: str) -> None:
    """Security review: U+0001 and U+007F are removed, never turned into a space that would split "best" or
    "cardiologist"; U+0085 (next line) is whitespace, so it separates two words like a space."""
    [claim] = find_claims({"bio": text})
    assert claim.phrase == phrase
    assert text[claim.start : claim.end] == phrase
