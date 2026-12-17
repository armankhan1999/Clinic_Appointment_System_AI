"""Plain tool-calling loop (AGT-14): the model chooses; code validates, executes and audits."""

from __future__ import annotations

import asyncio
import time
from collections.abc import Awaitable, Callable
from dataclasses import dataclass, replace
from typing import Any, Literal
from uuid import UUID

import structlog
from pydantic import ValidationError
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from clinic.agent.grounding import is_grounded, sources_from
from clinic.agent.llm import LLM, LlmTurn, LlmUnavailableError, ModelTurn, ToolCall, ToolResults, UserText
from clinic.agent.memory import ConversationMemory
from clinic.agent.prompt import SystemPrompt
from clinic.agent.tools import ToolContext, ToolRegistry, ToolResult
from clinic.assistant.prompts.routing import ModelRoute, RoutingTable
from clinic.domain.results import FAILURE_CODES, ResultCode
from clinic.observability import safe_exception_fields, tag_current_span
from clinic.services.audit import AuditService
from clinic.shared.db import tenant_session

log = structlog.get_logger(__name__)

type StopReason = Literal["reply", "limit", "llm_error", "ungrounded"]


@dataclass(frozen=True)
class AuditEntry:
    actor_id: str
    action: str
    args: dict[str, Any]
    result: str
    patient_id: UUID
    latency_ms: int
    request_id: str


@dataclass(frozen=True)
class AgentOutcome:
    text: str | None
    stopped: StopReason
    tool_calls_made: int
    tool_results: tuple[tuple[str, ToolResult], ...] = ()
    route: ModelRoute | None = None  # the model this turn ran on


type AuditWriter = Callable[[AuditEntry], Awaitable[None]]


