"""Rupee text to paise (E01-S05-AC2): whole rupees and up to two decimals, nothing else; spaces pasted around
the amount are forgiven."""

import pytest

from clinic.org.domain.money import MAX_PAISE, paise_of


@pytest.mark.parametrize(
    ("rupees", "paise"),
    [
        ("0", 0),
        ("800", 80_000),
        ("800.5", 80_050),
        ("800.50", 80_050),
        ("1250.05", 125_005),
        ("999999999.99", MAX_PAISE),
        (" 800 ", 80_000),
    ],
)
def test_rupees_become_exact_paise(rupees: str, paise: int) -> None:
    assert paise_of(rupees) == paise


@pytest.mark.parametrize(
    "rupees",
    [
        "",
        "-5",
        "12.345",
        "eight hundred",
        "1,250",
        "08",
        ".5",
        "5.",
        "1e3",
        "१००",
        "1000000000",
    ],
)
def test_anything_else_is_refused(rupees: str) -> None:
    assert paise_of(rupees) is None
