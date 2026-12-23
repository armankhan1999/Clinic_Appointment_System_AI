"""What other contexts may ask the patients context (backend LLD 6.9)."""

from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from typing import Final
from uuid import UUID

from sqlalchemy import and_, or_, select
from sqlalchemy.ext.asyncio import AsyncSession

from clinic.patients.infra.models import AccountHolder, FamilyLink


@dataclass(frozen=True, slots=True)
class ReminderRecipient:
    account_holder_id: UUID
    telegram_user_id: int | None
    # The holder's own person: the message says "your appointment" instead of naming them.
    is_self: bool


@dataclass(frozen=True, slots=True)
class Recipients:
    """Per person: whether they are on any family (an unlinked Phase 1 record is not), and who gets their
    reminders."""

    linked: frozenset[UUID]
    by_person: Mapping[UUID, tuple[ReminderRecipient, ...]]

    def of(self, person_id: UUID) -> tuple[ReminderRecipient, ...]:
        return self.by_person.get(person_id, ())


# A link a claim ended (patients/app/claims.py): a removal leaves `can_book` as it was.
CLAIM_ENDED: Final = and_(
    FamilyLink.status == "revoked", FamilyLink.can_book.is_(False), FamilyLink.receives_reminders.is_(True)
)


async def reminder_recipients(session: AsyncSession, person_ids: Sequence[UUID]) -> Recipients:
    """The holder of each active link with `receives_reminders`, if that holder is active (E06-S05-AC1, AC2).

    A dependant is never a recipient through their own record: only a claim (E06-S06) makes them the holder
    of their own person. A claim revokes the caregiver's link with `can_book` false, keeping
    `receives_reminders` only when the claimant allows the caregiver a copy.
    """
    if not person_ids:
        return Recipients(frozenset(), {})
    rows = (
        await session.execute(
            select(
                FamilyLink.patient_id,
                FamilyLink.relationship,
                FamilyLink.receives_reminders,
                AccountHolder.id,
                AccountHolder.status,
                AccountHolder.telegram_user_id,
            )
            .join(AccountHolder, AccountHolder.id == FamilyLink.account_holder_id)
            .where(FamilyLink.patient_id.in_(person_ids), or_(FamilyLink.status == "active", CLAIM_ENDED))
            .order_by(FamilyLink.patient_id, FamilyLink.relationship != "self", AccountHolder.id)
        )
    ).all()
    by_person: dict[UUID, list[ReminderRecipient]] = {}
    for row in rows:
        if row.receives_reminders and row.status == "active":
            by_person.setdefault(row.patient_id, []).append(
                ReminderRecipient(row.id, row.telegram_user_id, row.relationship == "self")
            )
    return Recipients(
        frozenset(row.patient_id for row in rows),
        {person: tuple(recipients) for person, recipients in by_person.items()},
    )


async def linked(session: AsyncSession, account_holder_id: UUID, person_id: UUID) -> bool:
    """Whether the holder's link to the person is still active, read at the moment a notice about the person
    goes out (security checklist 4): a link can end while the notice waits for quiet hours."""
    found = await session.scalar(
        select(FamilyLink.id).where(
            FamilyLink.account_holder_id == account_holder_id,
            FamilyLink.patient_id == person_id,
            FamilyLink.status == "active",
        )
    )
    return found is not None
