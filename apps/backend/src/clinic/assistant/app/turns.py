"""One assistant turn per inbound message, from the agent-turns queue (E10-S01-T05; backend LLD 9.1, 9.4).

In order, for `message.received` (FIFO per conversation, so turns of one chat never overlap):

1. An `agent_runs` row keyed by the message id; a finished row means a redelivery, which is acknowledged.
2. The emergency filter over the hospital's and the branch's phrases, before anything else and whatever the
   state of the chat (staff own it, AI off): the approved emergency reply with the branch's casualty number
   and a staff alert (E10-S02-AC1). No model call.
3. Staff own the chat, or the assistant is off in the hospital's settings: nothing more; staff answer.
   Before that, a data request is logged with the compliance service, and on WhatsApp the privacy notice
   waits for 'I agree' before the assistant may ask anything (ChatPrivacy; E02-S04, E02-S02, D-93).
4. The chat graph within 25 s (E10-S02-T07): guards, deterministic taps or the model with tools.
5. The reply through the channel's reply path, model usage to the ledger, a staff ticket when the turn asks
   for one, `agent.turn_completed`. Any failure gives Phase 1's fallback text and a ticket.

The run holds the consumer's transaction open for the turn; model calls happen outside any row lock.
"""

from __future__ import annotations

import asyncio
import json
import time
import uuid
from collections.abc import Awaitable, Callable, Mapping
from dataclasses import replace
from datetime import datetime
from typing import TYPE_CHECKING, Any, Final

import structlog
from sqlalchemy import select
from sqlalchemy.dialects.postgresql import insert

from clinic.agent.tools import AgentServices, ToolRegistry
from clinic.assistant.app.locale import chat_default, reply_instruction, reply_language
from clinic.assistant.app.privacy import ChatPrivacy, Handled
from clinic.assistant.domain.settings import section_of
from clinic.assistant.graph.nodes import (
    ROUTE_NAMES,
    TurnContext,
    languages_offer,
    staff_button,
    text_for,
)
from clinic.assistant.graph.subgraphs import Route
from clinic.assistant.guards.emergency import emergency_reply, matched_phrase, phrase_code
from clinic.assistant.infra.checkpointer import thread_id
from clinic.assistant.infra.models import AgentRun
from clinic.assistant.infra.prompt_cohorts import ChosenPrompt, PromptCohorts
from clinic.assistant.infra.prompt_versions import PromptVersionIds
from clinic.assistant.prompts.registry import Prompt
from clinic.channels.app.alerts import raise_emergency
from clinic.channels.app.conversations import BODY
from clinic.channels.app.inbox import open_handoff
from clinic.channels.app.outbound import Outbound
from clinic.channels.infra.models import Conversation, Message
from clinic.db.models import ClinicSettings
from clinic.platform.app.texts import served_texts
from clinic.services.availability import utc_now
from clinic.services.clinic_settings import ClinicSettingsService
from clinic.shared.crypto import Crypto
from clinic.shared.db.unit_of_work import UnitOfWork
from clinic.shared.events import AGENT_TURN_COMPLETED, MESSAGE_RECEIVED
from clinic.shared.messaging.envelope import Envelope
from clinic.shared.messaging.subscriptions import Subscription
from clinic.shared.observability import safe_exception_fields
from clinic.shared.outbox import DomainEvent
from clinic.shared.ports import AuditWriter

if TYPE_CHECKING:
    from clinic.assistant.wiring import ModelServices  # wiring builds the runner

log = structlog.get_logger(__name__)

TURN_BUDGET_S: Final = 25.0
AGENT_TURNS: Final = "agent-turns"


