"""What patient codes and sessions need from outside identity (P8-S03; backend LLD 6.9).

`OtpSender` is the channels context's `Outbound.send` with the WhatsApp authentication template first and
the SMS template as fallback (P4-S07). Until that lands the API is wired to `NotConnectedOtpSender`, whose
answer is the designed both-channels-failed state (P8-S03-AC5). `AccountHolders` is the patients context's
registry.
"""

from dataclasses import dataclass
from typing import Protocol
from uuid import UUID

from sqlalchemy.ext.asyncio import AsyncSession

from clinic.identity.domain.patient_otp import OtpChannel, OtpPurpose
from clinic.shared.crypto import TenantKeys


@dataclass(frozen=True, slots=True)
class CodeDelivered:
    channel: OtpChannel


@dataclass(frozen=True, slots=True)
class CodeNotSent:
    """Every channel failed or timed out. `failed` names each provider that was tried, for the
    per-provider count (E06-S08-AC4); `not_connected` when no channel is set up yet."""

    failed: tuple[str, ...]


class OtpSender(Protocol):
    async def send_code(
        self, *, destination: str, code: str, purpose: OtpPurpose, locale: str, first: OtpChannel
    ) -> CodeDelivered | CodeNotSent:
        """Send `code` to the E.164 `destination` of the current tenant's patient on `first`, then on the
        other channel when that fails. Never logs the number or the code."""
        ...


class NotConnectedOtpSender:
    """No channel can carry a code yet; nothing is sent."""

    async def send_code(
        self, *, destination: str, code: str, purpose: OtpPurpose, locale: str, first: OtpChannel
    ) -> CodeDelivered | CodeNotSent:
        return CodeNotSent(failed=("not_connected",))


@dataclass(frozen=True, slots=True)
class HolderRef:
    holder_id: UUID
    active: bool
    locale: str


@dataclass(frozen=True, slots=True)
class HolderSummary:
    """What the session page shows: the last four digits and the names of the linked persons only."""

    phone_last4: str | None
    locale: str
    person_names: tuple[str, ...]


class AccountHolders(Protocol):
    """The patients context's account holders, inside the caller's transaction. `keys` are the tenant's."""

    async def find_by_phone(self, session: AsyncSession, keys: TenantKeys, e164: str) -> HolderRef | None: ...

    async def register_verified_phone(self, session: AsyncSession, keys: TenantKeys, e164: str) -> HolderRef:
        """The holder of a number that was just proven by a code: found, or created with the number sealed."""
        ...

    async def summary(self, session: AsyncSession, holder_id: UUID) -> HolderSummary: ...


class PatientAccess(Protocol):
    async def end_holder_access(self, session: AsyncSession, holder_id: UUID) -> int:
        """In the caller's transaction: end the holder's sessions and every code not yet used."""
        ...
