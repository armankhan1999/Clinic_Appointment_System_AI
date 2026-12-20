"""The assistant's settings rules (E10-S12-AC1, AC2; E10-S06): defaults, emergency phrases and number,
languages and handoff hours. Pure functions, no database."""

import unicodedata
from datetime import UTC, datetime, time

import pytest

from clinic.assistant.domain.settings import (
    DEFAULT_SETTINGS,
    AssistantSettings,
    HandoffHours,
    added_regional,
    checked_emergency_number,
    checked_handoff_hours,
    checked_languages,
    checked_phrases,
    matches_emergency,
    require_number_to_enable,
    section_doc,
    section_of,
)
from clinic.shared.errors import ValidationProblem


def _pointers(problem: ValidationProblem) -> list[tuple[str, str]]:
    return [(error["pointer"], error["code"]) for error in problem.extensions["errors"]]


def test_a_new_tenant_gets_english_and_hindi_ist_office_hours_and_the_assistant_off() -> None:
    """E10-S12-AC1: the defaults when settings_doc has no assistant section."""
    settings = section_of({"schema_version": 1})
    assert settings == DEFAULT_SETTINGS
    assert settings.enabled is False
    assert settings.languages == ("en", "hi")
    hours = settings.handoff_hours
    assert (hours.time_zone, hours.start, hours.end) == ("Asia/Kolkata", time(9), time(18))
    assert hours.days == ("mon", "tue", "wed", "thu", "fri", "sat")


def test_a_stored_section_is_read_back_and_keys_it_lacks_keep_their_default() -> None:
    stored = AssistantSettings(
        enabled=True,
        languages=("en", "hi", "mr"),
        handoff_hours=HandoffHours("Asia/Kolkata", ("mon", "tue"), time(8, 30), time(20)),
    )
    assert section_of({"assistant": section_doc(stored)}) == stored
    assert section_of({"assistant": {"enabled": True}}) == AssistantSettings(
        True, DEFAULT_SETTINGS.languages, DEFAULT_SETTINGS.handoff_hours
    )


def test_keys_another_feature_adds_to_the_section_are_kept_when_it_is_read() -> None:
    assert section_of({"assistant": {"opening_disclosure": "on", "enabled": False}}) == DEFAULT_SETTINGS


@pytest.mark.parametrize("phrase", ["saans nahi aa rahi", "साँस नहीं आ रही"])
def test_a_new_phrase_matches_as_a_whole_phrase_in_its_own_script(phrase: str) -> None:
    """E10-S12-AC2: matched as a whole phrase in any script, also when typed with other code points."""
    phrases = checked_phrases(["chest pain", phrase])
    decomposed = unicodedata.normalize("NFD", f"Help, {phrase.upper()}!!")
    assert matches_emergency(decomposed, phrases)
    assert matches_emergency(f"mujhe {phrase} kal se", phrases)
    assert not matches_emergency(phrase.replace(" ", ""), phrases)
    assert not matches_emergency(phrase.split()[0], phrases)


def test_phrases_are_normalised_and_duplicates_dropped_in_their_order() -> None:
    phrases = checked_phrases(
        ["  Chest   pain ", "chest pain", "CHEST-PAIN", "Can't breathe", "...", "stroke"]
    )
    assert phrases == ("Chest pain", "Can't breathe", "stroke")
    nfd = unicodedata.normalize("NFD", "साँस नहीं आ रही")
    assert checked_phrases([nfd]) == (unicodedata.normalize("NFC", nfd),)


@pytest.mark.parametrize("phrases", [[], ["", "   "], ["!!!", "---"]])
def test_the_phrase_list_can_never_be_emptied(phrases: list[str]) -> None:
    """E10-S12-AC2 and CTL-47: without a phrase no message would ever be recognised as an emergency."""
    with pytest.raises(ValidationProblem) as caught:
        checked_phrases(phrases)
    assert _pointers(caught.value) == [("/emergency_phrases", "required")]


@pytest.mark.parametrize(
    ("typed", "stored"),
    [
        ("112", "112"),
        ("108", "108"),
        ("+91 80 4567-8900", "+918045678900"),
        ("(080) 45678900", "08045678900"),
    ],
)
def test_an_emergency_number_is_stored_as_digits(typed: str, stored: str) -> None:
    assert checked_emergency_number(typed) == stored


