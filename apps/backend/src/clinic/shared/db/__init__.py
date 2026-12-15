"""Database access for the shared kernel: the tenant-bound unit of work and the router (backend LLD 6.4)."""

from clinic.shared.db.router import POOLED_ROUTE, DbRouter, UnknownDbRouteError
from clinic.shared.db.tenant_context import is_missing_tenant_context
from clinic.shared.db.unit_of_work import UnitOfWork

__all__ = ["POOLED_ROUTE", "DbRouter", "UnitOfWork", "UnknownDbRouteError", "is_missing_tenant_context"]
