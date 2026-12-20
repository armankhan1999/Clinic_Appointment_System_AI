"""What other contexts may read and use of the organisation (backend LLD 6.1, 6.9)."""

import uuid
from collections.abc import Collection
from dataclasses import dataclass
from datetime import date, datetime
from decimal import Decimal
from typing import Literal, Protocol
from uuid import UUID
from zoneinfo import ZoneInfo

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from clinic.org.infra.models import Branch, BranchDepartment, Department


@dataclass(frozen=True, slots=True)
class DepartmentRef:
    id: uuid.UUID
    name: str


@dataclass(frozen=True, slots=True)
class BranchRef:
    id: uuid.UUID
    name: str
    departments: tuple[DepartmentRef, ...]


async def branches(session: AsyncSession, only: Collection[uuid.UUID] | None = None) -> list[BranchRef]:
    """The tenant's branches that are not closed, each with its active departments, by name. `only` limits
    them to these ids; None means every branch."""
    branch_rows = select(Branch.id, Branch.name).where(Branch.status != "inactive")
    department_rows = (
        select(BranchDepartment.branch_id, Department.id, Department.name)
        .join(Department, Department.id == BranchDepartment.department_id)
        .where(BranchDepartment.status == "active", Department.status == "active")
    )
    if only is not None:
        branch_rows = branch_rows.where(Branch.id.in_(only))
        department_rows = department_rows.where(BranchDepartment.branch_id.in_(only))
    departments: dict[uuid.UUID, list[DepartmentRef]] = {}
    for branch_id, department_id, name in await session.execute(department_rows.order_by(Department.name)):
        departments.setdefault(branch_id, []).append(DepartmentRef(department_id, name))
    return [
        BranchRef(branch_id, name, tuple(departments.get(branch_id, ())))
        for branch_id, name in await session.execute(branch_rows.order_by(Branch.name, Branch.id))
    ]


async def unknown_places(
    session: AsyncSession, branch_ids: Collection[uuid.UUID], department_ids: Collection[uuid.UUID]
) -> set[uuid.UUID]:
    """The ids that are no branch or no department of this tenant."""
    known = set(await session.scalars(select(Branch.id).where(Branch.id.in_(branch_ids))))
    known |= set(await session.scalars(select(Department.id).where(Department.id.in_(department_ids))))
    return {*branch_ids, *department_ids} - known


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


# --- fees (E09-S02) ---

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
