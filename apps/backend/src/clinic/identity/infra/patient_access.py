"""Ends a patient's access in the caller's transaction (backend LLD 6.9): every open web session and every
code not yet used, of one account holder. Blocking, erasing or any later change that takes a holder out of
use calls it in its own unit of work, so no session outlives the change."""

from uuid import UUID

from sqlalchemy import func, or_, select, update
from sqlalchemy.ext.asyncio import AsyncSession

from clinic.identity.infra.models import OtpChallenge, PatientSession
from clinic.patients.infra.models import AccountHolder


class SqlPatientAccess:
    async def end_holder_access(self, session: AsyncSession, holder_id: UUID) -> int:
        """The number of sessions ended. Codes sent before the holder existed are found by the number."""
        ended = (
            await session.scalars(
                update(PatientSession)
                .where(PatientSession.account_holder_id == holder_id, PatientSession.revoked_at.is_(None))
                .values(revoked_at=func.now())
                .returning(PatientSession.id)
            )
        ).all()
        phone = select(AccountHolder.phone_bidx).where(
            AccountHolder.id == holder_id, AccountHolder.phone_bidx.is_not(None)
        )
        await session.execute(
            update(OtpChallenge)
            .where(
                or_(OtpChallenge.account_holder_id == holder_id, OtpChallenge.destination_bidx.in_(phone)),
                OtpChallenge.consumed_at.is_(None),
            )
            .values(consumed_at=func.now())
        )
        return len(ended)
