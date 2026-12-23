"""The patient-facing doctor directory (E09-S03-T02; backend LLD 7.4): published profiles only, in the one
neutral order of `org.domain.ranking`, with only the fields the tenant shows (E09-S08).

Each page reads the next free slot of every matching doctor in one availability read (`NextFree`, served by
scheduling and wired in by the app, so org never imports scheduling's services) and the listed new-visit fee
from the fee master. The order is computed over the tenant's published doctors, which are few, and a cursor
names the last doctor shown.
"""

from collections.abc import Collection, Mapping
from dataclasses import dataclass
from datetime import datetime
from typing import Final, Protocol
from uuid import NAMESPACE_URL, UUID, uuid5
from zoneinfo import ZoneInfo

from sqlalchemy import ColumnElement, and_, func, or_, select
from sqlalchemy.ext.asyncio import AsyncSession

from clinic.db.models import Doctor, DoctorSchedule
from clinic.org.app.fee_master import FeeMaster
from clinic.org.contracts import FeeQuery
from clinic.org.domain.ranking import ORDER_RULE, RankFacts, directory_key
from clinic.org.infra.models import Branch, Department, DoctorBranch, DoctorDepartment
from clinic.platform.domain.settings import REQUIRED_PROFILE_FIELDS
from clinic.services.clinic_settings import ClinicSettingsService
from clinic.shared.api.pagination import Cursors, InvalidCursor
from clinic.shared.db.unit_of_work import SessionSource, UnitOfWork
from clinic.shared.errors import NotFound
from clinic.shared.geo import GeoPoint, distance_km
from clinic.shared.tenancy import current_tenant

PAGE_SIZE: Final = 20
SLOT_DAYS: Final = 14
MAX_DOCTORS: Final = 500  # a hospital's published doctors; the order needs them all


def live_branch() -> ColumnElement[bool]:
    """A branch patients may book at: active, with its patient channels not paused (E01-S10)."""
    return and_(Branch.status == "active", Branch.patient_channels_paused.is_(False))


def listed_doctor() -> ColumnElement[bool]:
    """On `doctors`: one the directory lists, so patient channels may name and book them: published, active
    and assigned to at least one live branch (E09-S03)."""
    at_live_branch = (
        select(DoctorBranch.doctor_id)
        .join(Branch, Branch.id == DoctorBranch.branch_id)
        .where(DoctorBranch.doctor_id == Doctor.id, DoctorBranch.status == "active", live_branch())
        .exists()
    )
    return and_(Doctor.profile_status == "published", Doctor.active, at_live_branch)


def patient_roster() -> ColumnElement[bool]:
    """On `doctor_schedules`: the roster rows patient channels may book, at a live branch the doctor is still
    assigned to. A Phase 1 row without a branch belongs to the tenant's only branch (booking `_branch_of`),
    so it counts only while no branch of the tenant is paused or inactive."""
    assigned_live = (
        select(DoctorBranch.branch_id)
        .join(Branch, Branch.id == DoctorBranch.branch_id)
        .where(
            DoctorBranch.doctor_id == DoctorSchedule.doctor_id,
            DoctorBranch.branch_id == DoctorSchedule.branch_id,
            DoctorBranch.status == "active",
            live_branch(),
        )
        .exists()
    )
    none_closed = ~select(Branch.id).where(~live_branch()).exists()
    return or_(
        and_(DoctorSchedule.branch_id.is_not(None), assigned_live),
        and_(DoctorSchedule.branch_id.is_(None), none_closed),
    )


class FreeSlot(Protocol):
    @property
    def branch_id(self) -> UUID: ...
    @property
    def branch_name(self) -> str: ...
    @property
    def start(self) -> datetime: ...
    @property
    def time_zone(self) -> str: ...


class NextFree(Protocol):
    async def __call__(self, doctor_ids: Collection[UUID], *, days: int) -> Mapping[UUID, FreeSlot]: ...


