"""`/api/v1/availability/earliest`: the earliest free slots of a department across the chain's branches
(backend LLD 7.3; E01-S08-T02). Front desk and call-centre agents; plan feature F1.chain."""

from dataclasses import dataclass
from datetime import datetime
from typing import Annotated, Final
from uuid import UUID

from fastapi import APIRouter, Query
from pydantic import Field, model_validator

from clinic.api.deps import Api
from clinic.identity.api.deps import requires
from clinic.identity.app.access import Reach, StaffPrincipal
from clinic.identity.domain.permissions import Permission
from clinic.scheduling.api.deps import Scheduling
from clinic.scheduling.app.availability import (
    MAX_DAYS,
    MAX_PER_BRANCH,
    BranchOffers,
    EarliestQuery,
    EarliestResult,
    SlotOffer,
    UnknownAreaError,
)
from clinic.scheduling.domain.ranking import ORDER_RULE
from clinic.shared.api.endpoint import endpoint
from clinic.shared.api.routing import StrictRoute
from clinic.shared.api.schemas import Identifier, QueryParams
from clinic.shared.errors import FieldProblem, ValidationProblem
from clinic.shared.geo import GeoPoint

CHAIN_FEATURE: Final = "F1.chain"
# BCP 47 language, optionally with a region: en, hi, hi-IN, kn.
LANGUAGE_TAG: Final = r"^[a-z]{2,3}(-[A-Z]{2})?$"

router = APIRouter(tags=["scheduling"], route_class=StrictRoute)


class EarliestParams(QueryParams):
    department_id: Identifier
    days: int = Field(default=7, ge=1, le=MAX_DAYS)
    per_branch: int = Field(default=3, ge=1, le=MAX_PER_BRANCH)
    near_branch_id: Identifier | None = None
    near_latitude: float | None = Field(default=None, ge=-90, le=90)
    near_longitude: float | None = Field(default=None, ge=-180, le=180)
    language: str | None = Field(default=None, max_length=6, pattern=LANGUAGE_TAG)

    @model_validator(mode="after")
    def _one_area(self) -> EarliestParams:
        if (self.near_latitude is None) != (self.near_longitude is None):
            raise ValueError("give near_latitude and near_longitude together")
        if self.near_branch_id is not None and self.near_latitude is not None:
            raise ValueError("give the caller's area as a branch or as a point, not both")
        return self


@dataclass(frozen=True)
class SlotOut:
    doctor_id: UUID
    doctor_name: str
    department_id: UUID | None
    start: datetime
    end: datetime
    language_match: bool
    bookable: bool
    availability_unconfirmed: bool


@dataclass(frozen=True)
class BranchSlotsOut:
    branch_id: UUID
    branch_name: str
    time_zone: str
    distance_km: float | None
    availability_unconfirmed: bool
    slots: list[SlotOut]


@dataclass(frozen=True)
class EarliestOut:
    order_rule: str
    branches: list[BranchSlotsOut]


def branches_reached(reach: Reach, department_id: UUID) -> frozenset[UUID] | None:
    """The branches where the caller's roles reach this department; None when one role reaches every branch
    (E01-S08-AC5). A role for another department reaches none of its branches here."""
    reached: set[UUID] = set()
    for grant in reach.grants:
        if grant.department_id not in (None, department_id):
            continue
        if grant.branch_id is None:
            return None
        reached.add(grant.branch_id)
    return frozenset(reached)


def _slot(item: SlotOffer) -> SlotOut:
    return SlotOut(
        doctor_id=item.doctor_id,
        doctor_name=item.doctor_name,
        department_id=item.department_id,
        start=item.start,
        end=item.end,
        language_match=item.language_match,
        bookable=item.bookable,
        availability_unconfirmed=item.unconfirmed,
    )


def _branch(branch: BranchOffers) -> BranchSlotsOut:
    return BranchSlotsOut(
        branch_id=branch.branch_id,
        branch_name=branch.branch_name,
        time_zone=branch.time_zone,
        distance_km=None if branch.distance_km is None else round(branch.distance_km, 1),
        availability_unconfirmed=branch.unconfirmed,
        slots=[_slot(item) for item in branch.slots],
    )


def earliest_out(result: EarliestResult) -> EarliestOut:
    return EarliestOut(order_rule=result.order_rule, branches=[_branch(branch) for branch in result.branches])


@router.get("/availability/earliest")
@endpoint(auth="staff", entitlement="F1.chain", idempotency="none", rate_limit="R")
async def earliest(
    params: Annotated[EarliestParams, Query()],
    principal: Annotated[StaffPrincipal, requires(Permission.APPOINTMENTS_BOOK)],
    api: Api,
    scheduling: Scheduling,
) -> EarliestOut:
    """Earliest free slots per branch, by time, then distance from the caller's area, then language; fees,
    payments and placements are no input to the order. Only branches within the caller's reach."""
    await api.entitlements.require(CHAIN_FEATURE)
    reach = principal.access.authorize(Permission.APPOINTMENTS_BOOK)
    branch_ids = branches_reached(reach, params.department_id)
    if branch_ids is not None and not branch_ids:
        return EarliestOut(order_rule=ORDER_RULE, branches=[])
    near = (
        GeoPoint(params.near_latitude, params.near_longitude)
        if params.near_latitude is not None and params.near_longitude is not None
        else None
    )
    query = EarliestQuery(
        department_id=params.department_id,
        days=params.days,
        branch_ids=branch_ids,
        near=near,
        near_branch_id=params.near_branch_id,
        language=params.language,
        per_branch=params.per_branch,
    )
    try:
        result = await scheduling.availability.earliest(query)
    except UnknownAreaError:
        raise ValidationProblem(
            "The chosen area is not one of this hospital's branches.",
            [FieldProblem("/near_branch_id", "not_found", "Choose one of this hospital's branches.")],
        ) from None
    return earliest_out(result)
