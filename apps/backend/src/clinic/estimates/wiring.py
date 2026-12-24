"""The estimates context's services for the staff API (backend LLD 6.8): payer settings and cashless cases."""

from collections.abc import Callable
from dataclasses import dataclass
from datetime import datetime

from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from clinic.config import AppRoleSettings
from clinic.estimates.app.cases import InsuranceCases
from clinic.estimates.app.insurance_settings import InsuranceSettings
from clinic.platform.app.entitlements import Entitlements
from clinic.platform.infra.entitlements import SqlEntitlementStore
from clinic.services.availability import utc_now
from clinic.shared.api.pagination import Cursors
from clinic.shared.crypto import Crypto
from clinic.shared.ports import AuditWriter


@dataclass(frozen=True, slots=True)
class EstimateServices:
    settings: InsuranceSettings
    cases: InsuranceCases


def estimate_services(
    settings: AppRoleSettings,
    sessions: async_sessionmaker[AsyncSession],
    crypto: Crypto,
    audit: AuditWriter,
    secret: bytes,
    *,
    clock: Callable[[], datetime] = utc_now,
) -> EstimateServices:
    """`secret` signs the case list's cursors."""
    entitlements = Entitlements(SqlEntitlementStore(sessions, settings.db_platform_schema))
    return EstimateServices(
        InsuranceSettings(sessions, entitlements, audit),
        InsuranceCases(
            sessions, entitlements, audit, crypto, Cursors(secret, "insurance-cases"), clock=clock
        ),
    )
