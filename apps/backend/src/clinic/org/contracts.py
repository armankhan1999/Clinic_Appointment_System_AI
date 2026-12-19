"""What other contexts may use of the organisation (backend LLD 6.1, 6.9)."""

from dataclasses import dataclass
from datetime import datetime
from decimal import Decimal
from typing import Protocol
from uuid import UUID

# --- branches (E01-S01, E01-S02) ---


@dataclass(frozen=True, slots=True)
class BranchView:
    id: UUID
    code: str
    name: str
    kind: str
    address: str
    city: str | None
    state_code: str | None
    pincode: str | None
    phone: str
    timezone: str | None
    hfr_id: str | None
    status: str
    went_live_at: datetime | None
    latitude: Decimal | None
    longitude: Decimal | None
    map_url: str | None
    patient_channels_paused: bool
    version: int
    updated_at: datetime


class BranchDirectory(Protocol):
    """Branches of the current tenant, for patients, search, the assistant and messages."""

    async def branch(self, branch_id: UUID) -> BranchView | None:
        """Any branch of the tenant, whatever its status, or None for an id of no branch of the tenant."""
        ...

    async def active(self) -> list[BranchView]:
        """The branches patients may see and book; never one in `setup` or `inactive` (E01-S02-AC1)."""
        ...
