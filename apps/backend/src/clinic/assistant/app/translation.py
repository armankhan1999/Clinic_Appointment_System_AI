"""Machine drafts of a hospital's fixed texts in another language (E10-S05-T03, E10-S05-AC3; backend LLD 9.3).

The draft is only ever a draft: `platform.app.texts` stores it as `machine_draft`, and patients get it only
after a staff member approves it (CTL-49). Its input is the hospital's own English text, never a patient's
words (CTL-46). The grounding check refuses a draft whose placeholders, numbers or times differ from the
English text, so a translation can never change a phone number or a time.
"""

from __future__ import annotations

import re
import unicodedata
from collections import Counter
from collections.abc import Sequence
from typing import Final

from clinic.assistant.contracts import AiTask, AiTaskInput, AiTasks
from clinic.assistant.prompts.registry import load_prompt
from clinic.platform.app.texts import placeholders

PROMPT_KEY: Final = "translation_draft"
PROMPT_VERSION: Final = 1
_PLACEHOLDER = re.compile(r"\{[a-z_]+\}")  # as platform.app.texts.placeholders reads them
_NUMBER = re.compile(r"\d+(?:[:.]\d+)*")  # 108, 10:30 or 4.5; grouping commas are dropped first
# The language and script each target is drafted in; only the hospital's enabled languages are asked for.
TARGETS: Final = {
    "hi": "Hindi, in Devanagari script",
    "mr": "Marathi, in Devanagari script",
    "bn": "Bengali, in Bengali script",
    "gu": "Gujarati, in Gujarati script",
    "kn": "Kannada, in Kannada script",
    "ml": "Malayalam, in Malayalam script",
    "or": "Odia, in Odia script",
    "pa": "Punjabi, in Gurmukhi script",
    "ta": "Tamil, in Tamil script",
    "te": "Telugu, in Telugu script",
}


def _numbers(text: str) -> Counter[str]:
    """The numbers of a text in ASCII digits: a draft may write ४ for 4, never another number."""
    plain = "".join(
        str(unicodedata.digit(c)) if c.isdigit() else c for c in _PLACEHOLDER.sub(" ", text)
    ).replace(",", "")
    return Counter(_NUMBER.findall(plain))


def same_facts(draft: str, evidence: Sequence[str]) -> bool:
    """Grounding for a translation: the draft keeps the English text's placeholders, numbers and times."""
    if len(evidence) != 1:
        return False
    [english] = evidence
    return placeholders(draft) == placeholders(english) and _numbers(draft) == _numbers(english)


def translation_draft_task() -> AiTask:
    return AiTask(
        name="translation_draft",
        purpose="translation",
        route="summary",
        system=load_prompt(PROMPT_KEY, PROMPT_VERSION).render(),
        patient_text=False,
        grounding=same_facts,
    )


async def draft_translation(tasks: AiTasks, english: str, locale: str) -> str | None:
    """A draft in `locale`, or None: the screen then says "Translation unavailable" and staff write it."""
    target = TARGETS.get(locale)
    if target is None:
        raise ValueError(f"no machine drafts for {locale!r}")
    result = await tasks.run(
        translation_draft_task(),
        AiTaskInput(text=f"Target language: {target}\n\nEnglish message:\n{english}", evidence=(english,)),
    )
    return result.text if result.ok else None
