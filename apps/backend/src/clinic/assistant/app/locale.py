"""The patient's language and script, per message and for the conversation (E10-S05-AC1; E10-S06-AC1, AC4;
backend LLD 9.7 output guard step 5).

Deterministic and local: no model call. The script of a message's words decides first. Where two languages
share a script, short function words decide: English or Hindi in Latin letters, Hindi or Marathi in Devanagari
(Marathi also by the letter ळ, which Hindi does not use). Locales are BCP 47 tags: `en`, `hi`, `hi-Latn`
(Hindi in Latin letters), `mr`, `ta`, `te`, `bn`, `kn`, `gu`; scripts of languages the product does not offer
are recognised so that the patient can be told which languages there are, and `und` stands for any other.

A conversation keeps its language until the patient clearly writes in another: two or more words in another
script, or two more function words of another language than of the current one. "ok", "2", a doctor's name or
"हाँ" never switch it. Keeping the result on the account holder is the caller's (the graph's) job.
"""

import unicodedata
from collections import Counter
from collections.abc import Sequence
from dataclasses import dataclass
from typing import Final

# Unicode blocks of the Indian scripts, by their ISO 15924 code, and the language each one is read as.
_BLOCKS: Final = (
    (0x0900, 0x097F, "Deva"),
    (0x0980, 0x09FF, "Beng"),
    (0x0A00, 0x0A7F, "Guru"),
    (0x0A80, 0x0AFF, "Gujr"),
    (0x0B00, 0x0B7F, "Orya"),
    (0x0B80, 0x0BFF, "Taml"),
    (0x0C00, 0x0C7F, "Telu"),
    (0x0C80, 0x0CFF, "Knda"),
    (0x0D00, 0x0D7F, "Mlym"),
    (0xA8E0, 0xA8FF, "Deva"),
)
_SCRIPT_LANGUAGE: Final = {
    "Beng": "bn",
    "Guru": "pa",
    "Gujr": "gu",
    "Orya": "or",
    "Taml": "ta",
    "Telu": "te",
    "Knda": "kn",
    "Mlym": "ml",
    "Zyyy": "und",
}
LOCALE_SCRIPTS: Final = {
    "en": "Latn",
    "hi-Latn": "Latn",
    "hi": "Deva",
    "mr": "Deva",
    "bn": "Beng",
    "gu": "Gujr",
    "kn": "Knda",
    "ta": "Taml",
    "te": "Telu",
}
_JOINERS: Final = frozenset("\u200c\u200d")  # ZWNJ and ZWJ shape Indian letters inside a word
_DECISIVE: Final = 2

