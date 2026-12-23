"""Model calls outside the chat graph, between both guards (E10-S02-T05; backend LLD 9.3, 9.4).

`GuardedAiTasks` implements `assistant.contracts.AiTasks`. In order, each step ending the task when it says
no: no model configured; the emergency filter over patient text; the AI gate (switch, per-minute calls, daily
tokens); redaction, failing closed; the model call with its route's time limit and one retry; the grounding
check on the answer with the placeholders restored. Every billed call writes its `ai_usage` row, also when
the answer is then refused. Nothing here sends anything: the caller decides what a person sees.
"""

from __future__ import annotations

import uuid
from collections.abc import Callable
from dataclasses import replace

import structlog

from clinic.assistant.contracts import (
    AiGate,
    AiTask,
    AiTaskInput,
    AiTaskOutcome,
    AiTaskResult,
    ModelCallFailedError,
    ModelGateway,
    ModelRequest,
    UsageMeter,
    UsageRecord,
    UserMessage,
)
from clinic.assistant.guards.emergency import matched_phrase
from clinic.assistant.guards.redaction import RedactionFailedError, Redactor
from clinic.assistant.infra.presidio import TenantPatterns
from clinic.assistant.infra.routing_cohorts import RoutingCohorts
from clinic.assistant.prompts.routing import RoutingTable
from clinic.shared.db.unit_of_work import SessionSource, UnitOfWork
from clinic.shared.tenancy import current_tenant

log = structlog.get_logger(__name__)


class GuardedAiTasks:
    def __init__(
        self,
        sessions: SessionSource,
        gateway: ModelGateway | None,
        gate: AiGate,
        redactor: Callable[[], Redactor],
        meter: UsageMeter,
        routing: RoutingTable,
        patterns: TenantPatterns | None = None,
        *,
        cohorts: RoutingCohorts | None = None,
    ) -> None:
        self._sessions = sessions
        self._gateway = gateway
        self._gate = gate
        self._redactor = redactor
        self._meter = meter
        self._routing = routing
        self._cohorts = cohorts  # the tenant's routing version (P6-S02-T03), like the chat's
        self._patterns = patterns or TenantPatterns()

    async def run(self, task: AiTask, inputs: AiTaskInput) -> AiTaskResult:
        with structlog.contextvars.bound_contextvars(ai_task=task.name):
            result = await self._run(task, inputs)
            log.info("ai_task_finished", outcome=result.outcome)
            return result

    async def _run(self, task: AiTask, inputs: AiTaskInput) -> AiTaskResult:
        if self._gateway is None:
            return AiTaskResult("not_configured")
        if task.patient_text and matched_phrase(inputs.text, inputs.emergency_phrases) is not None:
            return AiTaskResult("emergency")
        admission = await self._gate.admit()
        if admission.refusal is not None:
            return AiTaskResult(admission.refusal)
        ctx = current_tenant()
        async with UnitOfWork(self._sessions, ctx) as uow:
            patterns = await self._patterns.active(uow)
            routing = self._routing if self._cohorts is None else await self._cohorts.table(uow)
        try:
            redacted = await self._redactor().redact(
                inputs.text, tenant_id=ctx.tenant_id, allow_names=task.allow_names, patterns=patterns
            )
        except RedactionFailedError as exc:
            log.warning("ai_task_redaction_failed", reason=exc.reason)
            return AiTaskResult("redaction_failed")
        request = ModelRequest(
            route=routing.route(task.route, "default"),
            system=task.system,
            messages=(UserMessage(redacted.text),),
        )
        version = task.prompt_version
        try:
            reply = await self._gateway.generate(request)
        except ModelCallFailedError as failure:
            failed = UsageRecord.of_failure(failure, task.purpose, thread_id=inputs.thread_id)
            await self._record(failed and replace(failed, prompt_version=version))
            log.warning("ai_task_model_failed", failure=failure.reason)
            return AiTaskResult("model_unavailable", model=failure.model, prompt_version=version)
        record = UsageRecord.of_reply(reply, task.purpose, thread_id=inputs.thread_id)
        usage_id = await self._record(record and replace(record, prompt_version=version))
        answer = (reply.message.text or "").strip()
        outcome: AiTaskOutcome = "ok"
        restored = redacted.restore(answer)
        if not answer or redacted.leaks(answer) or not task.grounding(restored, inputs.evidence):
            outcome = "ungrounded"
        return AiTaskResult(
            outcome,
            text=restored if outcome == "ok" else None,
            usage_id=usage_id,
            model=reply.model,
            prompt_version=version,
        )

    async def _record(self, record: UsageRecord | None) -> uuid.UUID | None:
        if record is None:
            return None
        async with UnitOfWork(self._sessions, current_tenant()) as uow:
            return self._meter.record(uow, record)
