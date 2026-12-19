"""A labelled set of synthetic Indian messages for the redaction gate (P6-S03-AC2; NFR-PRIV-6).

Every identifier is generated at run time from a fixed seed, so the set is the same on every run and no
identifier is stored in the repository. Messages are in English, Hindi and romanised Hindi; some carry
several identifiers, and some carry none but hold booking text (dates, times, fees, token numbers) that
must stay.
"""

import hashlib
import string
from collections.abc import Callable, Sequence
from dataclasses import dataclass
from typing import Final

from clinic.assistant.guards.redaction import IdentifierPattern

SEED: Final = 20261220
UHID_PATTERN: Final = IdentifierPattern("UHID", r"\bAPL\d{8}\b", ("uhid", "hospital id"))

# Verhoeff tables (the checksum UIDAI uses for Aadhaar numbers).
_D: Final = (
    (0, 1, 2, 3, 4, 5, 6, 7, 8, 9), (1, 2, 3, 4, 0, 6, 7, 8, 9, 5), (2, 3, 4, 0, 1, 7, 8, 9, 5, 6),
    (3, 4, 0, 1, 2, 8, 9, 5, 6, 7), (4, 0, 1, 2, 3, 9, 5, 6, 7, 8), (5, 9, 8, 7, 6, 0, 4, 3, 2, 1),
    (6, 5, 9, 8, 7, 1, 0, 4, 3, 2), (7, 6, 5, 9, 8, 2, 1, 0, 4, 3), (8, 7, 6, 5, 9, 3, 2, 1, 0, 4),
    (9, 8, 7, 6, 5, 4, 3, 2, 1, 0),
)  # fmt: skip
_P: Final = (
    (0, 1, 2, 3, 4, 5, 6, 7, 8, 9), (1, 5, 7, 6, 2, 8, 3, 0, 9, 4), (5, 8, 0, 3, 7, 9, 6, 1, 4, 2),
    (8, 9, 1, 6, 0, 4, 3, 5, 2, 7), (9, 4, 5, 3, 1, 2, 6, 8, 7, 0), (4, 2, 8, 6, 5, 7, 3, 9, 0, 1),
    (2, 7, 9, 3, 8, 0, 6, 4, 1, 5), (7, 0, 4, 6, 9, 1, 3, 2, 5, 8),
)  # fmt: skip
_INV: Final = (0, 4, 3, 2, 1, 5, 6, 7, 8, 9)


class Seeded:
    """A repeatable stream of choices: SHA-256 of the seed and a counter. Test data only, never secrets."""

    def __init__(self, seed: int) -> None:
        self._seed = seed
        self._count = 0

    def _next(self) -> int:
        self._count += 1
        digest = hashlib.sha256(f"{self._seed}:{self._count}".encode()).digest()
        return int.from_bytes(digest[:8], "big")

    def randrange(self, start: int, stop: int | None = None) -> int:
        low, high = (0, start) if stop is None else (start, stop)
        return low + self._next() % (high - low)

    def random(self) -> float:
        return self._next() / 2**64

    def choice[T](self, items: Sequence[T]) -> T:
        return items[self.randrange(len(items))]

    def sample[T](self, items: Sequence[T], k: int) -> list[T]:
        pool = list(items)
        return [pool.pop(self.randrange(len(pool))) for _ in range(k)]


@dataclass(frozen=True, slots=True)
class Span:
    entity: str
    start: int
    end: int


@dataclass(frozen=True, slots=True)
class Message:
    text: str
    spans: tuple[Span, ...]
    language: str


def _verhoeff_digit(digits: str) -> str:
    check = 0
    for i, digit in enumerate(reversed(digits)):
        check = _D[check][_P[(i + 1) % 8][int(digit)]]
    return str(_INV[check])


def _digits(rng: Seeded, n: int) -> str:
    return "".join(rng.choice(string.digits) for _ in range(n))


def _letters(rng: Seeded, n: int, alphabet: str = string.ascii_uppercase) -> str:
    return "".join(rng.choice(alphabet) for _ in range(n))


def aadhaar(rng: Seeded) -> str:
    body = rng.choice("23456789") + _digits(rng, 10)
    number = body + _verhoeff_digit(body)
    sep = rng.choice([" ", "-", ""])
    return sep.join((number[:4], number[4:8], number[8:]))


def pan(rng: Seeded) -> str:
    return _letters(rng, 3) + rng.choice("PCHFAT") + _letters(rng, 1) + _digits(rng, 4) + _letters(rng, 1)


def voter(rng: Seeded) -> str:
    return _letters(rng, 1) + rng.choice("ABCDGHJKMNPRSY") + _letters(rng, 1) + _digits(rng, 7)


