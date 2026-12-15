"""Channel routes and unrouted webhooks in the platform schema (P2-S03-T02; data LLD 2.5, 3.2)."""

from typing import Any

from sqlalchemy import Insert, Select, Text, Uuid, column, func, literal, select, table
from sqlalchemy.ext.asyncio import AsyncEngine

from clinic.channels.app.routing import ChannelKind, ChannelRoute


def route_query(schema: str, kind: ChannelKind, external_key: str) -> Select[Any]:
    """The lookup function of platform revision p001, which returns active routes only."""
    lookup = getattr(func, schema).resolve_channel_route(literal(kind, Text), literal(external_key, Text))
    found = lookup.table_valued(
        column("tenant_id", Uuid),
        column("branch_id", Uuid),
        column("db_cluster_id", Uuid),
        column("tenant_status", Text),
    )
    return select(found)


def record_statement(
    schema: str, kind: ChannelKind, external_key: str | None, event_type: str | None
) -> Insert:
    """The three columns the gateway role may insert; it may read none, so nothing is returned."""
    names = ("provider", "external_key", "event_type")
    rows = table("unrouted_webhooks", *(column(name, Text) for name in names), schema=schema)
    return rows.insert().values(dict(zip(names, (kind, external_key, event_type), strict=True)))


class SqlChannelRouteStore:
    """Implements `clinic.channels.app.routing.ChannelRouteStore`, one statement per transaction.

    `engine` reaches the shared cluster, the only one with a platform schema (data LLD 2.2), and carries no
    tenant-context guard: these statements run before the tenant is known and touch no tenant table.
    """

    def __init__(self, engine: AsyncEngine, platform_schema: str) -> None:
        self._engine = engine
        self._schema = platform_schema

    async def find_route(self, kind: ChannelKind, external_key: str) -> ChannelRoute | None:
        async with self._engine.connect() as conn:
            row = (await conn.execute(route_query(self._schema, kind, external_key))).one_or_none()
        if row is None:
            return None
        return ChannelRoute(
            tenant_id=row.tenant_id,
            branch_id=row.branch_id,
            db_cluster_id=row.db_cluster_id,
            tenant_status=row.tenant_status,
        )

    async def add_unrouted(self, kind: ChannelKind, external_key: str | None, event_type: str | None) -> None:
        async with self._engine.begin() as conn:
            await conn.execute(record_statement(self._schema, kind, external_key, event_type))