@dataclass(frozen=True, slots=True)
class DirectoryQuery:
    text: str | None = None  # matches the specialty or the department, such as "cardiology"
    language: str | None = None  # a language tag; a doctor who speaks it comes first among equals
    city: str | None = None  # the patient's chosen city: its branches count as nearest
    near: GeoPoint | None = None  # the patient's shared location, when given
    branch: str | None = None  # only doctors at a branch whose name holds this
    within_days: int | None = None  # only doctors with a free slot within this many days
    cursor: str | None = None


@dataclass(frozen=True, slots=True)
class BranchPlace:
    name: str
    city: str | None


@dataclass(frozen=True, slots=True)
class NextSlot:
    start: datetime
    branch_name: str
    time_zone: str


@dataclass(frozen=True, slots=True)
class DirectoryDoctor:
    """What a patient sees; a field the tenant hides is None. Nothing here can rank or boost a doctor."""

    slug: str
    name: str
    specialty: str | None
    department: str | None
    qualifications: str | None
    languages: list[str] | None
    consult_modes: list[str] | None
    bio: str | None
    bio_ai_assisted: bool
    fee_paise: int | None
    registration_council: str | None
    registration_number: str | None
    hpr_id: str | None
    registration_checked: bool
    branches: list[BranchPlace]
    next_slot: NextSlot | None
    distance_km: float | None


@dataclass(frozen=True, slots=True)
class DirectoryPage:
    items: list[DirectoryDoctor]
    next_cursor: str | None
    order_rule: str


@dataclass(frozen=True, slots=True)
class CardTap:
    """A Book tap on a forwarded doctor card (E09-S04-AC3): the doctor to book, or, when they take no
    bookings (unpublished, inactive or unknown), None and the published doctors of the slug's primary
    department, which an unknown slug has none of."""

    doctor: DirectoryDoctor | None
    others: list[DirectoryDoctor]


# Others offered when the card's doctor takes no bookings: a short list, ranked as the directory ranks.
CARD_OTHERS: Final = 3


@dataclass(frozen=True, slots=True)
class _Found:
    doctor: Doctor
    department_id: UUID | None
    department: str | None
    branches: list[Branch]


