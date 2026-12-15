"""The patient site of the host a request came to (P8-S01-T02; backend LLD 6.3, 7.4)."""

import asyncio
from collections.abc import Sequence
from typing import Final, Protocol

import structlog

from clinic.platform.domain.patient_site import HostedTenant, PublicProfile, refusal, requested_host
from clinic.shared.errors import NotFound
from clinic.shared.tenancy import TenantContext, current_tenant

log = structlog.get_logger(__name__)

# A browser is waiting; the drivers' own timeouts add up to 35 s.
DATABASE_TIMEOUT_SECONDS: Final = 5.0


class HostedTenants(Protocol):
    async def find(self, host: str) -> HostedTenant | None:
        """The tenant of a verified host, whatever the kind of host and the state of the tenant."""
        ...


class PublicProfiles(Protocol):
    async def load(self, ctx: TenantContext) -> PublicProfile | None:
        """The profile of `ctx`'s tenant, never another's."""
        ...


class PublicProfileMissingError(RuntimeError):
    """An active tenant has no settings row."""


class PatientSites:
    def __init__(self, hosts: HostedTenants, profiles: PublicProfiles) -> None:
        self._hosts = hosts
        self._profiles = profiles

    async def tenant_for(self, host_headers: Sequence[str]) -> HostedTenant:
        """The active tenant whose patient site this host is.

        Every other host is the same `NotFound`, so nobody can ask which hospitals we have or which of them
        are suspended (P8-S02-AC3). The reason is in the log only.
        """
        host = requested_host(host_headers)
        if host is None:  # it can hold anything, so it is not repeated
            log.info("patient_host_refused", reason="malformed_host")
            raise NotFound
        async with asyncio.timeout(DATABASE_TIMEOUT_SECONDS):
            found = await self._hosts.find(host)
        reason = refusal(found)
        if found is None or reason is not None:
            log.info("patient_host_refused", reason=reason, host=host)
            raise NotFound
        return found

    async def profile(self) -> PublicProfile:
        """The public details of the current tenant."""
        async with asyncio.timeout(DATABASE_TIMEOUT_SECONDS):
            profile = await self._profiles.load(current_tenant())
        if profile is None:
            raise PublicProfileMissingError("the tenant has no settings row")
        return profile
