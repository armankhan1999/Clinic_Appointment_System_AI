"""The care context's services for the staff API (backend LLD 6.1): the documents settings so far."""

from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from clinic.care.app.document_settings import DocumentSettings
from clinic.config import AppRoleSettings
from clinic.platform.app.entitlements import Entitlements
from clinic.platform.infra.entitlements import SqlEntitlementStore
from clinic.shared.ports import AuditWriter


def document_settings(
    settings: AppRoleSettings, sessions: async_sessionmaker[AsyncSession], audit: AuditWriter
) -> DocumentSettings:
    entitlements = Entitlements(SqlEntitlementStore(sessions, settings.db_platform_schema))
    return DocumentSettings(sessions, entitlements, audit)