def phone(rng: Seeded) -> str:
    number = rng.choice("6789") + _digits(rng, 9)
    style = rng.randrange(5)
    if style == 0:
        return number
    if style == 1:
        return f"+91 {number[:5]} {number[5:]}"
    if style == 2:
        return f"+91{number}"
    if style == 3:
        return f"{number[:5]} {number[5:]}"
    return f"0{number}"


_FIRST: Final = ("asha", "ravi", "priya", "arjun", "meena", "suresh", "kavya", "imran", "neha", "vikram")
_LAST: Final = ("verma", "iyer", "khan", "reddy", "nair", "gupta", "das", "patel", "singh", "rao")


def email(rng: Seeded) -> str:
    local = f"{rng.choice(_FIRST)}{rng.choice(['.', '_', ''])}{rng.choice(_LAST)}{rng.randrange(1, 99)}"
    return f"{local}@{rng.choice(['gmail.com', 'yahoo.co.in', 'rediffmail.com', 'outlook.com'])}"


def abha_number(rng: Seeded) -> str:
    digits = _digits(rng, 14)
    if rng.random() < 0.7:
        return f"{digits[:2]}-{digits[2:6]}-{digits[6:10]}-{digits[10:]}"
    return digits


def abha_address(rng: Seeded) -> str:
    local = f"{rng.choice(_FIRST)}{rng.choice(['.', '_', ''])}{rng.choice(_LAST)}{rng.randrange(1, 9999)}"
    return f"{local}@{rng.choice(['abdm', 'abdm', 'sbx'])}"


def uhid(rng: Seeded) -> str:
    return "APL" + _digits(rng, 8)


_MONTH_NAMES: Final = ("January", "March", "June", "August", "October", "December", "Feb", "Sept")


def dob(rng: Seeded) -> str:
    day, month, year = rng.randrange(1, 29), rng.randrange(1, 13), rng.randrange(1940, 2020)
    style = rng.randrange(3)
    if style == 0:
        return f"{day:02d}/{month:02d}/{year}"
    if style == 1:
        return f"{day:02d}-{month:02d}-{year}"
    return f"{day} {rng.choice(_MONTH_NAMES)} {year}"


def passport(rng: Seeded) -> str:
    return _letters(rng, 1) + rng.choice("123456789") + _digits(rng, 5) + rng.choice("123456789")


def gstin(rng: Seeded) -> str:
    state = f"{rng.randrange(1, 37):02d}"
    return (
        state + pan(rng) + rng.choice("123456789") + "Z" + rng.choice(string.ascii_uppercase + string.digits)
    )


GENERATORS: Final[dict[str, Callable[[Seeded], str]]] = {
    "IN_AADHAAR": aadhaar,
    "IN_PAN": pan,
    "IN_VOTER": voter,
    "PHONE_NUMBER": phone,
    "EMAIL_ADDRESS": email,
    "ABHA_NUMBER": abha_number,
    "ABHA_ADDRESS": abha_address,
    "UHID": uhid,
    "DOB": dob,
    "IN_PASSPORT": passport,
    "IN_GSTIN": gstin,
}

