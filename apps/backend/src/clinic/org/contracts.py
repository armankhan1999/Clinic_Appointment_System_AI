"""What other contexts may use of the organisation (backend LLD 6.1, 6.9)."""

from dataclasses import dataclass
from datetime import date, datetime
from typing import Literal, Protocol
from uuid import UUID
from zoneinfo import ZoneInfo

from sqlalchemy.ext.asyncio import AsyncSession

type VisitType = Literal["new", "follow_up", "teleconsult", "procedure"]
VISIT_TYPES: tuple[VisitType, ...] = ("new", "follow_up", "teleconsult", "procedure")


@dataclass(frozen=True, slots=True)
class FeeQuery:
    """One visit to price. `zone` is the branch's clock: fee dates are calendar dates there (E09-S02-AC1)."""

    doctor_id: UUID
    branch_id: UUID
    department_id: UUID | None
    visit_type: VisitType
    visit_at: datetime
    zone: ZoneInfo
    person_id: UUID | None = None  # for the free follow-up rule; None quotes the listed fee


@dataclass(frozen=True, slots=True)
class FeeQuote:
    """The price of a visit and the fee version it came from, so a payment and a quote reconcile (AC5)."""

    fee_schedule_id: UUID
    fee_paise: int  # what the visit costs: 0 for a follow-up inside the free window
    listed_paise: int  # the version's amount
    currency: str
    tax_rate_bp: int
    effective_from: date
    follow_up_free: bool
    source: str  # local, or his when the HIS masters prices


class Fees(Protocol):
    """The one source of a visit's price (ADR-215: prices only from SQL, never from a model)."""

    async def fee_for(self, session: AsyncSession, query: FeeQuery) -> FeeQuote | None:
        """The fee version that applies on the visit's date, in the caller's transaction; None when the
        hospital has no price for this visit."""
        ...
