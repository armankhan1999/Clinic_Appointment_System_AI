"""Account holders: the numbers that book (E06-S01, P8-S03; backend LLD 6.9 `Registry`; data LLD 3.5).

A number is stored sealed under the tenant's data key and found by its blind index, never in plain text
(E06-S01-AC4). Every query runs in the caller's tenant transaction.
"""

import uuid
from collections.abc import Sequence
from dataclasses import dataclass
from datetime import date
from typing import Final
from uuid import UUID

from sqlalchemy import exists, func, select, update
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.ext.asyncio import AsyncSession

from clinic.db.models import Patient
from clinic.identity.app.access import HOSPITAL, Place, StaffPrincipal
from clinic.identity.app.patient_ports import HolderRef, HolderSummary
from clinic.identity.app.staff_auth import Client
from clinic.identity.domain.patient_otp import NotAMobileNumberError, last4, mobile_number
from clinic.identity.domain.permissions import Permission
from clinic.patients.app.chain_record import DEFAULT_RECORD_GROUP, record_group_for
from clinic.patients.app.family import HOLDER_PHONE, Member, members_of
from clinic.patients.infra.models import AccountHolder, FamilyLink
from clinic.shared.crypto import Crypto, TenantKeys
from clinic.shared.db.unit_of_work import SessionSource, UnitOfWork
from clinic.shared.errors import FieldProblem, NotFound, ValidationProblem
from clinic.shared.ports import AuditEntry, AuditWriter
from clinic.shared.tenancy import current_tenant

# One number is one family per record group; Phase 1 records that share it are few. The cap keeps a
# mistyped shared number (a hospital's own line, say) from returning a ward.
SEARCH_LIMIT: Final = 20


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


@dataclass(frozen=True, slots=True)
class FoundFamily:
    account_holder_id: UUID
    phone_last4: str
    status: str
    members: tuple[Member, ...]


@dataclass(frozen=True, slots=True)
class FoundPerson:
    """A person whose own record has the number but who is on no family yet (Phase 1 patients)."""

    person_id: UUID
    full_name: str
    date_of_birth: date | None


@dataclass(frozen=True, slots=True)
class SearchResult:
    families: tuple[FoundFamily, ...]
    unlinked: tuple[FoundPerson, ...]
    # The number has a record only in another record group (E01-S07-AC5): nothing of it is returned.
    records_not_shared: bool = False


class PersonDirectory:
    """The desk's search by mobile (E06-S09-AC1): equality on the blind index, never a pattern, so the
    number is never in SQL text, a URL or a log, and the match is one index probe per table."""

    def __init__(self, sessions: SessionSource, crypto: Crypto, audit: AuditWriter) -> None:
        self._sessions = sessions
        self._crypto = crypto
        self._audit = audit

    async def search_by_mobile(
        self, principal: StaffPrincipal, raw: str, client: Client, *, branch_id: UUID | None = None
    ) -> SearchResult:
        """With `branch_id`, only the record group of that branch is searched (E01-S07-AC5); without it, every
        group of the tenant, as before chains."""
        # A desk that covers one branch searches the record group of a branch it reaches (404 outside it);
        # only hospital-wide reach searches every group.
        principal.access.authorize(
            Permission.PATIENTS_SEARCH, HOSPITAL if branch_id is None else Place(branch_id)
        )
        try:
            e164 = mobile_number(raw)
        except NotAMobileNumberError:
            raise ValidationProblem(
                "Enter a 10-digit mobile number.",
                [FieldProblem("/mobile", "invalid_mobile", "Enter a 10-digit mobile number.")],
            ) from None
        ctx = current_tenant()
        keys = await self._crypto.keys(ctx)
        candidates = keys.blind_index_candidates("phone", e164)
        async with UnitOfWork(self._sessions, ctx) as uow:
            session = uow.session
            group: str | None = None
            if branch_id is not None:
                group = await record_group_for(session, branch_id)
                if group is None:
                    raise NotFound()
            holder_query = select(AccountHolder.id, AccountHolder.phone_last4, AccountHolder.status).where(
                AccountHolder.phone_bidx.in_(candidates)
            )
            person_query = select(Patient.id, Patient.full_name, Patient.date_of_birth).where(
                Patient.phone_bidx.in_(candidates), Patient.deleted_at.is_(None)
            )
            if group is not None:
                holder_query = holder_query.where(AccountHolder.record_group == group)
                person_query = person_query.where(Patient.record_group == group)
            holders = (
                await session.execute(holder_query.order_by(AccountHolder.record_group, AccountHolder.id))
            ).all()
            families = tuple(
                [FoundFamily(h.id, h.phone_last4, h.status, await members_of(session, h.id)) for h in holders]
            )
            linked = {m.person_id for f in families for m in f.members}
            own = (
                await session.execute(
                    person_query.order_by(Patient.full_name, Patient.id).limit(SEARCH_LIMIT)
                )
            ).all()
            unlinked = tuple(
                FoundPerson(p.id, p.full_name or "", p.date_of_birth) for p in own if p.id not in linked
            )
            elsewhere = (
                group is not None
                and not families
                and not unlinked
                and await _in_other_group(session, candidates, group)
            )
            self._audit.write(
                session,
                AuditEntry(
                    action="patients.searched",
                    entity_type="person_search",
                    entity_id=ctx.request_id,
                    branch_id=branch_id,
                    args={
                        "by": "mobile",
                        "account_holder_ids": [str(f.account_holder_id) for f in families],
                        "unlinked_person_ids": [str(p.person_id) for p in unlinked],
                        "records_not_shared": elsewhere,
                    },
                    ip=client.ip,
                    user_agent=client.user_agent,
                ),
            )
        return SearchResult(families, unlinked, elsewhere)


async def _in_other_group(session: AsyncSession, candidates: Sequence[bytes], group: str) -> bool:
    """Whether the number has a holder or a person in another record group of this tenant."""
    holder = select(AccountHolder.id).where(
        AccountHolder.phone_bidx.in_(candidates), AccountHolder.record_group != group
    )
    person = select(Patient.id).where(
        Patient.phone_bidx.in_(candidates), Patient.record_group != group, Patient.deleted_at.is_(None)
    )
    return bool(await session.scalar(select(exists(holder) | exists(person))))
