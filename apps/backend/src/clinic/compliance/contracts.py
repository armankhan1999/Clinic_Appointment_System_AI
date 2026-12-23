"""What other contexts may ask of compliance (backend LLD 6.1 contracts).

`Compliance.checklist_items` gives the go-live items compliance owns, for the tenant in the session's context:
the onboarding checklist (E05-S01) and the branch go-live gate (E05-S03) refuse activation while one is
`blocked` (E02-S01-AC3).
"""

from dataclasses import dataclass
from typing import Final, Literal

from sqlalchemy.ext.asyncio import AsyncSession

from clinic.compliance.app.privacy_contacts import missing_contacts

PRIVACY_CONTACTS: Final = "privacy_contacts"


@dataclass(frozen=True, slots=True)
class ChecklistItem:
    item_code: str
    status: Literal["done", "blocked"]
    detail: str


class Compliance:
    async def checklist_items(self, session: AsyncSession) -> tuple[ChecklistItem, ...]:
        missing = await missing_contacts(session)
        if missing:
            return (ChecklistItem(PRIVACY_CONTACTS, "blocked", "Privacy contacts missing"),)
        return (ChecklistItem(PRIVACY_CONTACTS, "done", "Privacy contacts set"),)
