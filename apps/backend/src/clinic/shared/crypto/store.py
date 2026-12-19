"""`DataKeyStore` on platform.tenant_data_keys through platform revision p008 (data LLD 2.5 T2, 2.2, 5.5).

The platform schema lives on the shared cluster only, so every call opens its own unit of work there, as the
caller's tenant, whatever database the tenant's own rows are on. The tenant_read policy shows the runtime
roles that tenant's rows only, and the two definer functions act only for the tenant in context. No runtime
role can change or delete a key: rotation stays with operators.
"""

from collections.abc import Mapping
from dataclasses import replace
from typing import cast

from sqlalchemy import LargeBinary, String, bindparam, column, func, select, table
from sqlalchemy.ext.asyncio import AsyncSession

from clinic.shared.crypto.keys import KeySnapshot, KeyStatus, WrappedKey
from clinic.shared.crypto.kms import KeyPurpose, KeyUnavailableError
from clinic.shared.db.router import POOLED_ROUTE
from clinic.shared.db.unit_of_work import SessionSource, UnitOfWork
from clinic.shared.tenancy import TenantContext


class SqlDataKeyStore:
    def __init__(self, sessions: SessionSource, platform_schema: str) -> None:
        self._sessions = sessions
        self._functions = getattr(func, platform_schema)
        self._keys = table(
            "tenant_data_keys",
            column("tenant_id"),
            column("purpose", String),
            column("key_version"),
            column("wrapped_key", LargeBinary),
            column("kms_key_arn", String),
            column("status", String),
            schema=platform_schema,
        )

    def _unit(self, ctx: TenantContext) -> UnitOfWork:
        return UnitOfWork(self._sessions, replace(ctx, db_route=POOLED_ROUTE))

    async def load(self, ctx: TenantContext) -> KeySnapshot:
        async with self._unit(ctx) as uow:
            return await self._snapshot(uow.session, ctx)

    async def add_first_keys(self, ctx: TenantContext, wrapped: Mapping[KeyPurpose, bytes]) -> KeySnapshot:
        async with self._unit(ctx) as uow:
            for purpose, wrapped_key in wrapped.items():
                # The database takes the tenant from the context, never from an argument.
                await uow.session.execute(
                    select(
                        self._functions.add_first_tenant_data_key(
                            bindparam("purpose", purpose, type_=String),
                            bindparam("wrapped", wrapped_key, type_=LargeBinary),
                        )
                    )
                )
            # Read after the inserts: one that waited for another process's insert now sees that row.
            snapshot = await self._snapshot(uow.session, ctx)
        return snapshot  # only once the block has committed

    async def _snapshot(self, session: AsyncSession, ctx: TenantContext) -> KeySnapshot:
        ref = await session.scalar(select(self._functions.tenant_kms_key_ref()))
        if not isinstance(ref, str):
            raise KeyUnavailableError("the tenant has no key reference in the catalog")
        keys = self._keys
        rows = await session.execute(
            select(keys.c.purpose, keys.c.key_version, keys.c.wrapped_key, keys.c.kms_key_arn, keys.c.status)
            .where(keys.c.tenant_id == ctx.tenant_id, keys.c.status.in_(("active", "decrypt_only")))
            .order_by(keys.c.purpose, keys.c.key_version)
        )
        return KeySnapshot(
            kms_key_ref=ref,
            keys=[
                WrappedKey(
                    purpose=cast(KeyPurpose, row.purpose),  # ck_tenant_data_keys_purpose
                    key_version=row.key_version,
                    wrapped_key=row.wrapped_key,
                    kms_key_arn=row.kms_key_arn,
                    status=cast(KeyStatus, row.status),  # the WHERE clause above
                )
                for row in rows
            ],
        )
