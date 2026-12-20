"""E10-S05-AC1: the reply is in the patient's language and script, kept for the conversation unless the
patient switches; output guard step 5 checks a reply against it (backend LLD 9.7)."""

import pytest

from clinic.assistant.app.locale import detect, reply_language, reply_matches

EN_HI = ("en", "hi")


@pytest.mark.parametrize(
    ("message", "locale"),
    [
        ("I want to book an appointment with a cardiologist tomorrow", "en"),
        ("Can you please cancel my booking for Friday?", "en"),
        ("mujhe kal cardiologist ka appointment chahiye", "hi-Latn"),
        ("Doctor sahab se milna hai, kab free hain?", "hi-Latn"),
        ("मुझे कल हृदय रोग विशेषज्ञ से मिलना है", "hi"),
        ("क्या आज शाम को डॉक्टर उपलब्ध हैं?", "hi"),
        ("मुझे कल appointment चाहिए", "hi"),
    ],
)
def test_each_message_is_read_as_english_romanised_hindi_or_devanagari_hindi(
    message: str, locale: str
) -> None:
    assert detect(message).locale == locale


@pytest.mark.parametrize("message", ["", "   ", "12:30", "👍", "?!"])
def test_a_message_without_words_says_nothing_about_the_language(message: str) -> None:
    assert detect(message).locale is None


@pytest.mark.parametrize(
    ("first", "locale"),
    [
        ("Hello, I need a doctor for my mother", "en"),
        ("namaste, mujhe doctor dikhana hai", "hi-Latn"),
        ("नमस्ते, मुझे डॉक्टर को दिखाना है", "hi"),
    ],
)
def test_the_first_message_sets_the_conversations_language(first: str, locale: str) -> None:
    decided = reply_language(None, first, enabled=EN_HI, default="en")
    assert (decided.locale, decided.switched, decided.offer) == (locale, locale != "en", ())


@pytest.mark.parametrize(
    ("current", "message"),
    [
        ("hi", "ok"),
        ("hi", "2"),
        ("hi", "Dr. Mehta"),
        ("hi-Latn", "ok"),
        ("hi-Latn", "Cardiology"),
        ("en", "haan"),
        ("en", "हाँ"),
        ("hi", "11:30 AM"),
    ],
)
def test_a_short_answer_keeps_the_conversations_language(current: str, message: str) -> None:
    decided = reply_language(current, message, enabled=EN_HI, default="en")
    assert (decided.locale, decided.switched) == (current, False)


@pytest.mark.parametrize(
    ("current", "message", "locale"),
    [
        ("en", "mujhe kal ka appointment chahiye", "hi-Latn"),
        ("en", "मुझे कल का समय चाहिए", "hi"),
        ("hi", "Please reply in English, I cannot read Hindi", "en"),
        ("hi-Latn", "मेरी बेटी के लिए समय चाहिए", "hi"),
        ("hi-Latn", "Thank you, I will come tomorrow", "en"),
    ],
)
def test_the_patient_can_switch_language_or_script(current: str, message: str, locale: str) -> None:
    decided = reply_language(current, message, enabled=EN_HI, default="en")
    assert (decided.locale, decided.switched) == (locale, True)


@pytest.mark.parametrize(
    ("locale", "reply", "matches"),
    [
        ("en", "Dr. Mehta is free tomorrow at 10:30 AM. Shall I book it?", True),
        ("en", "Dr. Mehta kal 10:30 baje free hain. Kya main book kar doon?", False),
        ("hi-Latn", "Dr. Mehta kal 10:30 baje free hain. Kya main book kar doon?", True),
        ("hi-Latn", "डॉ. मेहता कल 10:30 बजे उपलब्ध हैं।", False),
        ("hi", "डॉ. Mehta कल 10:30 बजे उपलब्ध हैं। क्या मैं बुक कर दूँ?", True),
        ("hi", "Dr. Mehta is free tomorrow at 10:30 AM.", False),
        ("hi", "10:30", True),
    ],
)
def test_output_guard_step_5_checks_the_replys_script_and_language(
    locale: str, reply: str, matches: bool
) -> None:
    assert reply_matches(locale, reply) is matches


def test_an_unknown_conversation_locale_is_a_bug_not_a_guess() -> None:
    with pytest.raises(ValueError, match="locale"):
        reply_matches("fr", "Bonjour")
