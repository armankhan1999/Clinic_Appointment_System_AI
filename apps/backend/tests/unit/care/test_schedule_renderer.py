"""The medicine schedule comes from structured fields and approved phrases only (E15-S04-AC1, AC5; D-98)."""

import pytest
import structlog

from clinic.care.domain.medicine_phrases import KEYS, PRODUCT_PHRASES, has_abbreviation, phrase_problem
from clinic.care.domain.schedule_renderer import (
    ScheduleInput,
    UnrenderableLineError,
    parse_dose,
    render_schedule,
)

PARACETAMOL = ScheduleInput("Paracetamol", "500 mg", "1 tablet", "1-0-1", "after_food", 5)

# A hospital's approved Tamil phrases (test fixture; the product ships English and Hindi only).
TAMIL = {
    "ta": {
        "rx.line": "{dose} {frequency}",
        "rx.separator": ", ",
        "rx.dose.tablet.one": "{n} மாத்திரை",
        "rx.dose.tablet.other": "{n} மாத்திரைகள்",
        "rx.frequency.1-0-1": "காலை மற்றும் இரவு",
        "rx.instruction.after_food": "உணவுக்குப் பின்",
        "rx.duration.one": "{n} நாள்",
        "rx.duration.other": "{n} நாட்கள்",
    }
}


def test_english_reads_as_words_with_no_dosing_abbreviation() -> None:
    (line,) = render_schedule([PARACETAMOL], "en", {})
    assert line.medicine == "Paracetamol 500 mg"
    assert line.how_to_take == "1 tablet morning and night, after food, 5 days"
    assert (line.locale, line.fell_back) == ("en", False)


def test_tamil_uses_the_hospitals_approved_phrases() -> None:
    (line,) = render_schedule([PARACETAMOL], "ta", TAMIL)
    assert line.how_to_take == "1 மாத்திரை காலை மற்றும் இரவு, உணவுக்குப் பின், 5 நாட்கள்"
    assert (line.locale, line.fell_back) == ("ta", False)
    assert line.medicine == "Paracetamol 500 mg"  # drug names are never translated


def test_a_missing_tamil_phrase_puts_that_line_wholly_in_english_and_logs_the_key() -> None:
    other = ScheduleInput("Pantoprazole", "40 mg", "1 tablet", "1-0-0", "before_food", None)
    with structlog.testing.capture_logs() as logs:
        first, second = render_schedule([PARACETAMOL, other], "ta", TAMIL)
    assert (first.locale, first.fell_back) == ("ta", False)
    assert second.how_to_take == "1 tablet in the morning, before food"
    assert (second.locale, second.fell_back) == ("en", True)
    assert logs == [
        {
            "event": "rx_phrase_missing",
            "log_level": "warning",
            "locale": "ta",
            "phrase_key": "rx.frequency.1-0-0",
            "reason": "missing",
        }
    ]


def test_hindi_ships_with_the_product() -> None:
    (line,) = render_schedule([PARACETAMOL], "hi", {})
    assert line.how_to_take == "1 गोली सुबह और रात, खाने के बाद, 5 दिन"
    assert (line.locale, line.fell_back) == ("hi", False)


def test_a_hospital_phrase_with_an_abbreviation_is_never_served() -> None:
    hospital = {"en": {"rx.frequency.1-0-1": "BD"}, "ta": {**TAMIL["ta"], "rx.frequency.1-0-1": "1 tab BD"}}
    with structlog.testing.capture_logs() as logs:
        (line,) = render_schedule([PARACETAMOL], "ta", hospital)
    assert line.how_to_take == "1 tablet morning and night, after food, 5 days"
    assert logs[0]["reason"] == "refused"


def test_the_hospitals_own_english_wording_wins_over_the_products() -> None:
    hospital = {"en": {"rx.instruction.after_food": "after a meal"}}
    (line,) = render_schedule([PARACETAMOL], "en", hospital)
    assert line.how_to_take == "1 tablet morning and night, after a meal, 5 days"


def test_amounts_choose_singular_or_plural() -> None:
    lines = render_schedule(
        [
            ScheduleInput("Cetirizine", "10 mg", "½ tab", "0-0-1", None, 1),
            ScheduleInput("Amoxicillin", "500 mg", "2 capsules", "1-1-1", None, 7),
        ],
        "en",
        {},
    )
    assert [line.how_to_take for line in lines] == [
        "½ tablet at night, 1 day",
        "2 capsules morning, afternoon and night, 7 days",
    ]


def test_an_unstructured_dose_is_shown_as_written_in_english_only() -> None:
    item = ScheduleInput("Betamethasone", "0.1%", "apply thinly", "1-0-1", None, None)
    with structlog.testing.capture_logs() as logs:
        (line,) = render_schedule([item], "hi", {})
    assert line.how_to_take == "apply thinly morning and night"
    assert (line.locale, line.fell_back) == ("en", True)
    assert logs[0]["reason"] == "dose_not_structured"


def test_a_code_without_any_english_phrase_stops_the_schedule() -> None:
    item = ScheduleInput("Paracetamol", "500 mg", "1 tablet", "TDS", None, None)
    with pytest.raises(UnrenderableLineError) as caught:
        render_schedule([item], "en", {})
    assert caught.value.key == "rx.frequency.TDS"


@pytest.mark.parametrize(
    ("dose", "expected"),
    [
        ("1 tablet", ("1", "tablet", True)),
        ("0.5 tablet", ("0.5", "tablet", True)),
        ("1/2 tab", ("1/2", "tablet", True)),
        ("1½ tablets", ("1½", "tablet", False)),
        ("5 ml", ("5", "ml", False)),
        ("0 tablet", None),
        ("1/0 tablet", None),
        ("one tablet", None),
        ("1 spoon", None),
    ],
)
def test_parse_dose(dose: str, expected: tuple[str, str, bool] | None) -> None:
    parsed = parse_dose(dose)
    assert (None if parsed is None else (parsed.amount, parsed.unit, parsed.one)) == expected


def test_every_product_phrase_is_complete_and_free_of_abbreviations() -> None:
    for locale, phrases in PRODUCT_PHRASES.items():
        assert set(phrases) == KEYS, locale
        for key, text in phrases.items():
            assert phrase_problem(key, text) is None, (locale, key)


@pytest.mark.parametrize("text", ["1 tab BD", "TDS", "od", "Sos", "1-0-1 p.c. hs"])
def test_abbreviations_are_caught_in_any_case(text: str) -> None:
    assert has_abbreviation(text)


def test_placeholders_must_match_the_english_phrase() -> None:
    assert phrase_problem("rx.dose.tablet.one", "मात्रा") == "placeholders"
    assert phrase_problem("rx.line", "{frequency} {dose}") is None
    assert phrase_problem("rx.unknown", "x") == "unknown_key"