# Function words, chosen because they are frequent and rarely belong to the other language of the same script.
# Words both use in romanised chat ("to", "is", "me", "do", "the", "main", "hi", "ok") are in neither list.
_ENGLISH: Final = frozenset(
    [
        "a",
        "an",
        "and",
        "are",
        "am",
        "at",
        "be",
        "can",
        "cannot",
        "could",
        "for",
        "from",
        "have",
        "has",
        "i",
        "in",
        "it",
        "my",
        "of",
        "on",
        "our",
        "please",
        "read",
        "reply",
        "shall",
        "should",
        "thank",
        "thanks",
        "that",
        "this",
        "tomorrow",
        "today",
        "want",
        "was",
        "we",
        "were",
        "what",
        "when",
        "where",
        "which",
        "will",
        "with",
        "would",
        "you",
        "your",
        "need",
        "there",
        "their",
        "booking",
        "cancel",
        "reschedule",
    ]
)
_HINDI_LATIN: Final = frozenset(
    [
        "hai",
        "hain",
        "ho",
        "hoga",
        "hogi",
        "hona",
        "tha",
        "thi",
        "nahi",
        "nahin",
        "nhi",
        "mujhe",
        "mujhko",
        "mera",
        "meri",
        "mere",
        "aap",
        "aapka",
        "aapki",
        "aapke",
        "kya",
        "kab",
        "kaise",
        "kyun",
        "kyon",
        "kahan",
        "kaun",
        "kal",
        "aaj",
        "parso",
        "abhi",
        "ko",
        "se",
        "ka",
        "ki",
        "ke",
        "mein",
        "chahiye",
        "chahte",
        "chahti",
        "karna",
        "karo",
        "kariye",
        "kijiye",
        "karwana",
        "kar",
        "karke",
        "baje",
        "aur",
        "bhi",
        "lekin",
        "wala",
        "wali",
        "acha",
        "accha",
        "achha",
        "theek",
        "thik",
        "haan",
        "ji",
        "dikhana",
        "milna",
        "batao",
        "bataiye",
        "bataye",
        "sahab",
        "samay",
        "subah",
        "shaam",
        "dopahar",
        "raat",
        "bimar",
        "dard",
        "dawai",
        "namaste",
        "dhanyavad",
        "shukriya",
        "bahut",
    ]
)
_HINDI: Final = frozenset(
    [
        "है",
        "हैं",
        "हो",
        "होगा",
        "होगी",
        "था",
        "थी",
        "थे",
        "नहीं",
        "मुझे",
        "मुझको",
        "मेरा",
        "मेरी",
        "मेरे",
        "आप",
        "आपका",
        "आपकी",
        "आपके",
        "क्या",
        "कब",
        "कैसे",
        "क्यों",
        "कहाँ",
        "कहां",
        "कौन",
        "कल",
        "परसों",
        "अभी",
        "को",
        "से",
        "का",
        "की",
        "के",
        "में",
        "चाहिए",
        "चाहते",
        "चाहती",
        "करना",
        "करें",
        "कीजिए",
        "करवाना",
        "कर",
        "बजे",
        "और",
        "भी",
        "लेकिन",
        "वाला",
        "वाली",
        "ठीक",
        "हाँ",
        "हां",
        "जी",
        "दिखाना",
        "मिलना",
        "बताइए",
        "बताओ",
        "सुबह",
        "शाम",
        "दोपहर",
        "रात",
        "बीमार",
        "दवा",
        "मैं",
        "हम",
        "हमें",
        "यह",
        "वह",
        "लिए",
    ]
)
_MARATHI: Final = frozenset(
    [
        "आहे",
        "आहेत",
        "आहात",
        "आहोत",
        "नाही",
        "नाहीत",
        "मला",
        "मी",
        "तुम्ही",
        "तुमचा",
        "तुमची",
        "तुमचे",
        "माझा",
        "माझी",
        "माझे",
        "आम्ही",
        "आम्हाला",
        "काय",
        "कसे",
        "कधी",
        "कुठे",
        "उद्या",
        "पाहिजे",
        "हवा",
        "हवी",
        "हवे",
        "करायचे",
        "करायची",
        "करायचा",
        "आणि",
        "पण",
        "होते",
        "होती",
        "झाले",
        "झाला",
        "झाली",
        "इथे",
        "तिथे",
        "साठी",
        "लवकर",
        "सांगा",
        "द्या",
        "घ्या",
        "करा",
        "मिळेल",
        "मुलगी",
        "मुलगा",
    ]
)
_MARATHI_LETTER: Final = "ळ"


def _script(character: str) -> str | None:
    """The script of a letter or mark, or None for anything that does not make words."""
    if not unicodedata.category(character).startswith(("L", "M")):
        return None
    point = ord(character)
    for low, high, script in _BLOCKS:
        if low <= point <= high:
            return script
    return "Latn" if point < 0x0250 else "Zyyy"


def _words(text: str) -> list[tuple[str, str]]:
    """(word, script) pairs; a word takes the script of its first letter, marks and joiners stay inside."""
    words: list[tuple[str, str]] = []
    current: list[str] = []
    script: str | None = None
    for character in unicodedata.normalize("NFC", text):
        found = _script(character)
        if found is not None or (character in _JOINERS and current):
            if not current:
                script = found
            current.append(character)
            continue
        if current and script is not None:
            words.append(("".join(current).casefold(), script))
        current, script = [], None
    if current and script is not None:
        words.append(("".join(current).casefold(), script))
    return words


@dataclass(frozen=True, slots=True)
class Detected:
    """What one text says about its language: `locale` is None for a text without words (digits, emoji)."""

    locale: str | None
    script: str | None
    words: int  # words in `script`
    margin: int  # how many more function words of `locale` than of the other language of its script


