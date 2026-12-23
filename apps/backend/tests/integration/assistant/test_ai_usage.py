"""Every model call of a turn is one `ai_usage` row, and the trace carries the same numbers (E10-S11-T02;
E10-S11-AC2; P6-S07-AC2).

A turn of two model calls (a tool call, then the answer) runs through the real turn runner and meter on the
test database, under a span that keeps what it is given. Each row must match one usage event of the span,
call for call, and each row has its `ai.usage_recorded` event in the outbox.
"""

import uuid
from collections.abc import Mapping, Sequence
from datetime import UTC, datetime, timedelta

import pytest
from opentelemetry import trace
from opentelemetry.trace import INVALID_SPAN_CONTEXT, NonRecordingSpan
from opentelemetry.util.types import Attributes
from sqlalchemy import select, text
from sqlalchemy.ext.asyncio import AsyncEngine, AsyncSession, async_sessionmaker

from clinic.assistant.app.metering import USAGE_EVENT
from clinic.assistant.contracts import ModelMessage, ToolCall
from clinic.assistant.infra.models import AgentRun, AiUsage
from clinic.config import Settings
from clinic.db.models import OutboxEvent
from clinic.identity.app.access import Access, RoleGrant, StaffPrincipal
from clinic.shared.db.unit_of_work import UnitOfWork
from clinic.shared.events import AI_USAGE_RECORDED
from clinic.shared.tenancy import TENANT_1_ID, TenantContext, current_tenant, tenant_scope
from tests.unit.assistant.test_chat_graph import Gate, Script

from ..conftest import TEST_ACTOR
from ..test_ai_switch import services
from ..test_assistant_turns import enable_assistant, handle, inbound, runner, setup
from ..test_consent_at_send import World
from ..test_identity_tables import add_tenant_b
from ..test_tenant_foundation import TENANT_B_ID, schema_tx

__all__ = ["setup"]

pytestmark = pytest.mark.usefixtures("clean_db")


class KeptSpan(NonRecordingSpan):
    """The current span of the turn, keeping the events it is given."""

    def __init__(self) -> None:
        super().__init__(INVALID_SPAN_CONTEXT)
        self.events: list[tuple[str, Mapping[str, object]]] = []

    def add_event(self, name: str, attributes: Attributes = None, timestamp: int | None = None) -> None:
        self.events.append((name, dict(attributes or {})))


async def usage_rows(w: World) -> Sequence[AiUsage]:
    async with UnitOfWork(w.factory, current_tenant()) as uow:
        found = await uow.session.scalars(select(AiUsage).order_by(AiUsage.id))
        return list(found)


async def announced(w: World) -> set[str]:
    async with UnitOfWork(w.factory, current_tenant()) as uow:
        usage = select(OutboxEvent).where(OutboxEvent.event_type == AI_USAGE_RECORDED.type)
        rows = await uow.session.scalars(usage)
        return {str(row.payload["ai_usage_id"]) for row in rows}


async def test_ac2_each_model_call_is_one_row_that_matches_its_trace_event(
    setup: tuple[World, uuid.UUID],
) -> None:
    w, conversation = setup
    await enable_assistant(w)
    gateway = Script(
        ModelMessage(None, (ToolCall("c1", "list_doctors", {}),)),
        ModelMessage("We are open from 9 AM."),
    )
    span = KeptSpan()
    with trace.use_span(span):
        await handle(w, runner(w, gateway, Gate()), await inbound(w, conversation, "When do you open?"))

    rows = await usage_rows(w)
    assert len(gateway.requests) == 2
    assert [(row.purpose, row.status, row.tokens_in, row.tokens_out) for row in rows] == [
        ("chat", "ok", 120, 30),
        ("chat", "ok", 120, 30),
    ]
    assert all(row.thread_id and row.thread_id.endswith(str(conversation)) for row in rows)
    # P6-S05-AC4: each row reaches its run, which names the prompt version and model.
    async with UnitOfWork(w.factory, current_tenant()) as uow:
        run_ids = list(await uow.session.scalars(select(AgentRun.id)))
    assert len(run_ids) == 1
    assert {row.agent_run_id for row in rows} == set(run_ids)
    events = [attributes for name, attributes in span.events if name == USAGE_EVENT]
    assert [
        {
            "gen_ai.request.model": row.model,
            "gen_ai.usage.input_tokens": row.tokens_in,
            "gen_ai.usage.output_tokens": row.tokens_out,
            "slotsense.ai.purpose": row.purpose,
            "slotsense.ai.status": row.status,
            "slotsense.ai.latency_ms": row.latency_ms,
            "slotsense.ai_usage_id": str(row.id),
            "slotsense.ai.prompt_version": "booking.v001",
            "slotsense.agent_run_id": str(run_ids[0]),
        }
        for row in rows
    ] == events
    assert await announced(w) == {str(row.id) for row in rows}


async def test_ac5_usage_is_read_through_rls_alone_and_shows_no_other_tenants_rows(
    settings: Settings, migrator_engine: AsyncEngine, session_factory: async_sessionmaker[AsyncSession]
) -> None:
    """E10-S11-AC5 (CTL-19, CTL-15): `AssistantAdmin.usage` has no tenant filter of its own, so this is the
    "service-layer filter removed" case: the tenant comes from the session and RLS returns only its rows."""
    schema = settings.db_test_schema
    await add_tenant_b(migrator_engine, schema)
    for tenant, tokens in ((TENANT_1_ID, 7), (TENANT_B_ID, 900)):
        async with schema_tx(migrator_engine, schema, tenant) as conn:
            await conn.execute(
                text(
                    "insert into ai_usage (tenant_id, purpose, model, price_table_version, tokens_in) "
                    "values (:t, 'chat', 'test-model', 'test', :n)"
                ),
                {"t": tenant, "n": tokens},
            )
    admin, _, _ = services(settings, session_factory)
    today = datetime.now(UTC).date()
    for tenant, tokens in ((TENANT_1_ID, 7), (TENANT_B_ID, 900)):
        context = TenantContext(tenant_id=tenant, actor=TEST_ACTOR, source="staff", request_id="req-usage")
        with tenant_scope(context):
            reader = StaffPrincipal(
                uuid.uuid7(), "fin", "Finance Manager", "admin", uuid.uuid7(), tenant,
                Access([RoleGrant("finance_manager", frozenset({"assistant.usage.read"}), None)]),
            )  # fmt: skip
            rows = await admin.usage(reader, today - timedelta(days=1), today + timedelta(days=1))
        assert [(row.calls, row.tokens_in) for row in rows] == [(1, tokens)], tenant
