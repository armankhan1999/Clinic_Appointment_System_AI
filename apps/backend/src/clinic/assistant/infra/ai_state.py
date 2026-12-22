"""The tenant's AI switch and today's tokens, for `TenantAiGate` (P6-S08-T01; backend LLD 9.10).

One transaction, two reads: `platform.tenant_runtime_config` (the definer function the app role may call;
`tenant_controls` itself is not readable by it) and the sum of `ai_usage` tokens since midnight in the
tenant's time zone, on the database's clock. A tenant with no runtime row reads as AI off.
"""

from typing import Any

from sqlalchemy import Boolean, Select, column, func, select, text

from clinic.assistant.app.gate import TenantAiState
from clinic.assistant.infra.models import AiUsage
from clinic.shared.db.unit_of_work import SessionSource, UnitOfWork
from clinic.shared.tenancy import TenantContext


def runtime_query(platform_schema: str, ctx: TenantContext) -> Select[Any]:
    config = (
        getattr(func, platform_schema)
        .tenant_runtime_config(ctx.tenant_id)
        .table_valued(column("ai_enabled", Boolean), column("timezone"))
        .alias("config")
    )
    return select(config.c.ai_enabled, config.c.timezone)


class SqlAiStateStore:
    """Implements `assistant.app.gate.AiStateStore`."""

    def __init__(self, sessions: SessionSource, platform_schema: str) -> None:
        self._sessions = sessions
        self._schema = platform_schema

    async def read(self, ctx: TenantContext) -> TenantAiState:
        async with UnitOfWork(self._sessions, ctx) as uow:
            row = (await uow.session.execute(runtime_query(self._schema, ctx))).one_or_none()
            if row is None:
                return TenantAiState(ai_enabled=False, tokens_today=0)
            day_start = func.timezone(
                row.timezone, func.date_trunc("day", func.timezone(row.timezone, func.now()))
            )
            tokens = await uow.session.scalar(
                select(func.coalesce(func.sum(AiUsage.tokens_in + AiUsage.tokens_out), 0)).where(
                    AiUsage.created_at >= day_start
                )
            )
        return TenantAiState(ai_enabled=bool(row.ai_enabled), tokens_today=int(tokens or 0))


async def set_ai_enabled(
    uow: UnitOfWork, platform_schema: str, *, enabled: bool, reason: str | None, actor: str
) -> bool:
    """Switch AI for the tenant in context (`platform.set_tenant_ai_enabled`, p010); the value before."""
    statement = text(f"SELECT {platform_schema}.set_tenant_ai_enabled(:enabled, :reason, :actor)")
    before = await uow.session.scalar(statement, {"enabled": enabled, "reason": reason, "actor": actor})
    return bool(before)