class Directory:
    def __init__(
        self,
        router: SessionSource,
        settings: ClinicSettingsService,
        fees: FeeMaster,
        next_free: NextFree,
        cursors: Cursors,
    ) -> None:
        self._router = router
        self._settings = settings
        self._fees = fees
        self._next_free = next_free
        self._cursors = cursors

    async def search(self, query: DirectoryQuery) -> DirectoryPage:
        async with UnitOfWork(self._router, current_tenant()) as uow:
            found = await _published(uow.session, query.text, slug=None)
        if query.branch:
            wanted = query.branch.strip().casefold()
            found = [item for item in found if any(wanted in b.name.casefold() for b in item.branches)]
        slots = await self._next_free([item.doctor.id for item in found], days=query.within_days or SLOT_DAYS)
        if query.within_days:
            found = [item for item in found if item.doctor.id in slots]
        ranked = sorted(found, key=lambda item: directory_key(_facts(item, slots.get(item.doctor.id), query)))
        start = self._start(ranked, query.cursor)
        page = ranked[start : start + PAGE_SIZE]
        more = start + PAGE_SIZE < len(ranked)
        items = await self._entries(page, slots, query)
        cursor = self._cursors.encode(_page_key(page[-1])) if more and page else None
        return DirectoryPage(items, cursor, ORDER_RULE)

    async def profile(self, slug: str) -> DirectoryDoctor:
        """One published doctor by the slug of their public page; anything else is not found."""
        async with UnitOfWork(self._router, current_tenant()) as uow:
            found = await _published(uow.session, None, slug=slug)
        if not found:
            raise NotFound("Doctor not found.")
        slots = await self._next_free([found[0].doctor.id], days=SLOT_DAYS)
        [entry] = await self._entries(found, slots, DirectoryQuery())
        return entry

    async def card_tap(self, slug: str) -> CardTap:
        try:
            return CardTap(await self.profile(slug), [])
        except NotFound:
            pass
        async with UnitOfWork(self._router, current_tenant()) as uow:
            department = await uow.session.scalar(
                select(DoctorDepartment.department_id)
                .join(Doctor, Doctor.id == DoctorDepartment.doctor_id)
                .where(Doctor.slug == slug, DoctorDepartment.is_primary)
            )
            found = await _published(uow.session, None, slug=None) if department is not None else []
        same = [item for item in found if item.department_id == department]
        slots = await self._next_free([item.doctor.id for item in same], days=SLOT_DAYS)
        query = DirectoryQuery()
        ranked = sorted(same, key=lambda item: directory_key(_facts(item, slots.get(item.doctor.id), query)))
        return CardTap(None, await self._entries(ranked[:CARD_OTHERS], slots, query))

    async def published_doctor(self, slug: str) -> tuple[UUID, str]:
        """The id and name of the published, active doctor with this public page, for booking from it."""
        async with UnitOfWork(self._router, current_tenant()) as uow:
            found = await uow.session.execute(
                select(Doctor.id, Doctor.name).where(
                    Doctor.slug == slug, Doctor.profile_status == "published", Doctor.active
                )
            )
            row = found.one_or_none()
        if row is None:
            raise NotFound("Doctor not found.")
        return row.id, row.name

    async def published_ids(self, slugs: Collection[str]) -> dict[str, UUID]:
        """The ids behind these public pages, of published, active doctors only: the assistant's tools name a
        doctor by id (E10-S04), the patient app by slug."""
        if not slugs:
            return {}
        async with UnitOfWork(self._router, current_tenant()) as uow:
            rows = await uow.session.execute(
                select(Doctor.slug, Doctor.id).where(
                    Doctor.slug.in_(list(slugs)), Doctor.profile_status == "published", Doctor.active
                )
            )
            return {slug: doctor_id for slug, doctor_id in rows if slug}

    async def listed_doctor(self, doctor_id: UUID) -> bool:
        """Whether patient channels may name and book this doctor (`listed_doctor`); a doctor_id from a
        model or a patient is checked here before any slot, fee or booking is looked up."""
        async with UnitOfWork(self._router, current_tenant()) as uow:
            found = await uow.session.scalar(select(Doctor.id).where(Doctor.id == doctor_id, listed_doctor()))
            return found is not None

    def _start(self, ranked: list[_Found], cursor: str | None) -> int:
        """After the doctor the cursor names; INVALID_CURSOR when that doctor left the list meanwhile."""
        if cursor is None:
            return 0
        last = self._cursors.decode(cursor)
        index = next((i for i, item in enumerate(ranked) if _page_key(item) == last), None)
        if index is None:
            raise InvalidCursor("The list has changed. Please start it again.")
        return index + 1

    async def _entries(
        self, page: list[_Found], slots: Mapping[UUID, FreeSlot], query: DirectoryQuery
    ) -> list[DirectoryDoctor]:
        view = await self._settings.get()
        shown = view.visible_profile_fields | REQUIRED_PROFILE_FIELDS
        entries = []
        async with UnitOfWork(self._router, current_tenant()) as uow:
            for item in page:
                doctor, slot = item.doctor, slots.get(item.doctor.id)
                fee = await self._fee(uow.session, item, slot, view.tz) if "fee" in shown else None
                approved = doctor.bio if doctor.bio_status == "approved" and "bio" in shown else None
                entries.append(
                    DirectoryDoctor(
                        slug=doctor.slug or "",
                        name=doctor.name,
                        specialty=doctor.specialty if "specialty" in shown else None,
                        department=item.department if "department" in shown else None,
                        qualifications=doctor.qualifications if "qualifications" in shown else None,
                        languages=list(doctor.languages or ()) if "languages" in shown else None,
                        consult_modes=list(doctor.consult_modes or ()) if "consult_modes" in shown else None,
                        bio=approved,
                        bio_ai_assisted=approved is not None and doctor.bio_ai_assisted,
                        fee_paise=fee,
                        registration_council=doctor.registration_council,
                        registration_number=doctor.registration_number,
                        hpr_id=doctor.hpr_id if "hpr_id" in shown else None,
                        registration_checked=doctor.registration_checked_by is not None,
                        branches=[BranchPlace(branch.name, branch.city) for branch in item.branches],
                        next_slot=NextSlot(slot.start, slot.branch_name, slot.time_zone) if slot else None,
                        distance_km=_distance(item, query),
                    )
                )
        return entries

    async def _fee(
        self, session: AsyncSession, item: _Found, slot: FreeSlot | None, default_zone: ZoneInfo
    ) -> int | None:
        """The listed new-visit fee at the branch of the next free slot, or the doctor's first branch."""
        branch = next((b for b in item.branches if slot and b.id == slot.branch_id), None) or (
            item.branches[0] if item.branches else None
        )
        if branch is None:
            return None
        zone = ZoneInfo(branch.timezone) if branch.timezone else default_zone
        visit_at = slot.start if slot else datetime.now(zone)
        quote = await self._fees.fee_for(
            session, FeeQuery(item.doctor.id, branch.id, item.department_id, "new", visit_at, zone)
        )
        return quote.listed_paise if quote else None


