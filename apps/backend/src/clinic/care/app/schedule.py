"""The hospital's approved medicine phrases for the schedule renderer (E15-S04-T01, D-98).

Approved rows only: a draft or a machine draft is never served, so no machine translation reaches a patient
(E15-S04-AC5). Runs in the caller's unit of work, under the tenant's row-level security.
"""

from collections.abc import Iterable

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from clinic.care.domain.medicine_phrases import ENGLISH, KIND
from clinic.platform.infra.models import TranslationString


async def hospital_phrases(session: AsyncSession, locales: Iterable[str]) -> dict[str, dict[str, str]]:
    """locale -> key -> the hospital's approved phrase, for `locales` and English."""
    wanted = {*locales, ENGLISH}
    rows = await session.execute(
        select(TranslationString.locale, TranslationString.message_key, TranslationString.text_value).where(
            TranslationString.kind == KIND,
            TranslationString.status == "approved",
            TranslationString.locale.in_(wanted),
        )
    )
    phrases: dict[str, dict[str, str]] = {}
    for locale, key, text in rows:
        phrases.setdefault(locale, {})[key] = text
    return phrases
