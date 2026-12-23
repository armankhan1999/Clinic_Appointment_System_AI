"""One subgraph: Phase 1's tool loop as `call_model` and `run_tools` (E10-S01-T03, E10-S03-T01; LLD 9.3).

The loop's working set (the messages and the tool payloads) lives on the turn's context, never in the
checkpointed state, which keeps redacted text only (E10-S08-T06). A turn ends in one of three ways:

- the model answers in text: `outcome` "answer", checked by output_guard (grounding);
- code renders the reply from the last tool result: a staged write (the Confirm summary), free slots to pick
  from, or a list of doctors or appointments. This skips the second model call Phase 1 made to word them,
  so times and names come straight from SQL;
- the fifth tool call completes without an answer: the patient is asked to narrow the request or offered
  staff, and `assistant_tool_limit_hits_total` counts it (E10-S01-AC4).

Independent read tools asked for in one model turn run in parallel, each with its own timeout.
"""

from __future__ import annotations

import asyncio
import json
import secrets
import uuid
from collections.abc import Mapping
from datetime import UTC
from typing import Any, Final

import structlog
from langchain_core.runnables import RunnableConfig
from langgraph.graph import END, START, StateGraph
from langgraph.graph.state import CompiledStateGraph
from opentelemetry import metrics
from pydantic import ValidationError

from clinic.agent.grounding import UNTRUSTED_RESULTS
from clinic.agent.tools import ToolResult, tool_json_schema
from clinic.assistant.app.locale import reply_instruction, script_checked
from clinic.assistant.contracts import (
    ModelCallFailedError,
    ModelMessage,
    ModelRequest,
    ToolCall,
    ToolDeclaration,
    ToolResponse,
    ToolResponses,
    UsageRecord,
    UserMessage,
)
from clinic.assistant.graph.nodes import (
    PATIENT_TOOLS,
    PENDING_TTL,
    PICK,
    TOOL_TIMEOUT_S,
    SecondChangeError,
    TurnContext,
    _fixed,
    staff_button,
    text_for,
    tool_context,
    turn_of,
)
from clinic.assistant.graph.state import AssistantState, Exchange, Offer
from clinic.assistant.graph.subgraphs import SUBGRAPHS, TEST_BOOKING, Route
from clinic.assistant.guards.redaction import RedactionFailedError
from clinic.domain.results import FAILURE_CODES, ResultCode

log = structlog.get_logger(__name__)

MAX_TOOL_CALLS: Final = 5
READ_TOOLS: Final = frozenset(
    {
        "list_doctors",
        "check_availability",
        "list_my_appointments",
        "get_clinic_info",
        "search_knowledge",
        "get_fee",
    }
)
MAX_PICKS: Final = 3  # WhatsApp shows at most three reply buttons
MAX_LISTED: Final = 10

_limit_hits = metrics.get_meter(__name__).create_counter(
    "assistant_tool_limit_hits_total", description="Turns stopped at the fifth tool call, per subgraph."
)

LIST_TEXTS: Final[Mapping[str, Mapping[str, str]]] = {
    "en": {
        "slots": "Free times with {doctor} on {date}:",
        "slots_more": "Other times that day are free too: tell me the time you want and I will check it.",
        "slots_pick": "Tap a time to book it, or tell me another day.",
        "doctors": "These doctors are available:",
        "appointments": "Your upcoming appointments:",
        "appointments_next": "Tell me which one you would like to change or cancel.",
        "doctors_next": "Tell me the doctor and the day you would like.",
        "next_free": "next free {date}, {time} at {branch}",
        "limit": "I could not finish that in one go. Could you tell me a bit more exactly what you need, for "
        "example the doctor and the day? You can also talk to our staff.",
    },
    "hi": {
        "slots": "{doctor} के साथ {date} को खाली समय:",
        "slots_more": "उस दिन और समय भी खाली हैं: अपना समय बताइए, मैं देख लूँगा।",
        "slots_pick": "बुक करने के लिए समय पर टैप करें, या कोई और दिन बताइए।",
        "doctors": "ये डॉक्टर उपलब्ध हैं:",
        "appointments": "आपकी आने वाली अपॉइंटमेंट:",
        "appointments_next": "बताइए आप कौन सी बदलना या रद्द करना चाहते हैं।",
        "doctors_next": "बताइए आप किस डॉक्टर से और किस दिन मिलना चाहते हैं।",
        "next_free": "अगला खाली समय {date}, {time}, {branch}",
        "limit": "मैं यह एक बार में पूरा नहीं कर सका। कृपया थोड़ा और साफ़ बताइए, जैसे डॉक्टर और दिन। आप हमारे "
        "कर्मचारी से भी बात कर सकते हैं।",
    },
}


