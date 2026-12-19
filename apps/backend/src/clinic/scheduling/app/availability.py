"""Availability: free slots by doctor, department and branch, and the earliest slots across the chain
(backend LLD 6.9; E01-S04-AC3, E01-S08-AC1, AC3, AC5; E09-S03).

The assistant, the patient app and the staff screens ask here; none of them queries slots itself. The window
is today on each branch's clock plus the days asked for, never past the hospital's booking window.
"""

from collections.abc import Callable, Collection, Mapping, Sequence
from dataclasses import dataclass
from datetime import UTC, datetime
from typing import Final
from uuid import UUID

from clinic.scheduling.domain.calendar import OpenSlot, Window, free_slots
from clinic.scheduling.domain.ranking import ORDER_RULE, RankFacts, rank_key
from clinic.scheduling.infra.availability_repo import (
    Audience,
    AvailabilityRepository,
    BranchFacts,
    DoctorFacts,
    Loaded,
    Scope,
)
from clinic.services.clinic_settings import ClinicSettingsService
from clinic.shared.db import UnitOfWork
from clinic.shared.db.unit_of_work import SessionSource
from clinic.shared.geo import GeoPoint, distance_km
from clinic.shared.tenancy import current_tenant

MAX_DAYS: Final = 31
MAX_PER_BRANCH: Final = 10


def utc_now() -> datetime:
    return datetime.now(UTC)


def language_matches(asked: str | None, spoken: Sequence[str]) -> bool:
    """BCP 47 by primary language: `hi` matches `hi-IN`. No language asked matches everyone."""
    if asked is None:
        return True
    wanted = asked.split("-")[0].lower()
    return any(tag.split("-")[0].lower() == wanted for tag in spoken)


class UnknownAreaError(LookupError):
    """The branch given as the caller's area is not one of this hospital's."""


@dataclass(frozen=True, slots=True)
class SlotOffer:
    """A free slot as callers see it: instants in UTC with the branch's zone for display."""

    doctor_id: UUID
    doctor_name: str
    branch_id: UUID
    branch_name: str
    department_id: UUID | None
    start: datetime
    end: datetime
    time_zone: str
    distance_km: float | None
    language_match: bool
    unconfirmed: bool

    @property
    def bookable(self) -> bool:
        return not self.unconfirmed


@dataclass(frozen=True, slots=True)
class BranchOffers:
    branch_id: UUID
    branch_name: str
    time_zone: str
    distance_km: float | None
    unconfirmed: bool
    slots: tuple[SlotOffer, ...]


@dataclass(frozen=True, slots=True)
class EarliestQuery:
    """`branch_ids` is the caller's reach (None: every branch); it is never widened by the caller's input."""

    department_id: UUID
    days: int = 7
    branch_ids: frozenset[UUID] | None = None
    near: GeoPoint | None = None  # the caller's chosen area
    near_branch_id: UUID | None = None  # or a branch as the area
    language: str | None = None
    per_branch: int = 3
    audience: Audience = "staff"

    def __post_init__(self) -> None:
        if not 1 <= self.days <= MAX_DAYS or not 1 <= self.per_branch <= MAX_PER_BRANCH:
            raise ValueError("days or per_branch out of range")
        if self.near is not None and self.near_branch_id is not None:
            raise ValueError("give the area as a point or as a branch, not both")


@dataclass(frozen=True, slots=True)
class EarliestResult:
    order_rule: str
    branches: tuple[BranchOffers, ...]

    @property
    def slots(self) -> tuple[SlotOffer, ...]:
        """Every slot in the one neutral order."""
        flat = [slot for branch in self.branches for slot in branch.slots]
        return tuple(sorted(flat, key=offer_key))


def offer_key(item: SlotOffer) -> tuple[float, float, int, tuple[UUID, ...]]:
    """The neutral order of `clinic.scheduling.domain.ranking` for an offer."""
    return rank_key(
        RankFacts(item.start, item.distance_km, item.language_match), (item.doctor_id, item.branch_id)
    )


def offer(
    slot: OpenSlot,
    doctor: DoctorFacts,
    branch: BranchFacts,
    *,
    near: GeoPoint | None = None,
    language: str | None = None,
) -> SlotOffer:
    return SlotOffer(
        doctor_id=slot.doctor_id,
        doctor_name=doctor.name,
        branch_id=slot.branch_id,
        branch_name=branch.name,
        department_id=slot.department_id,
        start=slot.start.astimezone(UTC),
        end=slot.end.astimezone(UTC),
        time_zone=branch.zone.key,
        distance_km=distance_km(near, branch.point) if near and branch.point else None,
        language_match=language_matches(language, doctor.languages),
        unconfirmed=slot.unconfirmed,
    )