class AgentLoop:
    def __init__(
        self,
        llm: LLM,
        registry: ToolRegistry,
        write_audit: AuditWriter,
        *,
        routing: RoutingTable,
        max_tool_calls: int = 5,
        budget_seconds: float = 8.0,
    ) -> None:
        self._llm = llm
        self._registry = registry
        self._write_audit = write_audit
        self._routing = routing
        self._max_tool_calls = max_tool_calls
        self._budget = budget_seconds

    async def run(
        self,
        ctx: ToolContext,
        memory: ConversationMemory,
        user_key: int,
        user_text: str,
        prompt: SystemPrompt,
    ) -> AgentOutcome:
        """The budget covers model calls, tool execution and audit writes together (E1-S1-AC3)."""
        started = time.perf_counter()
        route = self._choose_route(memory, user_key)
        tag_current_span(
            ai_task=route.task,
            ai_tier=route.tier,
            ai_model=route.model,
            ai_routing_version=str(route.routing_version),
        )
        try:
            async with asyncio.timeout(self._budget):
                outcome = await self._run(route, ctx, memory, user_key, user_text, prompt)
        except TimeoutError:
            log.warning("agent_budget_exhausted", budget_s=self._budget)
            outcome = AgentOutcome(None, "llm_error", 0)
        log.info(
            "agent_turn",
            task=route.task,
            tier=route.tier,
            model=route.model,
            routing_version=route.routing_version,
            prompt_version=prompt.version_id,
            outcome=outcome.stopped,
            tool_calls=outcome.tool_calls_made,
            duration_ms=int((time.perf_counter() - started) * 1000),
        )
        return replace(outcome, route=route)

    def _choose_route(self, memory: ConversationMemory, user_key: int) -> ModelRoute:
        """One model for the whole turn, chosen from what the tools returned, never from anyone's words."""
        rule = self._routing.patient_turn
        hard = memory.take_hard_turn(
            user_key,
            after_failed_tool_calls=rule.hard_after_failed_tool_calls,
            limit=rule.max_hard_turns_per_conversation,
        )
        return self._routing.route("patient_turn", "hard" if hard else "default")

    async def _run(
        self,
        route: ModelRoute,
        ctx: ToolContext,
        memory: ConversationMemory,
        user_key: int,
        user_text: str,
        prompt: SystemPrompt,
    ) -> AgentOutcome:
        exchange: list[Any] = [UserText(user_text)]
        calls_made = 0
        results_seen: list[tuple[str, ToolResult]] = []
        while True:
            turn = await self._generate(route, prompt, memory.history(user_key) + exchange)
            if turn is None:
                return AgentOutcome(None, "llm_error", calls_made, tuple(results_seen))
            exchange.append(ModelTurn(turn))
            if not turn.tool_calls:
                text = (turn.text or "").strip()
                if not text:
                    log.warning("agent_empty_reply")
                    return AgentOutcome(None, "llm_error", calls_made, tuple(results_seen))
                if not is_grounded(text, sources_from(memory.history(user_key) + exchange)):
                    # E2-S2-AC4: a time or fee with no tool evidence is never sent or remembered.
                    log.warning("grounding_failed", tool_calls=calls_made)
                    return AgentOutcome(None, "ungrounded", calls_made, tuple(results_seen))
                memory.append(user_key, exchange)
                return AgentOutcome(text, "reply", calls_made, tuple(results_seen))
            results: list[tuple[ToolCall, ToolResult]] = []
            for call in turn.tool_calls:
                if calls_made >= self._max_tool_calls:
                    log.warning("agent_tool_limit", limit=self._max_tool_calls)
                    return AgentOutcome(None, "limit", calls_made, tuple(results_seen))
                calls_made += 1
                result = await self._execute(route, ctx, call)
                if result.code in FAILURE_CODES:
                    memory.note_failed_tool_call(user_key)
                results.append((call, result))
                results_seen.append((call.name, result))
            exchange.append(ToolResults(results))

    async def _generate(
        self, route: ModelRoute, prompt: SystemPrompt, transcript: list[Any]
    ) -> LlmTurn | None:
        try:
            return await self._llm.generate(
                route=route,
                system=prompt.text,
                temperature=prompt.temperature,
                transcript=transcript,
                tools=self._registry.specs,
            )
        except LlmUnavailableError:
            return None

    async def _execute(self, route: ModelRoute, ctx: ToolContext, call: ToolCall) -> ToolResult:
        started = time.perf_counter()
        spec = self._registry.get(call.name)
        action = call.name if spec is not None else "unknown_tool"
        audit_args: dict[str, Any] = {}
        if spec is None:
            result = ToolResult(ResultCode.INVALID_ARGS, {"error": "unknown tool"})
        else:
            try:
                args = spec.args_model.model_validate(call.args)
            except ValidationError as exc:
                # Only declared field names reach the audit log: unexpected keys are model-invented text.
                known = set(spec.args_model.model_fields)
                audit_args = {
                    "invalid_fields": sorted(
                        {str(e["loc"][0]) for e in exc.errors() if e["loc"] and e["loc"][0] in known}
                    ),
                    "unexpected_fields": sum(1 for e in exc.errors() if e["type"] == "extra_forbidden"),
                }
                result = ToolResult(
                    ResultCode.INVALID_ARGS,
                    {
                        "errors": [
                            {"field": ".".join(map(str, e["loc"])), "problem": e["msg"]} for e in exc.errors()
                        ]
                    },
                )
            else:
                audit_args = args.model_dump(mode="json", exclude_none=True)
                try:
                    result = await spec.executor(ctx, args)
                except Exception as exc:
                    # The model gets a generic error; operators get the type and code location only.
                    log.error("tool_failed", tool=spec.name, **safe_exception_fields(exc))
                    result = ToolResult(
                        ResultCode.ERROR, {"error": "the tool failed, try again or offer staff help"}
                    )
        latency_ms = int((time.perf_counter() - started) * 1000)
        log.info("agent_tool_call", tool=action, result=result.code.value, latency_ms=latency_ms)
        try:
            await self._write_audit(
                AuditEntry(
                    actor_id=route.model,
                    action=action,
                    args=audit_args,
                    result=result.code.value,
                    patient_id=ctx.patient_id,
                    latency_ms=latency_ms,
                    request_id=ctx.request_id,
                )
            )
        except Exception as exc:  # the reply must not be lost; the failure is logged for operators
            log.error("audit_write_failed", tool=action, **safe_exception_fields(exc))
        return result


def db_audit_writer(session_factory: async_sessionmaker[AsyncSession]) -> AuditWriter:
    """Persist each tool call to audit_log in its own transaction (E7-S2-AC1)."""

    async def write(entry: AuditEntry) -> None:
        async with tenant_session(session_factory) as session:
            AuditService.record(
                session,
                actor_type="agent",
                actor_id=entry.actor_id,
                action=entry.action,
                args=entry.args,
                result=entry.result,
                patient_id=entry.patient_id,
                latency_ms=entry.latency_ms,
                request_id=entry.request_id,
            )

    return write
