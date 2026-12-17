"""Database access for the shared kernel: the tenant-bound unit of work and the router (backend LLD 6.4)."""

from clinic.shared.db.context_guard import install_context_guard, is_guarded
from clinic.shared.db.lookup import platform_call, tenant_lookup
from clinic.shared.db.router import POOLED_ROUTE, DbRouter, UnknownDbRouteError
from clinic.shared.db.tenant_context import is_missing_tenant_context
from clinic.shared.db.tenant_filter import TENANT_FILTER_KEY
from clinic.shared.db.unit_of_work import UnitOfWork, tenant_session
from clinic.shared.db.unreachable import is_database_unreachable

__all__ = [
    "POOLED_ROUTE",
    "TENANT_FILTER_KEY",
    "DbRouter",
    "UnitOfWork",
    "UnknownDbRouteError",
    "install_context_guard",
    "is_database_unreachable",
    "is_guarded",
    "is_missing_tenant_context",
    "platform_call",
    "tenant_lookup",
    "tenant_session",
]
