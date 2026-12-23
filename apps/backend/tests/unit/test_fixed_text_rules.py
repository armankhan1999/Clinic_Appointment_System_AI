"""Rules every wording of a fixed text keeps (E10-S05-T02): no hidden characters, the numbers it names."""

import pytest

from clinic.platform.domain.texts import has_hidden_characters, names_numbers


@pytest.mark.parametrize(
    ("text", "hidden"),
    [
        ("Call {number} now.\nOr 108.", False),
        ("क्षमा करें", False),
        ("ক্‍ষ", False),  # Bengali with a zero-width joiner, which shapes the conjunct
        ("Call\u200b108", True),  # zero-width space
        ("Call\u2060108", True),  # word joiner
        ("Call\u3164108", True),  # Hangul filler, looks like a space
        ("Call\u202e801", True),  # right-to-left override
        ("Call\x07108", True),  # a control character
    ],
)
def test_invisible_and_filler_characters_are_found(text: str, hidden: bool) -> None:
    assert has_hidden_characters(text) is hidden


@pytest.mark.parametrize(
    ("text", "named"),
    [
        ("Call {number}, 108 or 112.", True),
        ("अभी {number}, १०८ या ११२ पर कॉल करें।", True),
        ("Call 1080 or 112.", False),
        ("Call 108.", False),
        ("Call {number} or 108 112", True),
    ],
)
def test_the_emergency_numbers_must_each_be_named(text: str, named: bool) -> None:
    assert names_numbers(text, ("108", "112")) is named
