"""P2-S02-AC1: one process serves many hospitals, so their settings are never kept in one shared place."""

from collections.abc import Callable
from dataclasses import replace
from datetime import time
from uuid import UUID
from zoneinfo import ZoneInfo

from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from clinic.services.clinic_settings import ClinicSettingsService, ClinicSettingsView
from clinic.shared.tenancy import Actor, TenantContext, current_tenant, tenant_scope

NORTH, SOUTH, EAST = UUID(int=1), UUID(int=2), UUID(int=3)
BASE = ClinicSettingsView(
    clinic_name="Any Hospital",
    phone="",
    address="12 Example Road",
    staff_hours_text="Monday to Saturday",
    tz=ZoneInfo("Asia/Kolkata"),
    emergency_number="112",
    emergency_phrases=(),
    cutoff_minutes=120,
    booking_window_days=30,
    max_upcoming_per_patient=3,
    max_per_doctor_per_day=1,
    morning_end=time(12),
    afternoon_end=time(17),
)


class StoredSettings(ClinicSettingsService):
    """The service with a dictionary where the table is."""

    def __init__(self, clock: Callable[[], float], *, max_tenants: int = 1000) -> None:
        no_database: async_sessionmaker[AsyncSession] = async_sessionmaker()
        super().__init__(no_database, ttl_seconds=30, clock=clock, max_tenants=max_tenants)
        self.phones = {NORTH: "+911", SOUTH: "+912", EAST: "+913"}
        self.reads: list[UUID] = []

    async def _load(self) -> ClinicSettingsView:
        tenant_id = current_tenant().tenant_id
        self.reads.append(tenant_id)
        return replace(BASE, phone=self.phones[tenant_id])


def tenant(tenant_id: UUID) -> TenantContext:
    actor = Actor(kind="system", audit_id="tests.settings")
    return TenantContext(tenant_id=tenant_id, actor=actor, source="job", request_id="req-settings")


async def phone(service: ClinicSettingsService, tenant_id: UUID) -> str:
    with tenant_scope(tenant(tenant_id)):
        return (await service.get()).phone


async def test_two_hospitals_get_their_own_settings_within_the_cache_time() -> None:
    service = StoredSettings(lambda: 0.0)
    assert [await phone(service, each) for each in (NORTH, SOUTH, NORTH, SOUTH)] == ["+911", "+912"] * 2
    assert service.reads == [NORTH, SOUTH], "each is read once and then kept"


async def test_an_edit_shows_when_that_hospitals_cache_time_is_over() -> None:
    now = [0.0]
    service = StoredSettings(lambda: now[0])
    await phone(service, NORTH)
    service.phones[NORTH] = "+919"
    now[0] = 20.0
    await phone(service, SOUTH)  # another hospital's read does not make this one's answer fresh
    assert await phone(service, NORTH) == "+911"
    now[0] = 30.0
    assert await phone(service, NORTH) == "+919"


async def test_the_cache_keeps_the_hospitals_used_last() -> None:
    service = StoredSettings(lambda: 0.0, max_tenants=2)
    for each in (NORTH, SOUTH, NORTH, EAST, NORTH, SOUTH):
        await phone(service, each)
    assert service.reads == [NORTH, SOUTH, EAST, SOUTH]


async def test_an_error_reply_names_this_hospitals_phone_or_none() -> None:
    now = [0.0]
    service = StoredSettings(lambda: now[0])
    await phone(service, NORTH)
    now[0] = 3600.0  # too old to book with, and still the right number to call
    with tenant_scope(tenant(NORTH)):
        last = service.last_known()
        assert last is not None
        assert last.phone == "+911"
    with tenant_scope(tenant(SOUTH)):
        assert service.last_known() is None


class BranchSettings(StoredSettings):
    """Branch reads add the branch's cut-off to the hospital's settings."""

    def __init__(self, clock: Callable[[], float]) -> None:
        super().__init__(clock)
        self.cutoffs: dict[UUID, int] = {}
        self.branch_reads: list[UUID] = []

    async def _load_branch(self, branch_id: UUID) -> ClinicSettingsView:
        self.branch_reads.append(branch_id)
        return replace(await self._load(), cutoff_minutes=self.cutoffs.get(branch_id, BASE.cutoff_minutes))


WHITEFIELD, KORAMANGALA = UUID(int=10), UUID(int=11)


async def cutoff(service: ClinicSettingsService, tenant_id: UUID, branch_id: UUID | None) -> int:
    with tenant_scope(tenant(tenant_id)):
        return (await service.get(branch_id)).cutoff_minutes


async def test_each_branch_has_its_own_entry_next_to_the_hospitals() -> None:
    """P2-S06-AC1: one branch's override never answers for another branch or for the hospital."""
    service = BranchSettings(lambda: 0.0)
    service.cutoffs[WHITEFIELD] = 60
    assert await cutoff(service, NORTH, WHITEFIELD) == 60
    assert await cutoff(service, NORTH, KORAMANGALA) == 120
    assert await cutoff(service, NORTH, None) == 120
    assert await cutoff(service, NORTH, WHITEFIELD) == 60
    assert service.branch_reads == [WHITEFIELD, KORAMANGALA]


async def test_invalidate_drops_every_entry_of_that_tenant_only() -> None:
    """P2-S06-AC5: a change is used at once in this process, not after the cache time."""
    service = BranchSettings(lambda: 0.0)
    await cutoff(service, NORTH, WHITEFIELD)
    await cutoff(service, NORTH, None)
    await cutoff(service, SOUTH, None)
    service.cutoffs[WHITEFIELD] = 45
    service.invalidate(NORTH)
    assert await cutoff(service, NORTH, WHITEFIELD) == 45
    await cutoff(service, NORTH, None)
    await cutoff(service, SOUTH, None)
    assert service.reads == [NORTH, NORTH, SOUTH, NORTH, NORTH], "SOUTH stays cached"
