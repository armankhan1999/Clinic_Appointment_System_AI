"""Account holders: the numbers that book (E06-S01, P8-S03; backend LLD 6.9 `Registry`; data LLD 3.5).

A number is stored sealed under the tenant's data key and found by its blind index, never in plain text
(E06-S01-AC4). Every query runs in the caller's tenant transaction.
"""

import uuid
from typing import Final
from uuid import UUID

from sqlalchemy import func, select, update
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.ext.asyncio import AsyncSession

from clinic.db.models import Patient
from clinic.identity.app.patient_ports import HolderRef, HolderSummary
from clinic.identity.domain.patient_otp import last4
from clinic.patients.infra.models import AccountHolder, FamilyLink
from clinic.shared.crypto import Field, TenantKeys
from clinic.shared.tenancy import current_tenant

# The record group of every holder until chains share records by legal entity (E01-S07, R3).
DEFAULT_RECORD_GROUP: Final = "default"
HOLDER_PHONE: Final = Field("account_holders", "phone_ct")


class Registry:
    """Implements identity's `AccountHolders` port."""

    async def find_by_phone(self, session: AsyncSession, keys: TenantKeys, e164: str) -> HolderRef | None:
        row = (
            await session.execute(
                select(AccountHolder.id, AccountHolder.status, AccountHolder.preferred_locale).where(
                    AccountHolder.record_group == DEFAULT_RECORD_GROUP,
                    AccountHolder.phone_bidx.in_(keys.blind_index_candidates("phone", e164)),
                )
            )
        ).first()
        if row is None:
            return None
        return HolderRef(row.id, row.status == "active", row.preferred_locale)

    async def register_verified_phone(self, session: AsyncSession, keys: TenantKeys, e164: str) -> HolderRef:
        """Two first sign-ins of one number at once meet at `ux_account_holders_tenant_phone`: one inserts,
        the other finds that row. A holder indexed under an older key version is found first, so a key
        rotation never makes a second holder of one number."""
        holder = await self.find_by_phone(session, keys, e164)
        if holder is None:
            await self._add(session, keys, e164)
            holder = await self.find_by_phone(session, keys, e164)
        if holder is None:  # the insert or the row it met is in this transaction's snapshot
            raise RuntimeError("the account holder of a proven number is missing")
        await session.execute(
            update(AccountHolder)
            .where(AccountHolder.id == holder.holder_id, AccountHolder.phone_verified_at.is_(None))
            .values(phone_verified_at=func.now())
        )
        return holder

    async def _add(self, session: AsyncSession, keys: TenantKeys, e164: str) -> None:
        holder_id = uuid.uuid7()
        sealed = keys.seal(HOLDER_PHONE, holder_id, e164)
        index = keys.blind_index("phone", e164)
        await session.execute(
            insert(AccountHolder)
            .values(
                id=holder_id,
                phone_ct=sealed.ciphertext,
                phone_bidx=index.value,
                phone_last4=last4(e164),
                phone_verified_at=func.now(),
                enc_key_version=sealed.key_version,
                bidx_key_version=index.key_version,
                preferred_locale=current_tenant().locale,
                record_group=DEFAULT_RECORD_GROUP,
            )
            .on_conflict_do_nothing(
                index_elements=["tenant_id", "record_group", "phone_bidx"],
                index_where=AccountHolder.phone_bidx.is_not(None),
            )
        )

    async def summary(self, session: AsyncSession, holder_id: UUID) -> HolderSummary:
        holder = (
            await session.execute(
                select(AccountHolder.phone_last4, AccountHolder.preferred_locale).where(
                    AccountHolder.id == holder_id
                )
            )
        ).one()
        names = (
            await session.scalars(
                select(Patient.full_name)
                .join(FamilyLink, FamilyLink.patient_id == Patient.id)
                .where(
                    FamilyLink.account_holder_id == holder_id,
                    FamilyLink.status == "active",
                    Patient.deleted_at.is_(None),
                )
                .order_by(FamilyLink.relationship != "self", Patient.full_name)
            )
        ).all()
        return HolderSummary(holder.phone_last4, holder.preferred_locale, tuple(n for n in names if n))