def detect(text: str) -> Detected:
    words = _words(text)
    if not words:
        return Detected(None, None, 0, 0)
    counts = Counter(script for _, script in words)
    # The most words wins; on a tie another script beats Latin letters, which every keyboard also offers.
    script = max(counts, key=lambda name: (counts[name], name != "Latn"))
    own = [word for word, found in words if found == script]
    if script == "Latn":
        hindi = sum(word in _HINDI_LATIN for word in own)
        english = sum(word in _ENGLISH for word in own)
        return Detected("hi-Latn" if hindi > english else "en", script, len(own), abs(hindi - english))
    if script == "Deva":
        marathi = sum(word in _MARATHI or _MARATHI_LETTER in word for word in own)
        hindi = sum(word in _HINDI for word in own)
        return Detected("mr" if marathi > hindi else "hi", script, len(own), abs(marathi - hindi))
    return Detected(_SCRIPT_LANGUAGE.get(script, "und"), script, len(own), len(own))


def script_of(locale: str) -> str:
    try:
        return LOCALE_SCRIPTS[locale]
    except KeyError:
        raise ValueError(f"unknown conversation locale {locale!r}") from None


def _switches(current: str, found: Detected) -> bool:
    if found.locale is None or found.locale == current:
        return False
    if found.script != script_of(current) and found.script != "Latn":
        return found.words >= _DECISIVE  # writing in another script is itself the evidence
    return found.margin >= _DECISIVE  # Latin letters are on every keyboard: only the words count


@dataclass(frozen=True, slots=True)
class LanguageChoice:
    locale: str  # reply in this, and keep it for the conversation
    switched: bool  # differs from the conversation's language (the hospital's default for a new one)
    offer: tuple[str, ...]  # the enabled languages to offer: the patient wrote in one the hospital has not


def chat_default(default: str, enabled: Sequence[str]) -> str:
    """The hospital's default language for chat replies: only a language the assistant has turned on, so a
    regional default set for the patient app never makes the model reply in an uncertified language."""
    return default if default.split("-")[0] in enabled else "en"


def reply_language(current: str | None, text: str, *, enabled: Sequence[str], default: str) -> LanguageChoice:
    """The language of the reply to `text`. `enabled` and `default` are the hospital's language codes (`hi`
    covers Hindi in either script)."""
    found = detect(text)
    if current is None:
        chosen = found.locale or default
    else:
        chosen = found.locale if found.locale is not None and _switches(current, found) else current
    if chosen.split("-")[0] not in enabled:
        return LanguageChoice(default, default != (current or default), tuple(enabled))
    return LanguageChoice(chosen, chosen != (current or default), ())


_NAMES: Final = {
    "en": "English",
    "hi": "Hindi in Devanagari script",
    "hi-Latn": "Hindi written in Latin letters, as the patient writes it",
    "mr": "Marathi in Devanagari script",
    "bn": "Bengali in Bengali script",
    "gu": "Gujarati in Gujarati script",
    "kn": "Kannada in Kannada script",
    "ta": "Tamil in Tamil script",
    "te": "Telugu in Telugu script",
}


def reply_instruction(locale: str, *, strict: bool = False) -> str:
    """The language line of the system prompt; `strict` for output guard step 5's one second try."""
    name = _NAMES.get(locale, "English")
    if strict:
        return (
            f"Your previous reply was not in the patient's language. Write the whole reply in {name} only. "
            "Keep names of people and places, times, dates and numbers exactly as they are."
        )
    return f"Reply in {name}."


def script_checked(locale: str, reply: str) -> bool:
    """`reply_matches` for a conversation locale this module knows; any other passes unchecked."""
    return locale not in LOCALE_SCRIPTS or reply_matches(locale, reply)


def reply_matches(locale: str, reply: str) -> bool:
    """Output guard step 5: the reply is written in the conversation's script, and where two languages share
    it, its function words are not decisively the other one's. Names, times and numbers may stay as they
    are."""
    expected = script_of(locale)
    found = detect(reply)
    if found.locale is None:
        return True
    if found.script != expected:
        return False
    return found.margin == 0 or found.locale == locale
