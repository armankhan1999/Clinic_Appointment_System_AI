"""The tenant of a waiting-hall screen's call, found before there is a tenant (revision 0057, D-96).

A TV has no staff session, so its tenant comes from the screen itself: the definer functions answer the
tenant and id of a screen waiting to be paired, or of the paired screen whose device token has a given hash,
and nothing else. The caller then runs the request in that tenant, as a staff session's tenant is set.
Screens live in the pooled cluster's tenant schema; a tenant on a dedicated database (ADR-205) is not found.
"""

from typing import Any
from uuid import UUID

from sqlalchemy import Uuid, column, func, select
from sqlalchemy.sql.functions import Function

from clinic.shared.db import tenant_lookup
from clinic.shared.db.unit_of_work import SessionSource


class SqlDisplayLookup:
    def __init__(self, sessions: SessionSource, tenant_schema: str) -> None:
        self._sessions = sessions
        self._schema = tenant_schema

    async def pairing(self, device_id: UUID) -> tuple[UUID, UUID] | None:
        """The tenant and id of the screen with this id, while it waits to be paired."""
        return await self._one(getattr(func, self._schema).display_device_for(device_id))

    async def paired(self, token_hash: bytes) -> tuple[UUID, UUID] | None:
        """The tenant and id of the paired screen whose device token hashes to `token_hash`."""
        return await self._one(getattr(func, self._schema).display_device_for_token(token_hash))

    async def _one(self, call: Function[Any]) -> tuple[UUID, UUID] | None:
        found = call.table_valued(column("tenant_id", Uuid()), column("device_id", Uuid()))
        rows = await tenant_lookup(self._sessions, select(found.c.tenant_id, found.c.device_id))
        return (rows[0].tenant_id, rows[0].device_id) if rows else None