def list_text(key: str, language: str) -> str:
    return LIST_TEXTS.get(language, LIST_TEXTS["en"]).get(key) or LIST_TEXTS["en"][key]


def build_subgraph(name: Route) -> CompiledStateGraph[Any, Any, Any, Any]:
    graph = StateGraph(AssistantState)

    async def call_model(state: AssistantState, config: RunnableConfig) -> dict[str, Any]:
        turn = turn_of(config)
        counts = _choose_tier(state, turn)
        return {**counts, **await _call_model(name, state, turn)}

    async def run_tools(state: AssistantState, config: RunnableConfig) -> dict[str, Any]:
        turn = turn_of(config)
        before = turn.failed_tool_calls
        update = await _run_tools(name, turn)
        if failed := turn.failed_tool_calls - before:
            update = {**update, "failed_tools": (state.get("failed_tools") or 0) + failed}
        return update

    graph.add_node("call_model", call_model)
    graph.add_node("run_tools", run_tools)
    graph.add_edge(START, "call_model")
    graph.add_conditional_edges(
        "call_model",
        lambda s: "tools" if s.get("outcome") == "tools" else "done",
        {"tools": "run_tools", "done": END},
    )
    graph.add_conditional_edges(
        "run_tools",
        lambda s: "model" if s.get("outcome") == "tools" else "done",
        {"model": "call_model", "done": END},
    )
    return graph.compile()


def _choose_tier(state: AssistantState, turn: TurnContext) -> dict[str, int]:
    """The turn's model, once, from what the tools returned and never from anyone's words (E10-S03-AC1):
    the larger one after enough failed tool calls, at most a set number of turns per conversation. Taking it
    starts the count again, so a hard turn that fails too does not keep the conversation on it."""
    if turn.tier is not None:
        return {}
    rule = turn.routing.patient_turn
    failed, hard = state.get("failed_tools") or 0, state.get("hard_turns") or 0
    if failed >= rule.hard_after_failed_tool_calls and hard < rule.max_hard_turns_per_conversation:
        turn.tier = "hard"
        return {"failed_tools": 0, "hard_turns": hard + 1}
    turn.tier = "default"
    return {}


async def _call_model(name: Route, state: AssistantState, turn: TurnContext) -> dict[str, Any]:
    test = name == "knowledge" and turn.redacted is None and TEST_BOOKING.search(turn.text)
    if test and (handled := await _test_booking(turn)) is not None:
        return handled
    if turn.redacted is None:
        try:
            turn.redacted = await turn.redactor.redact(
                turn.text, tenant_id=_tenant_of(turn), patterns=turn.patterns
            )
        except RedactionFailedError as exc:
            log.warning("turn_redaction_failed", reason=exc.reason)
            turn.handoff_reason = "agent_failed"
            return _fixed("fallback", turn, guard="redaction_failed")
        for exchange in state.get("exchanges") or []:
            turn.messages += [UserMessage(exchange["user"]), ModelMessage(exchange["reply"])]
        turn.messages.append(UserMessage(turn.redacted.text))
    tier = turn.tier or "default"
    route = turn.routing.route("patient_turn", tier)
    turn.model = route.model
    system = turn.systems.get(name, turn.system)
    if turn.language_retry:
        system += "\n\n" + reply_instruction(turn.reply_locale, strict=True)
    try:
        reply = await turn.gateway.generate(
            ModelRequest(
                route,
                system,
                tuple(turn.messages),
                tools=_declarations(name, turn),
                temperature=turn.temperature,
                fallback=turn.routing.fallback("patient_turn", tier),
            )
        )
    except ModelCallFailedError as failure:
        if (record := UsageRecord.of_failure(failure, "chat", thread_id=turn.thread_id)) is not None:
            turn.usage.append(record)
        log.warning("turn_model_failed", reason=failure.reason, subgraph=name)
        if failure.reason == "circuit_open":
            # No model can take turns now: menu mode with the hospital's phone, as when AI is off
            # (P6-S02-AC4). The patient chooses a person; nobody is called in for every message meanwhile.
            turn.reply = text_for("unavailable", turn.language, turn.texts).replace("{phone}", turn.phone)
            return {
                "outcome": "fixed",
                "guard": "model.circuit_open",
                "buttons": staff_button(turn.language, turn.texts),
            }
        turn.handoff_reason = "agent_failed"
        return _fixed("fallback", turn, guard=f"model.{failure.reason}")
    turn.model = reply.model  # the fallback model's name when it answered instead
    if (record := UsageRecord.of_reply(reply, "chat", thread_id=turn.thread_id)) is not None:
        turn.usage.append(record)
    message = reply.message
    if not message.tool_calls:
        answer = (message.text or "").strip()
        wrong = answer and not script_checked(turn.reply_locale, turn.redacted.restore(answer))
        if wrong and not turn.language_retry:  # output guard step 5: one stricter try (E10-S05-AC1)
            turn.language_retry = True
            log.info("reply_language_retry", subgraph=name, locale=turn.reply_locale)
            return await _call_model(name, state, turn)
        turn.answer = answer
        return {"outcome": "answer", "guard": None}
    turn.messages.append(message)
    turn.requested = message.tool_calls
    return {"outcome": "tools", "guard": None}


