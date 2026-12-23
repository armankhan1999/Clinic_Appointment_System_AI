"""Whether a gateway account's webhooks have an approved route (platform.channel_routes, p001 and p004).

The route maps (`razorpay`, our gateway account id) to the tenant. Two SlotSense operators approve it
(P2-S03-AC6, CTL-30), so connecting writes none; until they do, the account's webhooks are not routed and the
status poller confirms its payments.
"""

import uuid

from sqlalchemy import Text, Uuid, column, func, literal, select
from sqlalchemy.ext.asyncio import AsyncSession


async def routed_tenant(
    session: AsyncSession, platform_schema: str, provider: str, gateway_account_id: uuid.UUID
) -> uuid.UUID | None:
    lookup = getattr(func, platform_schema).resolve_channel_route(
        literal(provider, Text), literal(str(gateway_account_id), Text)
    )
    found = lookup.table_valued(
        column("tenant_id", Uuid),
        column("branch_id", Uuid),
        column("db_cluster_id", Uuid),
        column("tenant_status", Text),
    )
    tenant: uuid.UUID | None = (await session.execute(select(found.c.tenant_id))).scalar()
    return tenant