@dataclass(frozen=True)
class OpenCalendar:
    """Free slots with the doctors and branches they name, read in one unit of work."""

    loaded: Loaded
    slots: tuple[OpenSlot, ...]

    def offers(self, *, near: GeoPoint | None = None, language: str | None = None) -> list[SlotOffer]:
        return [
            offer(
                s,
                self.loaded.doctors[s.doctor_id],
                self.loaded.branches[s.branch_id],
                near=near,
                language=language,
            )
            for s in self.slots
        ]


class Availability:
    def __init__(
        self,
        router: SessionSource,
        settings: ClinicSettingsService,
        *,
        repository: AvailabilityRepository | None = None,
        clock: Callable[[], datetime] = utc_now,
    ) -> None:
        self._router = router
        self._settings = settings
        self._repository = repository or AvailabilityRepository()
        self._clock = clock

    def now(self) -> datetime:
        return self._clock().astimezone(UTC)

    async def window(self, days: int) -> Window:
        """At most the hospital's booking window: today through today + booking_window_days."""
        view = await self._settings.get()
        return Window(self.now(), min(days, view.booking_window_days + 1))

    async def open_slots(self, uow: UnitOfWork, scope: Scope, window: Window) -> OpenCalendar:
        """Free slots inside the caller's unit of work: booking re-checks its slot this way (E01-S08-AC4)."""
        view = await self._settings.get()
        loaded = await self._repository.load(uow.session, scope, window, view.tz)
        return OpenCalendar(loaded, tuple(free_slots(loaded.calendar, window, unconfirmed=loaded.his_down)))

    async def _read(self, scope: Scope, days: int) -> OpenCalendar:
        window = await self.window(days)
        async with UnitOfWork(self._router, current_tenant()) as uow:
            return await self.open_slots(uow, scope, window)

    async def earliest(self, query: EarliestQuery) -> EarliestResult:
        """The first free slots of each branch that offers the department, in the neutral order (AC1).

        A branch whose HIS does not answer keeps its slots, marked unconfirmed; others are unaffected (AC3).
        `UnknownAreaError` when `near_branch_id` names no branch of this hospital.
        """
        scope = Scope(department_id=query.department_id, branch_ids=query.branch_ids, audience=query.audience)
        window = await self.window(query.days)
        near = query.near
        async with UnitOfWork(self._router, current_tenant()) as uow:
            if query.near_branch_id is not None:
                exists, near = await self._repository.branch_point(uow.session, query.near_branch_id)
                if not exists:
                    raise UnknownAreaError(query.near_branch_id)
            found = await self.open_slots(uow, scope, window)
        return rank_by_branch(found.offers(near=near, language=query.language), query.per_branch)

    async def doctor_slots(
        self,
        doctor_id: UUID,
        *,
        days: int,
        branch_ids: Collection[UUID] | None = None,
        audience: Audience = "staff",
    ) -> list[SlotOffer]:
        """One doctor's free slots at the branches asked for, in time order."""
        found = await self._read(
            Scope(doctor_ids=(doctor_id,), branch_ids=branch_ids, audience=audience), days
        )
        return found.offers()

    async def next_free(
        self, doctor_ids: Collection[UUID], *, days: int, audience: Audience = "patient"
    ) -> Mapping[UUID, SlotOffer]:
        """Each doctor's next bookable slot at any branch, for a directory page in one read (E09-S03)."""
        if not doctor_ids:
            return {}
        found = await self._read(Scope(doctor_ids=doctor_ids, audience=audience), days)
        first: dict[UUID, SlotOffer] = {}
        for item in found.offers():
            if item.bookable and item.doctor_id not in first:
                first[item.doctor_id] = item
        return first


def rank_by_branch(offers: Sequence[SlotOffer], per_branch: int) -> EarliestResult:
    """Keep each branch's first `per_branch` slots, branches in the order of their best slot."""
    ordered = sorted(offers, key=offer_key)
    kept: dict[UUID, list[SlotOffer]] = {}
    for item in ordered:
        slots = kept.setdefault(item.branch_id, [])
        if len(slots) < per_branch:
            slots.append(item)
    branches = tuple(
        BranchOffers(
            branch_id=branch_id,
            branch_name=slots[0].branch_name,
            time_zone=slots[0].time_zone,
            distance_km=slots[0].distance_km,
            unconfirmed=any(slot.unconfirmed for slot in slots),
            slots=tuple(slots),
        )
        for branch_id, slots in kept.items()
    )
    return EarliestResult(ORDER_RULE, branches)