@pytest.mark.parametrize("typed", ["", "12", "call 112", "+", "1" * 16, "+91+80"])
def test_a_number_that_cannot_be_dialled_is_refused(typed: str) -> None:
    with pytest.raises(ValidationProblem) as caught:
        checked_emergency_number(typed)
    assert _pointers(caught.value) == [("/emergency_number", "invalid")]


@pytest.mark.parametrize("number", ["", "   "])
def test_the_assistant_cannot_be_enabled_without_an_emergency_number(number: str) -> None:
    """E10-S12-AC1: 422 VALIDATION_ERROR naming the field."""
    with pytest.raises(ValidationProblem) as caught:
        require_number_to_enable(True, number)
    assert _pointers(caught.value) == [("/enabled", "emergency_number_required")]
    require_number_to_enable(False, number)
    require_number_to_enable(True, "112")


def test_languages_keep_english_as_the_stand_in_and_name_each_language_once() -> None:
    assert checked_languages(["en", "hi", "mr"]) == ("en", "hi", "mr")
    with pytest.raises(ValidationProblem) as caught:
        checked_languages(["hi", "mr"])
    assert _pointers(caught.value) == [("/languages", "english_required")]
    with pytest.raises(ValidationProblem) as caught:
        checked_languages(["en", "hi", "hi"])
    assert _pointers(caught.value) == [("/languages", "duplicate")]
    with pytest.raises(ValidationProblem) as caught:
        checked_languages(["en", "fr"])
    assert _pointers(caught.value) == [("/languages/1", "unsupported")]


def test_only_regional_languages_that_are_new_need_the_plan_and_a_passed_evaluation() -> None:
    assert added_regional(("en", "hi"), ("en", "hi", "mr", "ta")) == ("mr", "ta")
    assert added_regional(("en", "hi", "mr"), ("en", "mr")) == ()
    assert added_regional(("en",), ("en", "hi")) == ()


def test_handoff_hours_must_be_a_real_window_in_a_real_zone() -> None:
    hours = checked_handoff_hours("Asia/Kolkata", ["mon", "sat"], time(9), time(18))
    assert hours == HandoffHours("Asia/Kolkata", ("mon", "sat"), time(9), time(18))
    for zone, days, start, end, pointer in [
        ("Mars/Olympus", ["mon"], time(9), time(18), "/handoff_hours/time_zone"),
        ("Asia/Kolkata", [], time(9), time(18), "/handoff_hours/days"),
        ("Asia/Kolkata", ["mon", "mon"], time(9), time(18), "/handoff_hours/days"),
        ("Asia/Kolkata", ["mon"], time(18), time(9), "/handoff_hours/end"),
        ("Asia/Kolkata", ["mon"], time(9), time(9), "/handoff_hours/end"),
    ]:
        with pytest.raises(ValidationProblem) as caught:
            checked_handoff_hours(zone, days, start, end)
        assert [p for p, _ in _pointers(caught.value)] == [pointer]


@pytest.mark.parametrize(
    ("utc", "open_"),
    [
        (datetime(2026, 12, 21, 3, 30, tzinfo=UTC), True),  # Monday 09:00 IST, start inclusive
        (datetime(2026, 12, 21, 12, 29, tzinfo=UTC), True),  # Monday 17:59 IST
        (datetime(2026, 12, 21, 12, 30, tzinfo=UTC), False),  # Monday 18:00 IST, end exclusive
        (datetime(2026, 12, 26, 6, 0, tzinfo=UTC), True),  # Saturday 11:30 IST
        (datetime(2026, 12, 27, 6, 0, tzinfo=UTC), False),  # Sunday
        (datetime(2026, 12, 20, 22, 0, tzinfo=UTC), False),  # Monday 03:30 IST
    ],
)
def test_handoff_hours_are_judged_on_the_hospitals_clock(utc: datetime, open_: bool) -> None:
    assert DEFAULT_SETTINGS.handoff_hours.is_open(utc) is open_


def test_a_naive_time_is_refused_rather_than_guessed() -> None:
    with pytest.raises(ValueError, match="aware"):
        DEFAULT_SETTINGS.handoff_hours.is_open(datetime(2026, 12, 21, 10, 0))  # noqa: DTZ001  # the case under test
