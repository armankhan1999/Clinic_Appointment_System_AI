"""Approved clinic information (FR-14, E5-S1, IMP-02), read per question so admin edits apply at once."""

from dataclasses import dataclass

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from clinic.db.models import ClinicInfo
from clinic.shared.db import tenant_session


@dataclass(frozen=True)
class FaqEntry:
    topic: str
    answer: str


def normalise_name(text: str) -> str:
    """How a patient's word is matched to a topic or alias; two names equal here are the same name."""
    return " ".join(text.casefold().replace("_", " ").replace("-", " ").split())


class FaqService:
    def __init__(self, session_factory: async_sessionmaker[AsyncSession]) -> None:
        self._session_factory = session_factory

    async def _entries(self) -> list[ClinicInfo]:
        async with tenant_session(self._session_factory) as session:
            # Only approved answers are served; a new or changed one waits for a second person (E10-S12-AC4).
            approved = select(ClinicInfo).where(ClinicInfo.status == "approved").order_by(ClinicInfo.topic)
            return list((await session.scalars(approved)).all())

    async def find(self, topic: str) -> FaqEntry | None:
        """Exact topic or alias match only (E5-S1-AC1); no fuzzy guessing (E5-S1-AC2)."""
        wanted = normalise_name(topic)
        for entry in await self._entries():
            names = {normalise_name(entry.topic), *(normalise_name(alias) for alias in entry.aliases)}
            if wanted in names:
                return FaqEntry(entry.topic, entry.answer)
        return None

    async def topics(self) -> list[str]:
        return [entry.topic for entry in await self._entries()]
