"""E10-S06-AC1 and AC4: regional languages, Marathi told apart from Hindi in Devanagari, and the reply for a
language the hospital has not enabled."""

import pytest

from clinic.assistant.app.locale import chat_default, detect, reply_language, reply_matches

WITH_MARATHI = ("en", "hi", "mr")


@pytest.mark.parametrize(
    ("message", "locale"),
    [
        ("मला उद्या डॉक्टरांची भेट हवी आहे", "mr"),
        ("माझी मुलगी आजारी आहे, सकाळी वेळ मिळेल का?", "mr"),
        ("मुझे कल डॉक्टर से मिलना है", "hi"),
        ("मेरी बेटी बीमार है, सुबह का समय मिलेगा?", "hi"),
        ("আমি কাল ডাক্তার দেখাতে চাই", "bn"),
        ("நாளை மருத்துவரைப் பார்க்க வேண்டும்", "ta"),
        ("నాకు రేపు డాక్టర్ అపాయింట్\u200cమెంట్ కావాలి", "te"),  # noqa: RUF001  # Telugu text under test
        ("ನನಗೆ ನಾಳೆ ವೈದ್ಯರ ಭೇಟಿ ಬೇಕು", "kn"),
        ("મારે કાલે ડૉક્ટરને મળવું છે", "gu"),
    ],
)
def test_regional_languages_are_recognised_by_script_and_marathi_by_its_words(
    message: str, locale: str
) -> None:
    assert detect(message).locale == locale


def test_an_enabled_regional_language_is_the_reply_language() -> None:
    """AC1: a Hospital-plan tenant with Marathi on gets Marathi replies, kept for the conversation."""
    decided = reply_language(None, "मला उद्या डॉक्टरांची भेट हवी आहे", enabled=WITH_MARATHI, default="en")
    assert (decided.locale, decided.offer) == ("mr", ())
    kept = reply_language("mr", "हो", enabled=WITH_MARATHI, default="en")
    assert (kept.locale, kept.switched) == ("mr", False)
    neutral = reply_language("mr", "डॉक्टर", enabled=WITH_MARATHI, default="en")
    assert neutral.locale == "mr"


@pytest.mark.parametrize(
    ("message", "enabled", "default"),
    [
        ("மருத்துவரைப் பார்க்க வேண்டும்", ("en", "hi"), "en"),
        ("मला उद्या डॉक्टरांची भेट हवी आहे", ("en", "hi"), "hi"),
        ("আমি কাল ডাক্তার দেখাতে চাই", ("en", "hi", "mr"), "en"),
    ],
)
def test_a_language_the_hospital_has_not_enabled_gets_the_default_and_the_offer(
    message: str, enabled: tuple[str, ...], default: str
) -> None:
    """AC4: the reply is in the tenant's default language and offers the enabled languages."""
    decided = reply_language("en", message, enabled=enabled, default=default)
    assert (decided.locale, decided.offer) == (default, enabled)


def test_a_marathi_reply_is_checked_against_hindi_in_the_same_script() -> None:
    assert reply_matches("mr", "उद्या सकाळी दहा वाजता डॉ. मेहता उपलब्ध आहेत.")
    assert not reply_matches("mr", "कल सुबह दस बजे डॉ. मेहता उपलब्ध हैं।")
    assert reply_matches("ta", "நாளை காலை மருத்துவர் இருக்கிறார்")
    assert not reply_matches("ta", "The doctor is available tomorrow")


@pytest.mark.parametrize(
    ("default", "enabled", "chat"),
    [
        ("hi", ("en", "hi"), "hi"),
        ("mr", ("en", "hi"), "en"),  # a Marathi default for the patient app; chat has not turned Marathi on
        ("mr", WITH_MARATHI, "mr"),
    ],
)
def test_the_chat_default_is_one_of_the_assistants_languages(
    default: str, enabled: tuple[str, ...], chat: str
) -> None:
    assert chat_default(default, enabled) == chat