async def _run_tools(name: Route, turn: TurnContext) -> dict[str, Any]:
    room = MAX_TOOL_CALLS - turn.calls
    batch, turn.requested = turn.requested[:room], ()
    turn.calls += len(batch)
    reads = [i for i, call in enumerate(batch) if call.name in READ_TOOLS]
    done = await asyncio.gather(*(_execute(name, turn, batch[i]) for i in reads))
    results: dict[int, ToolResult] = dict(zip(reads, done, strict=True))
    for i, call in enumerate(batch):  # a write is staged after the reads it may depend on, one at a time
        if i not in results:
            results[i] = await _execute(name, turn, call)
    turn.failed_tool_calls += sum(1 for result in results.values() if result.code in FAILURE_CODES)
    responses = []
    for i, call in enumerate(batch):
        payload = results[i].payload()
        if call.name == "search_knowledge":
            # Passages never ground a time or an amount (ADR-215); their sources are cited by code.
            turn.citations += [p["source"] for p in results[i].data.get("passages", [])]
        elif results[i].code not in UNTRUSTED_RESULTS:  # an error echoing the model's words grounds nothing
            turn.evidence.append(json.dumps(payload, ensure_ascii=False, default=str))
        responses.append(ToolResponse(call, payload))
    turn.messages.append(ToolResponses(tuple(responses)))
    if turn.staged is not None:
        return {"outcome": "answer", "guard": None}  # output_guard renders the Confirm summary from it
    if batch and (rendered := _render_list(turn, batch[-1], results[len(batch) - 1])) is not None:
        return rendered
    if turn.calls >= MAX_TOOL_CALLS:
        _limit_hits.add(1, {"subgraph": name})
        log.warning("agent_tool_limit", limit=MAX_TOOL_CALLS, subgraph=name)
        turn.reply = list_text("limit", turn.language)
        return {"outcome": "fixed", "guard": "tool_limit", "buttons": staff_button(turn.language, turn.texts)}
    return {"outcome": "tools", "guard": None}


async def _test_booking(turn: TurnContext) -> dict[str, Any] | None:
    """A test or health-check package to book: its approved preparation with the source, rendered by code,
    and a handoff to staff, for tests are not booked by chat in R1 (E10-S04-AC6). No model call and nothing
    staged. None when redaction fails or there is no search; the model path then answers."""
    knowledge = turn.services.knowledge
    if knowledge is None:
        return None
    try:
        turn.redacted = await turn.redactor.redact(
            turn.text, tenant_id=_tenant_of(turn), patterns=turn.patterns
        )
    except RedactionFailedError:
        return None
    passages = await knowledge.search(turn.redacted.text, locale=turn.language)
    turn.handoff_reason = "patient_requested"
    lines = (
        [passages[0].text, "", text_for("source", turn.language, turn.texts) + passages[0].title]
        if passages
        else []
    )
    turn.reply = "\n".join(
        [*lines, *([""] if lines else []), text_for("test_handoff", turn.language, turn.texts)]
    )
    memo = (
        f"Test booking handed to staff; preparation quoted from {passages[0].title}."
        if passages
        else ("Test booking handed to staff; no preparation item found.")
    )
    return {
        "outcome": "rendered",
        "guard": "test_handoff",
        "buttons": [],
        "exchanges": [Exchange(user=turn.redacted.text, reply=memo)],
    }


def _tenant_of(turn: TurnContext) -> uuid.UUID:
    return uuid.UUID(turn.thread_id.split(":", 1)[0])


def _allowed(name: Route, turn: TurnContext, tool: str) -> bool:
    return tool in SUBGRAPHS[name].tools and (turn.patient_id is not None or tool not in PATIENT_TOOLS)


def _declarations(name: Route, turn: TurnContext) -> tuple[ToolDeclaration, ...]:
    return tuple(
        ToolDeclaration(spec.name, spec.description, tool_json_schema(spec.args_model))
        for spec in turn.registry.specs
        if _allowed(name, turn, spec.name)
    )


