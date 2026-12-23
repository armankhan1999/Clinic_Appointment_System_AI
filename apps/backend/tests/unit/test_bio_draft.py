"""The bio-draft grounding check (E09-S05-AC2): a draft states only the profile's fields."""

import json

import pytest

from clinic.org.domain.bio import MAX_WORDS, BioFacts, bio_grounded, parse_bio

RAO = BioFacts(
    name="Dr. Kavya Rao",
    specialty="Orthopaedics",
    department="Orthopaedics",
    qualifications="MBBS, MS (Ortho)",
    languages=("English", "Kannada"),
    consult_modes=("in person",),
)
HINDI = "डॉ. कव्या राव अस्थि रोग विभाग में MBBS, MS (Ortho) डॉक्टर हैं। वे अंग्रेज़ी और कन्नड़ बोलती हैं।"


def answer(en: str, hi: str = HINDI) -> str:
    return json.dumps({"en": en, "hi": hi}, ensure_ascii=False)


def test_a_draft_of_the_fields_alone_is_grounded() -> None:
    draft = answer(
        "Dr. Kavya Rao is an orthopaedics doctor (MBBS, MS (Ortho)). She speaks English and Kannada."
    )
    assert bio_grounded(draft, RAO.evidence())
    assert parse_bio("```json\n" + draft + "\n```") is not None, "a fenced answer is read too"


@pytest.mark.parametrize(
    "english",
    [
        "Dr. Kavya Rao has 15 years of orthopaedic practice.",  # a number the fields do not hold
        "Dr. Kavya Rao (MBBS, MS, FRCS) treats bones.",  # a degree the fields do not hold
        "Dr. Kavya Rao is a renowned orthopaedics doctor.",  # a fame claim
        "Dr. Kavya Rao is the best orthopaedic surgeon in town.",  # a banned claim
        "Dr. Kavya Rao trained at AIIMS.",  # a place the fields do not hold
    ],
)
def test_a_draft_stating_anything_else_is_not(english: str) -> None:
    assert not bio_grounded(answer(english), RAO.evidence())


def test_hindi_claims_and_numbers_fail_too() -> None:
    english = "Dr. Kavya Rao is an orthopaedics doctor."
    assert not bio_grounded(answer(english, "डॉ. कव्या राव को 20 साल का अनुभव है।"), RAO.evidence())


@pytest.mark.parametrize(
    "hindi",
    [
        "डॉ. कव्या राव एक अनुभवी अस्थि रोग डॉक्टर हैं।",  # experienced: its vowel signs are combining marks
        "डॉ. कव्या राव एक प्रसिद्ध डॉक्टर हैं।",  # famous
        "डॉ. कव्या राव सबसे बेहतरीन डॉक्टर हैं।",  # the very best
    ],
)
def test_a_hindi_claim_with_no_number_fails(hindi: str) -> None:
    """Security review: the words are read with their combining marks, as the banned-claims check reads."""
    english = "Dr. Kavya Rao is an orthopaedics doctor."
    assert bio_grounded(answer(english), RAO.evidence()), "the same draft without the claim is grounded"
    assert not bio_grounded(answer(english, hindi), RAO.evidence())


@pytest.mark.parametrize(
    "raw",
    [
        "Dr. Kavya Rao is an orthopaedics doctor.",
        json.dumps({"en": "Only English."}),
        json.dumps(["en", "hi"]),
        json.dumps({"en": "", "hi": HINDI}),
        json.dumps({"en": "word " * (MAX_WORDS + 1), "hi": HINDI}),
    ],
)
def test_an_answer_that_is_not_both_versions_within_the_limit_is_refused(raw: str) -> None:
    assert parse_bio(raw) is None
    assert not bio_grounded(raw, RAO.evidence())


def test_the_prompt_holds_the_fields_only() -> None:
    assert json.loads(RAO.prompt()) == {
        "name": "Dr. Kavya Rao",
        "specialty": "Orthopaedics",
        "department": "Orthopaedics",
        "qualifications": "MBBS, MS (Ortho)",
        "languages": ["English", "Kannada"],
        "consultation": ["in person"],
    }