# One identifier per template; {} marks where it goes.
TEMPLATES: Final[dict[str, dict[str, tuple[str, ...]]]] = {
    "en": {
        "IN_AADHAAR": ("My Aadhaar number is {}", "aadhaar {} please update", "Here is my aadhar: {}."),
        "IN_PAN": ("My PAN is {} for the bill", "PAN card number {}", "Please put PAN {} on the invoice"),
        "IN_VOTER": ("My voter id is {}", "voter card {} attached", "EPIC number {}"),
        "PHONE_NUMBER": ("Call me on {}", "My mobile number is {}.", "please whatsapp {} tomorrow"),
        "EMAIL_ADDRESS": ("Send the report to {}", "my email is {}", "mail me at {} please"),
        "ABHA_NUMBER": ("My ABHA is {}", "ABHA number {} for the visit", "my health id is {}"),
        "ABHA_ADDRESS": ("my ABHA address is {}", "link {} to my file", "abha id {}"),
        "UHID": ("UHID {} for my father", "patient UHID is {}", "hospital id {}, check the bill"),
        "DOB": ("I was born on {}", "DOB {}", "date of birth is {}"),
        "IN_PASSPORT": ("passport number {} for the visa letter", "my passport is {}"),
        "IN_GSTIN": ("company GSTIN {} on the invoice", "GST number {}"),
    },
    "hi": {
        "IN_AADHAAR": ("मेरा आधार नंबर {} है", "आधार {} अपडेट करें"),
        "IN_PAN": ("मेरा PAN {} है", "पैन कार्ड PAN {} बिल पर लिखें"),
        "IN_VOTER": ("मेरा voter id {} है", "वोटर कार्ड voter {}"),
        "PHONE_NUMBER": ("मेरा मोबाइल नंबर {} है", "इस नंबर पर फोन करें {}"),
        "EMAIL_ADDRESS": ("मेरा ईमेल {} है", "रिपोर्ट {} पर भेजें"),
        "ABHA_NUMBER": ("मेरा आभा नंबर ABHA {} है", "ABHA नंबर {}"),
        "ABHA_ADDRESS": ("मेरा ABHA पता {} है", "आभा abha {} जोड़ दें"),
        "UHID": ("मरीज का UHID {} है", "पिताजी का UHID {}"),
        "DOB": ("मेरी जन्म तिथि {} है", "जन्म {}"),
        "IN_PASSPORT": ("मेरा passport {} है",),
        "IN_GSTIN": ("कंपनी का GSTIN {} है",),
    },
    "hi-Latn": {
        "IN_AADHAAR": ("mera aadhaar {} hai", "aadhar number {} update kar do"),
        "IN_PAN": ("PAN card {} hai", "mera pan {} bill pe daal do"),
        "IN_VOTER": ("voter id {} hai", "mera voter card {} hai"),
        "PHONE_NUMBER": ("mera number {} hai, call karo", "is mobile pe phone karna {}"),
        "EMAIL_ADDRESS": ("mail kar do {} pe", "mera email {} hai"),
        "ABHA_NUMBER": ("abha number {} hai", "mera ABHA {} hai"),
        "ABHA_ADDRESS": ("meri abha id {} hai", "abha address {} link kar do"),
        "UHID": ("papa ka UHID {} hai", "uhid {} check karo"),
        "DOB": ("mera janm {} ko hua", "dob {} hai"),
        "IN_PASSPORT": ("passport number {} hai",),
        "IN_GSTIN": ("GST number {} hai",),
    },
}

# Booking text with dates, times, money and counts that must not be redacted.
NEGATIVES: Final = (
    ("en", "I want to book with Dr Sharma tomorrow at 10:30"),
    ("en", "Can I come on 12 January 2027 instead?"),
    ("en", "Please reschedule my appointment to 15/01/2027"),
    ("en", "Is the consultation fee 500 rupees?"),
    ("en", "My token number is 45 and I am in room 302"),
    ("en", "The bill was Rs 1500, can I pay online?"),
    ("en", "What time does the OPD open on Monday?"),
    ("en", "Cancel the 3 pm slot on 2027-02-11 please"),
    ("en", "I need 2 slots for my parents next week"),
    ("en", "Is cardiology available on 05-03-2027?"),
    ("en", "Our pin code is 560001, do you deliver medicines?"),
    ("en", "Appointment reference 4821, can you confirm?"),
    ("hi", "मुझे कल सुबह 10 बजे का अपॉइंटमेंट चाहिए"),
    ("hi", "फीस कितनी है? 500 रुपये?"),
    ("hi", "क्या डॉक्टर सोमवार को 4 बजे मिलेंगे"),
    ("hi", "मेरा अपॉइंटमेंट 15/01/2027 को है, बदल दीजिए"),
    ("hi-Latn", "kal 11 baje ka slot milega kya"),
    ("hi-Latn", "fees kitni hai, 700 ya 800?"),
    ("hi-Latn", "appointment 20 March 2027 ko shift kar do"),
    ("hi-Latn", "OPD ka time kya hai sunday ko"),
)


def build_corpus(*, per_template: int = 7) -> list[Message]:
    """500+ messages: each template filled `per_template` times, pairs of identifiers, and negatives."""
    rng = Seeded(SEED)
    messages: list[Message] = []
    for language, by_entity in TEMPLATES.items():
        for entity, templates in by_entity.items():
            for template in templates:
                for _ in range(per_template):
                    messages.append(_fill(language, [(template, entity, GENERATORS[entity](rng))]))
    for language, by_entity in TEMPLATES.items():
        entities = list(by_entity)
        for _ in range(30):
            first, second = rng.sample(entities, 2)
            parts = [
                (rng.choice(by_entity[first]), first, GENERATORS[first](rng)),
                (rng.choice(by_entity[second]), second, GENERATORS[second](rng)),
            ]
            messages.append(_fill(language, parts))
    messages += [Message(text, (), language) for language, text in NEGATIVES for _ in range(3)]
    return messages


def _fill(language: str, parts: list[tuple[str, str, str]]) -> Message:
    text = ""
    spans: list[Span] = []
    for template, entity, value in parts:
        if text:
            text += ". "
        before, after = template.split("{}")
        start = len(text) + len(before)
        text += before + value + after
        spans.append(Span(entity, start, start + len(value)))
    return Message(text, tuple(spans), language)