async def _published(session: AsyncSession, text: str | None, *, slug: str | None) -> list[_Found]:
    department = (
        select(DoctorDepartment.doctor_id, Department.id.label("department_id"), Department.name)
        .join(Department, Department.id == DoctorDepartment.department_id)
        .where(DoctorDepartment.is_primary)
        .subquery()
    )
    query = (
        select(Doctor, department.c.department_id, department.c.name)
        .outerjoin(department, department.c.doctor_id == Doctor.id)
        .where(Doctor.profile_status == "published", Doctor.active)
        .order_by(Doctor.name, Doctor.id)
        .limit(MAX_DOCTORS)
    )
    if slug is not None:
        query = query.where(Doctor.slug == slug)
    if text:
        pattern = f"%{_escape_like(text.strip().casefold())}%"
        query = query.where(
            or_(
                func.lower(Doctor.specialty).like(pattern, escape="\\"),
                func.lower(department.c.name).like(pattern, escape="\\"),
            )
        )
    rows = (await session.execute(query)).all()
    ids = [row[0].id for row in rows]
    places: dict[UUID, list[Branch]] = {}
    if ids:
        branch_rows = await session.execute(
            select(DoctorBranch.doctor_id, Branch)
            .join(Branch, Branch.id == DoctorBranch.branch_id)
            .where(
                DoctorBranch.doctor_id.in_(ids),
                DoctorBranch.status == "active",
                Branch.status == "active",
                Branch.patient_channels_paused.is_(False),
            )
            .order_by(Branch.name, Branch.id)
        )
        for doctor_id, branch in branch_rows:
            places.setdefault(doctor_id, []).append(branch)
    return [
        _Found(row[0], row[1], row[2], places.get(row[0].id, [])) for row in rows if places.get(row[0].id)
    ]


def _escape_like(value: str) -> str:
    return value.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_")


def _distance(item: _Found, query: DirectoryQuery) -> float | None:
    """Nearest of the doctor's branches to the patient's location, or 0 for a branch in the chosen city."""
    if query.near is not None:
        known = [GeoPoint.of(branch.latitude, branch.longitude) for branch in item.branches]
        found = [distance_km(query.near, point) for point in known if point is not None]
        return round(min(found), 1) if found else None
    if query.city:
        wanted = query.city.strip().casefold()
        return 0.0 if any((branch.city or "").casefold() == wanted for branch in item.branches) else None
    return None


def _page_key(item: _Found) -> UUID:
    """What a public cursor names: a hash of the doctor's public page, never the doctor's own id, which is a
    UUIDv7 and so tells when the record was made (security review, E09-S03-T05)."""
    return uuid5(NAMESPACE_URL, f"doctor-directory:{item.doctor.slug or item.doctor.id}")


def _facts(item: _Found, slot: FreeSlot | None, query: DirectoryQuery) -> RankFacts:
    language = (query.language or "").split("-")[0].casefold()
    spoken = {tag.split("-")[0].casefold() for tag in item.doctor.languages or ()}
    return RankFacts(
        doctor_id=item.doctor.id,
        name=item.doctor.name,
        next_free=slot.start if slot else None,
        distance_km=_distance(item, query),
        language_match=bool(language) and language in spoken,
    )
