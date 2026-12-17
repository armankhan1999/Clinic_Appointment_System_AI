"""Reads a host's tenant from the platform schema and its public details from its settings (P8-S01-T02; data
LLD 2.5)."""

from typing import Any, Final

from sqlalchemy import Select, Uuid, column, func, select, true

from clinic.db.models import ClinicSettings
from clinic.platform.domain.patient_site import HostedTenant, PublicProfile
from clinic.shared.db.lookup import tenant_lookup
from clinic.shared.db.router import POOLED_ROUTE
from clinic.shared.db.unit_of_work import SessionSource, UnitOfWork
from clinic.shared.tenancy import TenantContext

_POOLED_TIER: Final = "pooled"


def host_query(schema: str, host: str) -> Select[Any]:
    """One statement for every host, so the time it takes does not tell an unknown one from a refused one."""
    functions = getattr(func, schema)
    domain = (
        functions.resolve_tenant_domain(host)
        .table_valued(column("tenant_id", Uuid), column("domain_kind"), column("tenant_status"))
        .alias("domain")
    )
    config = (
        functions.tenant_runtime_config(domain.c.tenant_id)
        .table_valued(column("tier"), column("db_cluster_id", Uuid), column("default_locale"))
        .lateral("config")
    )
    return select(
        domain.c.tenant_id,
        domain.c.domain_kind,
        domain.c.tenant_status,
        config.c.tier,
        config.c.db_cluster_id,
        config.c.default_locale,
    ).select_from(domain.join(config, true()))


class SqlHostedTenants:
    """Implements `HostedTenants` with the platform schema's lookup functions."""

    def __init__(self, sessions: SessionSource, platform_schema: str) -> None:
        self._sessions = sessions
        self._schema = platform_schema

    async def find(self, host: str) -> HostedTenant | None:
        rows = await tenant_lookup(self._sessions, host_query(self._schema, host))
        if not rows:
            return None
        [row] = rows  # ux_tenant_domains_host: a host has one row
        return HostedTenant(
            tenant_id=row.tenant_id,
            domain_kind=row.domain_kind,
            status=row.tenant_status,
            db_route=POOLED_ROUTE if row.tier == _POOLED_TIER else str(row.db_cluster_id),
            default_locale=row.default_locale,
        )


class SqlPublicProfiles:
    """Implements `PublicProfiles`. Only the columns a patient may see leave the database."""

    def __init__(self, sessions: SessionSource) -> None:
        self._sessions = sessions

    async def load(self, ctx: TenantContext) -> PublicProfile | None:
        query = select(
            ClinicSettings.clinic_name,
            ClinicSettings.phone,
            ClinicSettings.address,
            ClinicSettings.staff_hours_text,
            ClinicSettings.timezone,
        )
        async with UnitOfWork(self._sessions, ctx) as uow:
            row = (await uow.session.execute(query)).one_or_none()
        if row is None:
            return None
        return PublicProfile(
            name=row.clinic_name,
            phone=row.phone,
            address=row.address,
            front_desk_hours=row.staff_hours_text,
            timezone=row.timezone,
        )