async def _execute(name: Route, turn: TurnContext, call: ToolCall) -> ToolResult:
    spec = turn.registry.get(call.name)
    if spec is None or not _allowed(name, turn, call.name):
        return ToolResult(ResultCode.INVALID_ARGS, {"problem": "There is no such tool."})
    if call.name == "handoff_to_staff":
        turn.handoff_reason = "patient_requested"
        return ToolResult(
            ResultCode.CREATED, {"next_step": "Tell the patient a member of staff will reply here."}
        )
    try:
        args = spec.args_model.model_validate(dict(call.args))
    except ValidationError:
        return ToolResult(ResultCode.INVALID_ARGS, {"problem": "The arguments were not valid."})
    context = tool_context(turn)
    try:
        return await asyncio.wait_for(spec.executor(context, args), timeout=TOOL_TIMEOUT_S)
    except SecondChangeError:
        return ToolResult(
            ResultCode.INVALID_ARGS,
            {"problem": "One change already waits for the patient's confirmation. Ask about that one first."},
        )
    except TimeoutError:
        return ToolResult(ResultCode.ERROR, {"problem": "The system did not answer in time."})


def _render_list(turn: TurnContext, call: ToolCall, result: ToolResult) -> dict[str, Any] | None:
    """A reply rendered by code from a list the patient picks from; None when the model should go on."""
    data, language = result.data, turn.language
    if call.name == "check_availability" and result.code is ResultCode.OK and data.get("slots"):
        if "requested_slot" in data or "requested_time_free" in data:
            return None  # the patient named a time: the model books it or offers another
        slots: list[dict[str, str]] = data["slots"]
        lines = [
            list_text("slots", language).format(doctor=data.get("doctor", ""), date=data.get("date", ""))
        ]
        lines += [f"• {slot['time']}" for slot in slots]
        if data.get("more_free_slots"):
            lines.append(list_text("slots_more", language))
        doctor_id = str(call.args.get("doctor_id", ""))
        buttons: list[list[dict[str, str]]] = []
        update: dict[str, Any] = {}
        if turn.patient_id is not None and _is_uuid(doctor_id):
            token = secrets.token_urlsafe(6)
            picks = slots[:MAX_PICKS]
            buttons = [
                [
                    {"label": slot["time"], "payload": f"{PICK}{token}:{index}"}
                    for index, slot in enumerate(picks)
                ]
            ]
            update["offer"] = Offer(
                token=token,
                kind="slot",
                options=[{"doctor_id": doctor_id, "slot_start": slot["slot_start"]} for slot in picks],
                expires_at=(turn.now + PENDING_TTL).astimezone(UTC).isoformat(),
            )
            lines.append(list_text("slots_pick", language))
        # The model reads the slot_start values next turn, so "10:30 please" books the listed slot.
        memo = f"{lines[0]} " + "; ".join(
            f"{s['time']} (slot_start {s['slot_start']}, doctor_id {doctor_id})" for s in slots
        )
        return _rendered(turn, "\n".join(lines), memo, buttons, update)
    if call.name == "list_doctors" and result.code is ResultCode.OK and data.get("doctors"):
        doctors: list[dict[str, Any]] = data["doctors"][:MAX_LISTED]
        lines = [list_text("doctors", language)]
        lines += [_doctor_line(d, language) for d in doctors]
        lines.append(list_text("doctors_next", language))
        memo = "Doctors listed: " + "; ".join(
            f"{d['name']} ({d.get('specialty') or d.get('department') or ''}, doctor_id {d['doctor_id']})"
            for d in doctors
        )
        return _rendered(turn, "\n".join(lines), memo, [], {})
    if call.name == "list_my_appointments" and result.code is ResultCode.OK and data.get("appointments"):
        appointments: list[dict[str, Any]] = data["appointments"][:MAX_LISTED]
        lines = [list_text("appointments", language)]
        lines += [
            f"• {a.get('reference', '')}: {a.get('doctor', '')}, {a.get('date', '')} {a.get('time', '')}"
            for a in appointments
        ]
        lines.append(list_text("appointments_next", language))
        memo = "Appointments listed: " + json.dumps(appointments, ensure_ascii=False, default=str)
        return _rendered(turn, "\n".join(lines), memo, [], {})
    return None


def _doctor_line(doctor: Mapping[str, Any], language: str) -> str:
    """One directory doctor: a field the hospital hides is None and is left out."""
    parts = [str(doctor["name"])]
    if about := doctor.get("specialty") or doctor.get("department"):
        parts.append(str(about))
    line = "• " + ", ".join(parts)
    if free := doctor.get("next_free"):
        line += f" ({list_text('next_free', language).format(**free)})"
    return line


def _rendered(
    turn: TurnContext, reply: str, memo: str, buttons: list[list[dict[str, str]]], update: dict[str, Any]
) -> dict[str, Any]:
    turn.reply = reply
    user = turn.redacted.text if turn.redacted is not None else ""
    return {
        "outcome": "rendered",
        "guard": "rendered",
        "buttons": buttons,
        "exchanges": [Exchange(user=user, reply=memo)],
        **update,
    }


def _is_uuid(value: str) -> bool:
    try:
        uuid.UUID(value)
    except ValueError:
        return False
    return True
