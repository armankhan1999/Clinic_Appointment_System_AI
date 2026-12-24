"""Phase 1's own patient lookups by number, through the blind index (E06-S01-T03; data LLD 4.4, 5.6).

Phase 1 code registers a patient with the number in `patients.phone`. During the dual-write window it also
seals the number onto the row with its blind index, so the desk's family search (E06-S09) finds a person
registered after `backfill_account_holders` ran, and finds its rows by the index as well as by the plaintext
column, which contract 0027 drops (E06-S01-T08 then removes the plaintext half).

Without a wrapping key (LOCAL_KMS_KEY unset) no field can be sealed: the index is off, Phase 1 keeps its
plaintext lookups, and the process says so once at start. A record never drops its plaintext number unless
the sealed copy is on it: `kept` refuses a row that would hold neither. That refusal would tell that another
record group holds the number, so with the index off a tenant of several record groups registers nobody by
number (`refuse_unsealed`), whoever holds it.
"""

from collections.abc import Collection
from typing import Final
from uuid import UUID

import structlog
from sqlalchemy import ColumnElement, and_, or_, select
from sqlalchemy.ext.asyncio import AsyncSession

from clinic.db.models import Patient
from clinic.patients.app.chain_record import several_record_groups
from clinic.patients.app.family import PERSON_PHONE
from clinic.shared.crypto import Crypto, TenantKeys
from clinic.shared.tenancy import current_tenant

log = structlog.get_logger(__name__)

_DOMAIN: Final = "phone"
NOT_STORED: Final = "This number cannot be registered here right now. Please try again later."


class PhoneNotStored(Exception):  # noqa: N818  # names the refusal, as the shared errors do
    """The number can be kept neither in plain text nor sealed. Its message names no other record."""


class PhoneIndex:
    def __init__(self, crypto: Crypto | None) -> None:
        self._crypto = crypto if crypto is not None and crypto.configured else None
        if self._crypto is None:
            log.warning("phone_index_off", reason="no wrapping key: Phase 1 lookups stay on plaintext")

    @property
    def sealing(self) -> bool:
        """Whether numbers can be sealed: a key service is configured."""
        return self._crypto is not None

    async def keys(self) -> TenantKeys | None:
        """The tenant's keys, or None while the index is off."""
        return None if self._crypto is None else await self._crypto.keys(current_tenant())

    @staticmethod
    def matches(
        keys: TenantKeys | None, e164: str, groups: Collection[str] | None = None
    ) -> ColumnElement[bool]:
        """Rows with the number. With `groups`, only rows of those record groups (E01-S07-AC5): the caller
        passes the groups its reach covers, so another legal entity's record is never found."""
        found: ColumnElement[bool] = Patient.phone == e164
        if keys is not None:
            found = or_(found, Patient.phone_bidx.in_(keys.blind_index_candidates(_DOMAIN, e164)))
        return found if groups is None else and_(found, Patient.record_group.in_(groups))

    @staticmethod
    async def refuse_unsealed(session: AsyncSession, keys: TenantKeys | None) -> None:
        """Raises PhoneNotStored, for any number, when the index is off and the tenant has several record
        groups: otherwise a number another group holds in plain text would be refused and a fresh one taken,
        and the answer would tell them apart (security review, deferred finding b)."""
        if keys is None and await several_record_groups(session):
            log.warning("phone_not_stored", reason="no key service for several record groups")
            raise PhoneNotStored(NOT_STORED)

    @staticmethod
    async def plaintext_free(session: AsyncSession, e164: str, other_than: UUID | None = None) -> bool:
        """Whether `patients.phone` may hold `e164`: its unique index covers the whole tenant, every record
        group and erased rows too, until the contract revision drops the column. A caller that finds it
        taken stores the sealed copy alone, so the answer never shows that another branch has the number."""
        held = select(Patient.id).where(Patient.phone == e164)
        if other_than is not None:
            held = held.where(Patient.id != other_than)
        return await session.scalar(held.limit(1)) is None

    @staticmethod
    def seal(keys: TenantKeys | None, patient: Patient, e164: str | None = None) -> bool:
        """Seals `e164`, else `patient.phone`, onto the row (its id must be set); answers whether the row
        holds a sealed copy now. A value that is not E.164 stays unsealed and is counted by the backfill as
        unreadable."""
        if patient.phone_ct is not None:
            return True
        number = e164 or patient.phone
        if keys is None or number is None:
            return False
        try:
            index = keys.blind_index(_DOMAIN, number)
        except ValueError:
            log.warning("phone_not_indexed", reason="not an E.164 number")
            return False
        sealed = keys.seal(PERSON_PHONE, patient.id, number)
        patient.phone_ct, patient.phone_bidx, patient.phone_last4 = (
            sealed.ciphertext,
            index.value,
            number[-4:],
        )
        patient.enc_key_version, patient.bidx_key_version = sealed.key_version, index.key_version
        return True

    @staticmethod
    def kept(keys: TenantKeys | None, patient: Patient, e164: str) -> None:
        """Seals `e164` onto the row and raises PhoneNotStored when the row would then hold the number
        neither in plain text nor sealed: a number another record holds in plain text, with the index off."""
        if not PhoneIndex.seal(keys, patient, e164) and patient.phone is None:
            log.warning("phone_not_stored", reason="neither plaintext nor a sealed copy")
            raise PhoneNotStored(NOT_STORED)

    @staticmethod
    def shown(keys: TenantKeys | None, patient: Patient) -> str | None:
        """The number staff see: the plaintext column, else the sealed copy, so a record holding its number
        sealed only (another group has it in plain text) answers exactly as any other."""
        if patient.phone is not None or patient.phone_ct is None or keys is None:
            return patient.phone
        return keys.open_text(PERSON_PHONE, patient.id, patient.phone_ct)
