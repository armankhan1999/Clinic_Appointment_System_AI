"""A hospital's settings (IMP-05), read through a short TTL cache with one entry per tenant."""

import time as clock_module
from collections import OrderedDict
from collections.abc import Callable
from dataclasses import dataclass
from datetime import time
from typing import Final
from uuid import UUID
from zoneinfo import ZoneInfo

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from clinic.db.models import ClinicSettings
from clinic.shared.db import tenant_session
from clinic.shared.tenancy import current_tenant

MAX_TENANTS: Final = 1000  # one small record each; the one used longest ago makes room


class ClinicSettingsMissingError(RuntimeError):
    """The hospital has no clinic_settings row; run the seed or create it in the dashboard."""


@dataclass(frozen=True)
class ClinicSettingsView:
    clinic_name: str
    phone: str
    address: str
    staff_hours_text: str
    tz: ZoneInfo
    emergency_number: str
    emergency_phrases: tuple[str, ...]
    cutoff_minutes: int
    booking_window_days: int
    max_upcoming_per_patient: int
    max_per_doctor_per_day: int
    morning_end: time
    afternoon_end: time


class ClinicSettingsService:
    """The current tenant's settings. Admin edits take effect within `ttl_seconds` (cache invalidation rule:
    time-based only)."""

    def __init__(
        self,
        session_factory: async_sessionmaker[AsyncSession],
        *,
        ttl_seconds: float = 30.0,
        clock: Callable[[], float] = clock_module.monotonic,
        max_tenants: int = MAX_TENANTS,
    ) -> None:
        self._session_factory = session_factory
        self._ttl = ttl_seconds
        self._clock = clock
        self._max_tenants = max_tenants
        self._known: OrderedDict[UUID, tuple[float, ClinicSettingsView]] = OrderedDict()  # last used last

    async def get(self) -> ClinicSettingsView:
        tenant_id = current_tenant().tenant_id
        now = self._clock()
        known = self._known.get(tenant_id)
        if known is None or now - known[0] >= self._ttl:
            known = (now, await self._load())
            self._known[tenant_id] = known
        self._known.move_to_end(tenant_id)
        while len(self._known) > self._max_tenants:
            self._known.popitem(last=False)
        return known[1]

    def last_known(self) -> ClinicSettingsView | None:
        """What this tenant's last read gave, however old: for an error reply while the database is away."""
        known = self._known.get(current_tenant().tenant_id)
        return known[1] if known else None

    async def _load(self) -> ClinicSettingsView:
        async with tenant_session(self._session_factory) as session:
            row = await session.scalar(
                select(ClinicSettings).where(ClinicSettings.tenant_id == current_tenant().tenant_id)
            )
        if row is None:
            raise ClinicSettingsMissingError("this tenant has no clinic_settings row")
        return ClinicSettingsView(
            clinic_name=row.clinic_name,
            phone=row.phone,
            address=row.address,
            staff_hours_text=row.staff_hours_text,
            tz=ZoneInfo(row.timezone),
            emergency_number=row.emergency_number,
            emergency_phrases=tuple(row.emergency_phrases),
            cutoff_minutes=row.cutoff_minutes,
            booking_window_days=row.booking_window_days,
            max_upcoming_per_patient=row.max_upcoming_per_patient,
            max_per_doctor_per_day=row.max_per_doctor_per_day,
            morning_end=row.morning_end,
            afternoon_end=row.afternoon_end,
        )