class TurnRunner:
    def __init__(
        self,
        crypto: Crypto,
        audit: AuditWriter,
        outbound: Outbound,
        settings: ClinicSettingsService,
        models: ModelServices,
        graph: Any,
        services: AgentServices,
        registry: ToolRegistry,
        prompt: Prompt,
        *,
        clock: Callable[[], datetime] = utc_now,
        budget_s: float = TURN_BUDGET_S,
        routes: Callable[[], Awaitable[frozenset[Route]]] | None = None,
        route_prompts: Mapping[Route, Prompt] | None = None,
        prompt_ids: PromptVersionIds | None = None,
        cohorts: PromptCohorts | None = None,
        privacy: ChatPrivacy | None = None,
    ) -> None:
        self._crypto = crypto
        self._audit = audit
        self._outbound = outbound
        self._settings = settings
        self._models = models
        self._graph = graph
        self._services = services
        self._registry = registry
        self._prompt = prompt
        self._clock = clock
        self._budget_s = budget_s
        # The subgraphs the tenant's plan includes; every one when no plan source is given (tests).
        self._routes = routes
        # A subgraph with its own prompt (E10-S01-T06); the others use the booking prompt.
        self._route_prompts = dict(route_prompts or {})
        # agent_runs.prompt_version_id of a run the model answered: the route's prompt, else the booking one.
        self._prompt_ids = prompt_ids
        # The version of each prompt the tenant's rollout cohort runs (P6-S05-T02); else the shipped ones.
        self._cohorts = cohorts
        # Data requests and WhatsApp consent before the assistant (E02-S04-AC1, E02-S02-AC1); off in tests
        # that drive the graph alone.
        self._privacy = privacy

    def subscription(self) -> Subscription:
        return Subscription("assistant.turn", AGENT_TURNS, (MESSAGE_RECEIVED,), self.__call__)

    async def __call__(self, envelope: Envelope, uow: UnitOfWork) -> None:
        message_id = uuid.UUID(str(envelope.payload["message_id"]))
        session = uow.session
        message = await session.scalar(select(Message).where(Message.id == message_id))
        if message is None or message.direction != "inbound" or message.body_ct is None:
            return
        conversation = await session.get(Conversation, message.conversation_id)
        if conversation is None:
            return
        tenant_id = uow.context.tenant_id
        thread = thread_id(tenant_id, conversation.id)
        run_id = await self._claim_run(uow, message_id, conversation.id, thread)
        if run_id is None:
            log.info("agent_turn_duplicate", message_id=str(message_id))
            return
        keys = await self._crypto.keys(uow.context)
        body: dict[str, Any] = json.loads(keys.open_text(BODY, message.id, message.body_ct))
        text, action = str(body.get("text") or "").strip(), body.get("action")
        view = await self._settings.get(conversation.branch_id)
        now = self._clock()
        with structlog.contextvars.bound_contextvars(
            agent_run_id=str(run_id), conversation_id=str(conversation.id)
        ):
            if text and (phrase := matched_phrase(text, view.emergency_phrases)) is not None:
                await raise_emergency(uow, self._audit, conversation, phrase_code(phrase), now=now)
                language = (conversation.locale or view.default_language).split("-")[0]
                texts = await served_texts(session, language)
                await self._reply(uow, conversation, emergency_reply(view.emergency_number, language, texts))
                await self._finish(uow, run_id, conversation.id, "guard_blocked", "emergency", started=now)
                return
            settings_row = await session.scalar(select(ClinicSettings))
            assistant = section_of(settings_row.settings_doc if settings_row else {})
            default = chat_default(view.default_language, assistant.languages)
            if self._privacy is not None:
                asked = reply_language(
                    conversation.locale, text, enabled=assistant.languages, default=default
                )
                lang = asked.locale.split("-")[0]
                handled = await self._privacy.data_request(uow, conversation, text, action, lang, view.tz)
                if handled is not None:
                    await self._handled(uow, run_id, conversation, handled, now)
                    return
            if not conversation.ai_active or not assistant.enabled:
                owner = "staff_owned" if not conversation.ai_active else "assistant_off"
                await self._finish(uow, run_id, conversation.id, "completed", owner, started=now)
                return
            choice = reply_language(conversation.locale, text, enabled=assistant.languages, default=default)
            if conversation.locale != choice.locale:
                conversation.locale = choice.locale
            language = choice.locale.split("-")[0]
            texts = await served_texts(session, language)
            if self._privacy is not None:
                gated = await self._privacy.consent_gate(uow, conversation, action, language, texts)
                if gated is not None:
                    await self._handled(uow, run_id, conversation, gated, now)
                    return
            # Written in a language the hospital does not offer: say which it does (E10-S06-AC4).
            offer = languages_offer(choice.offer, language, texts) if choice.offer else None
            await self._turn(
                uow, run_id, conversation, thread, text, action, choice.locale, texts, offer, view, now
            )

    async def _turn(
        self,
        uow: UnitOfWork,
        run_id: uuid.UUID,
        conversation: Conversation,
        thread: str,
        text: str,
        action: object,
        locale: str,
        texts: Mapping[str, str],
        offer: str | None,
        view: Any,
        now: datetime,
    ) -> None:
        language = locale.split("-")[0]
        models = self._models
        if models.gateway is None:
            menu = text_for("menu", language, texts)
            menu = menu if offer is None else f"{offer}\n\n{menu}"
            await self._reply(uow, conversation, menu, staff_button(language, texts))
            await self._finish(uow, run_id, conversation.id, "completed", "not_configured", started=now)
            return
        patterns = await models.patterns.active(uow)
        routes = await self._routes() if self._routes is not None else ROUTE_NAMES
        defaults: dict[str, Prompt] = {"": self._prompt}
        for route, prompt in self._route_prompts.items():
            defaults[route] = prompt
        chosen = (
            await self._cohorts.choose(uow, defaults)
            if self._cohorts is not None
            else {name: ChosenPrompt(prompt, None) for name, prompt in defaults.items()}
        )
        main = chosen[""].prompt
        turn = TurnContext(
            patient_id=conversation.patient_id,
            request_id=str(run_id),
            language=language,
            locale=locale,
            system=self._system(main, view, locale, now),
            systems={
                route: self._system(pick.prompt, view, locale, now) for route, pick in chosen.items() if route
            },
            prompt_versions={route: pick.prompt.version_id for route, pick in chosen.items()},
            gateway=models.gateway,
            gate=models.gate,
            redactor=models.redactor(),
            patterns=patterns,
            routing=models.routing if models.cohorts is None else await models.cohorts.table(uow),
            registry=self._registry,
            services=self._services,
            temperature=main.front.temperature,
            thread_id=thread,
            now=now,
            text=text,
            routes=routes,
            texts=texts,
            phone=view.phone,
        )
        config = {"configurable": {"thread_id": thread, "turn": turn}}
        state_in = {"action": action if isinstance(action, str) else None, "language": language}
        started = time.perf_counter()
        try:
            async with asyncio.timeout(self._budget_s):
                state = await self._graph.ainvoke(state_in, config)
        except Exception as exc:  # the patient gets the fallback and a person; the error is logged
            log.error("agent_turn_failed", **safe_exception_fields(exc))
            turn.handoff_reason = "agent_failed"
            turn.reply = text_for("fallback", language, texts)
            state = {"buttons": [], "outcome": "failed", "guard": None}
        pick = chosen.get(turn.route or "") or chosen[""]
        version = pick.prompt.version_id
        for record in turn.usage:  # each call reaches the run, and so the prompt version and model
            models.meter.record(uow, replace(record, agent_run_id=run_id, prompt_version=version))
        reply = turn.reply or text_for("fallback", language, texts)
        if offer is not None:
            reply = f"{offer}\n\n{reply}"
        await self._reply(uow, conversation, reply, state.get("buttons") or [])
        if turn.handoff_reason is not None:
            await open_handoff(
                uow,
                self._audit,
                conversation.id,
                turn.handoff_reason,
                now=self._clock(),
                patient_id=conversation.patient_id,
            )
        guard = state.get("guard") or ""
        if state.get("outcome") == "failed":
            status = "failed"
        elif guard.startswith(("injection", "gate", "too_long")):
            status = "guard_blocked"
        else:
            status = "completed"
        await self._finish(
            uow,
            run_id,
            conversation.id,
            status,
            state.get("guard") or state.get("outcome") or "completed",
            started=now,
            model=turn.model,
            latency_ms=int((time.perf_counter() - started) * 1000),
            tokens=(sum(r.usage.tokens_in for r in turn.usage), sum(r.usage.tokens_out for r in turn.usage)),
            prompt_version_id=pick.version_id or await self._prompt_id(uow, pick.prompt),
        )

    async def _handled(
        self, uow: UnitOfWork, run_id: uuid.UUID, conversation: Conversation, handled: Handled, now: datetime
    ) -> None:
        for say in handled.replies:
            await self._reply(uow, conversation, say.text, say.buttons)
        await self._finish(uow, run_id, conversation.id, "completed", handled.outcome, started=now)

    async def _prompt_id(self, uow: UnitOfWork, prompt: Prompt) -> uuid.UUID | None:
        if self._prompt_ids is None:
            return None
        return await self._prompt_ids.id_of(uow, prompt)

    def _system(self, prompt: Prompt, view: Any, locale: str, now: datetime) -> str:
        local = now.astimezone(view.tz)
        base = prompt.render(
            clinic_name=view.clinic_name,
            today=f"{local:%A}, {local.date().isoformat()}",
            time_zone=str(view.tz),
            phone=view.phone,
        )
        return f"{base}\n\n{reply_instruction(locale)}"

    async def _claim_run(
        self, uow: UnitOfWork, message_id: uuid.UUID, conversation_id: uuid.UUID, thread: str
    ) -> uuid.UUID | None:
        run_id = uuid.uuid7()
        claimed = await uow.session.scalar(
            insert(AgentRun)
            .values(
                id=run_id,
                conversation_id=conversation_id,
                input_message_id=message_id,
                thread_id=thread,
                graph_name="supervisor",
                model="none",
            )
            .on_conflict_do_nothing(
                index_elements=["tenant_id", "input_message_id"],
                index_where=AgentRun.input_message_id.is_not(None),
            )
            .returning(AgentRun.id)
        )
        return claimed

    async def _reply(
        self,
        uow: UnitOfWork,
        conversation: Conversation,
        text: str,
        buttons: list[list[dict[str, str]]] | None = None,
    ) -> None:
        await self._outbound.reply(uow, conversation.id, text, sender_kind="agent", actions=buttons or ())

    async def _finish(
        self,
        uow: UnitOfWork,
        run_id: uuid.UUID,
        conversation_id: uuid.UUID,
        status: str,
        outcome: str,
        *,
        started: datetime,
        model: str | None = None,
        latency_ms: int | None = None,
        tokens: tuple[int, int] = (0, 0),
        prompt_version_id: uuid.UUID | None = None,
    ) -> None:
        run = await uow.session.get(AgentRun, run_id)
        if run is None:
            return
        run.status, run.guard_outcome = status, outcome[:100]
        run.prompt_version_id = prompt_version_id or run.prompt_version_id
        run.model = model or run.model
        run.tokens_in, run.tokens_out = tokens
        run.latency_ms = (
            latency_ms if latency_ms is not None else int((self._clock() - started).total_seconds() * 1000)
        )
        run.finished_at = self._clock()
        run.version += 1
        code = outcome.split(".", 1)[0][:40]
        uow.outbox.add(
            DomainEvent.of(
                AGENT_TURN_COMPLETED,
                run_id,
                {"agent_run_id": run_id, "conversation_id": conversation_id, "outcome": code},
            )
        )
        log.info(
            "agent_turn_completed", status=status, outcome=outcome, model=run.model, latency_ms=run.latency_ms
        )
