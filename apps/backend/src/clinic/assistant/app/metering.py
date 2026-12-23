"""One `ai_usage` row and one `ai.usage_recorded` event per billed model call (P6-S07-T02, E10-S11-T02;
backend LLD 9.10; data LLD 3.8).

The row holds counts, the model and the call's outcome, never prompt or answer text. It is priced when the
versioned rate cards exist (`platform.provider_rate_cards`, E05-S07-T01): until then `price_table_version` is
`unpriced` and `cost_paise` 0, and the metering consumer that copies the row to `platform.usage_events` with
its price (E05-S07-T02) re-reads it by the id the event carries. A call that reported no tokens writes nothing
(P6-S07-AC2), so `failed_unbilled` is never written here.
"""

from __future__ import annotations

import uuid
from typing import Final

import structlog
from opentelemetry import trace

from clinic.assistant.contracts import AiGate, UsageRecord
from clinic.assistant.infra.models import AiUsage
from clinic.shared.db.unit_of_work import UnitOfWork
from clinic.shared.events import AI_USAGE_RECORDED
from clinic.shared.outbox import DomainEvent

log = structlog.get_logger(__name__)

UNPRICED: Final = "unpriced"
USAGE_EVENT: Final = "slotsense.ai.usage_recorded"


class AiUsageMeter:
    """Implements `assistant.contracts.UsageMeter`."""

    def __init__(self, gate: AiGate | None = None) -> None:
        # The day's token budget counts the call at once in this process; the gate reads the database's
        # total again within 30 s, which also brings in other processes' calls.
        self._gate = gate

    def record(self, uow: UnitOfWork, record: UsageRecord) -> uuid.UUID:
        if record.usage.total == 0:
            raise ValueError("a call that reported no tokens is not recorded (P6-S07-AC2)")
        usage_id = uuid.uuid7()
        uow.session.add(
            AiUsage(
                id=usage_id,
                agent_run_id=record.agent_run_id,
                purpose=record.purpose,
                provider=record.provider,
                model=record.model,
                region=record.region,
                tokens_in=record.usage.tokens_in,
                tokens_out=record.usage.tokens_out,
                cost_paise=0,
                price_table_version=UNPRICED,
                status=record.status,
                latency_ms=record.latency_ms,
                thread_id=record.thread_id,
            )
        )
        uow.outbox.add(
            DomainEvent.of(
                AI_USAGE_RECORDED,
                usage_id,
                {"ai_usage_id": usage_id, "purpose": record.purpose, "status": record.status},
            )
        )
        if self._gate is not None:
            self._gate.spent(uow.context.tenant_id, record.usage.total)
        # The same numbers in the trace, for it to match the ledger (E10-S11-AC2), with OpenTelemetry GenAI
        # attribute names: one event per call, as a turn makes several calls on one span. Without an SDK
        # (P5-S01) the span records nothing.
        trace.get_current_span().add_event(
            USAGE_EVENT,
            {
                "gen_ai.request.model": record.model,
                "gen_ai.usage.input_tokens": record.usage.tokens_in,
                "gen_ai.usage.output_tokens": record.usage.tokens_out,
                "slotsense.ai.purpose": record.purpose,
                "slotsense.ai.status": record.status,
                "slotsense.ai.latency_ms": record.latency_ms,
                "slotsense.ai_usage_id": str(usage_id),
                "slotsense.ai.prompt_version": record.prompt_version or "",
                "slotsense.agent_run_id": str(record.agent_run_id or ""),
            },
        )
        log.info(
            "ai_usage_recorded",
            purpose=record.purpose,
            status=record.status,
            model=record.model,
            tokens_in=record.usage.tokens_in,
            tokens_out=record.usage.tokens_out,
            latency_ms=record.latency_ms,
        )
        return usage_id
