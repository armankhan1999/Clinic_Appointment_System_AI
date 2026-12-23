"""A hospital's settings (IMP-05) and each branch's effective settings (P2-S06-T02), read through a short TTL
cache with one entry per tenant and branch."""

import time as clock_module
from collections import OrderedDict
from collections.abc import Callable, Mapping
from dataclasses import dataclass, field, replace
from datetime import time
from types import MappingProxyType
from typing import Any, Final, cast
from uuid import UUID
from zoneinfo import ZoneInfo

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from clinic.db.models import ClinicSettings
from clinic.org.infra.models import Branch
from clinic.platform.domain.settings import (
    DEFAULT_CHANNELS,
    DEFAULT_ESCALATION_MINUTES,
    DEFAULT_INTERLEAVE_RATIO,
    DEFAULT_LABEL_PREFIX,
    DEFAULT_TRAVEL_BUFFER_MINUTES,
    KEYS,
    PROFILE_FIELDS,
    Effective,
    Source,
    branch_overrides,
    effective,
    tenant_values,
)
from clinic.platform.infra.models import BranchSettings
from clinic.shared.db import tenant_session
from clinic.shared.tenancy import current_tenant

MAX_TENANTS: Final = 1000  # entries of one small record each; the one used longest ago makes room


class ClinicSettingsMissingError(RuntimeError):
    """The hospital has no clinic_settings row; run the seed or create it in the dashboard."""


class UnknownBranchError(LookupError):
    """The branch is not one of the current tenant's."""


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
    default_language: str = "en"
    enabled_languages: tuple[str, ...] = ("en",)
    channels: Mapping[str, bool] = field(default_factory=lambda: MappingProxyType(dict(DEFAULT_CHANNELS)))
    escalation_minutes: int = DEFAULT_ESCALATION_MINUTES
    travel_buffer_minutes: int = DEFAULT_TRAVEL_BUFFER_MINUTES
    visible_profile_fields: frozenset[str] = frozenset(PROFILE_FIELDS)
    token_prefix: str = DEFAULT_LABEL_PREFIX
    interleave_ratio: int = DEFAULT_INTERLEAVE_RATIO
    # Where each value comes from, by settings key (P2-S06-T02): all "tenant" for the hospital itself.
    sources: Mapping[str, Source] = field(default_factory=lambda: MappingProxyType({}))


def view_of(values: Mapping[str, Effective], timezone: str) -> ClinicSettingsView:
    def value(name: str) -> Any:
        return values[name].value

    return ClinicSettingsView(
        clinic_name=value("clinic_name"),
        phone=value("phone"),
        address=value("address"),
        staff_hours_text=value("staff_hours_text"),
        tz=ZoneInfo(timezone),
        emergency_number=value("emergency.casualty_number"),
        emergency_phrases=tuple(value("emergency_phrases")),
        cutoff_minutes=value("cutoff_minutes"),
        booking_window_days=value("booking_window_days"),
        max_upcoming_per_patient=value("max_upcoming_per_patient"),
        max_per_doctor_per_day=value("max_per_doctor_per_day"),
        morning_end=value("morning_end"),
        afternoon_end=value("afternoon_end"),
        default_language=value("default_language"),
        enabled_languages=tuple(value("enabled_languages")),
        channels=MappingProxyType({name: bool(value(f"channels.{name}")) for name in DEFAULT_CHANNELS}),
        escalation_minutes=value("emergency.escalation_minutes"),
        travel_buffer_minutes=value("roster.travel_buffer_minutes"),
        visible_profile_fields=frozenset(cast(list[str], value("profiles.visible_fields"))),
        token_prefix=value("queue.token_prefix"),
        interleave_ratio=value("queue.interleave_ratio"),
        sources=MappingProxyType({name: each.source for name, each in values.items()}),
    )


def columns_of(row: ClinicSettings) -> dict[str, object]:
    return {key.column: getattr(row, key.column) for key in KEYS if key.column is not None}


class ClinicSettingsService:
    """The current tenant's settings, for the hospital or one branch. An edit through the settings API drops
    the tenant's entries in this process at once (`invalidate`); other processes see it within `ttl_seconds`
    (P2-S06-AC5)."""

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
        # Keyed by tenant and branch (None for the hospital); last used last.
        self._known: OrderedDict[tuple[UUID, UUID | None], tuple[float, ClinicSettingsView]] = OrderedDict()

    async def get(self, branch_id: UUID | None = None) -> ClinicSettingsView:
        """The hospital's settings, or with `branch_id` the branch's effective ones."""
        key = (current_tenant().tenant_id, branch_id)
        now = self._clock()
        known = self._known.get(key)
        if known is None or now - known[0] >= self._ttl:
            view = await (self._load() if branch_id is None else self._load_branch(branch_id))
            known = (now, view)
            self._known[key] = known
        self._known.move_to_end(key)
        while len(self._known) > self._max_tenants:
            self._known.popitem(last=False)
        return known[1]

    def invalidate(self, tenant_id: UUID) -> None:
        """Drops every entry of the tenant: a settings or branch change (tenant.settings_changed)."""
        for key in [key for key in self._known if key[0] == tenant_id]:
            del self._known[key]

    def last_known(self) -> ClinicSettingsView | None:
        """What this tenant's last read gave, however old: for an error reply while the database is away."""
        known = self._known.get((current_tenant().tenant_id, None))
        return known[1] if known else None

    async def _load(self) -> ClinicSettingsView:
        async with tenant_session(self._session_factory) as session:
            row = await self._tenant_row(session)
        values = tenant_values(columns_of(row), row.settings_doc)
        return view_of(effective(values, {}), row.timezone)

    async def _load_branch(self, branch_id: UUID) -> ClinicSettingsView:
        async with tenant_session(self._session_factory) as session:
            row = await self._tenant_row(session)
            branch = (
                await session.execute(
                    select(
                        Branch.timezone,
                        Branch.address,
                        Branch.city,
                        Branch.pincode,
                        Branch.phone,
                        BranchSettings.overrides_doc,
                    )
                    .outerjoin(
                        BranchSettings,
                        (BranchSettings.branch_id == Branch.id)
                        & (BranchSettings.tenant_id == Branch.tenant_id),
                    )
                    .where(Branch.id == branch_id, Branch.tenant_id == current_tenant().tenant_id)
                )
            ).one_or_none()
        if branch is None:
            raise UnknownBranchError("the branch is not one of this tenant's")
        values = tenant_values(columns_of(row), row.settings_doc)
        merged = effective(values, branch_overrides(branch.overrides_doc or {}))
        # Patients of a branch are told its own address and number (E01-S01-AC4).
        return replace(
            view_of(merged, branch.timezone or row.timezone),
            address=_postal(branch.address, branch.city, branch.pincode),
            phone=branch.phone,
        )

    @staticmethod
    async def _tenant_row(session: AsyncSession) -> ClinicSettings:
        row = await session.scalar(
            select(ClinicSettings).where(ClinicSettings.tenant_id == current_tenant().tenant_id)
        )
        if row is None:
            raise ClinicSettingsMissingError("this tenant has no clinic_settings row")
        return row


def _postal(address: str, city: str | None, pincode: str | None) -> str:
    place = " ".join(part for part in (city, pincode) if part)
    return f"{address}, {place}" if place else address
