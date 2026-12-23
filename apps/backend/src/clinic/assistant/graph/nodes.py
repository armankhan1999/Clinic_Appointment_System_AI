"""The nodes of the chat graph (E10-S01-T02..T04, E10-S02-T03, T06, T07, E10-S03-T02; backend LLD 9.2, 9.4).

Every node reads the turn's services from `config["configurable"]["turn"]`, a `TurnContext` that is never
checkpointed. Identity comes only from it: the conversation's patient, never from model output (E10-S01-T04).

- input_guard: the injection screen and the AI gate. The emergency filter runs before the graph, in the
  turn runner, so it also covers chats staff own and tenants with AI off.
- deterministic: button taps; no model call (E10-S03-T02). Confirm carries out the staged change.
- agent: the Phase 1 loop on the model gateway: redacted input, at most five tool calls, booking writes
  staged for the patient's Confirm tap.
- output_guard: the grounding check on the model's answer with its placeholders restored; a time or an
  amount no tool returned never reaches the patient (E10-S02-AC3).
"""

from __future__ import annotations

import asyncio
import json
import secrets
import uuid
from collections.abc import Mapping, Sequence
from dataclasses import dataclass, field
from datetime import UTC, datetime, timedelta
from typing import Any, Final, cast

import structlog
from langchain_core.runnables import RunnableConfig
from pydantic import ValidationError

from clinic.agent.grounding import UNTRUSTED_RESULTS, is_grounded
from clinic.agent.pending import PendingAction, PendingKind
from clinic.agent.tools import AgentServices, ToolContext, ToolRegistry, ToolResult, tool_json_schema
from clinic.assistant.contracts import (
    AiGate,
    ModelCallFailedError,
    ModelGateway,
    ModelMessage,
    ModelRequest,
    ToolCall,
    ToolDeclaration,
    ToolResponse,
    ToolResponses,
    UsageRecord,
    UserMessage,
)
from clinic.assistant.graph.state import AssistantState, Exchange, Pending
from clinic.assistant.guards.injection import screen
from clinic.assistant.guards.redaction import IdentifierPattern, Redacted, RedactionFailedError, Redactor
from clinic.assistant.prompts.routing import RoutingTable
from clinic.domain.results import ResultCode
from clinic.domain.slots import format_date_long, format_time_12h

log = structlog.get_logger(__name__)

MAX_TOOL_CALLS: Final = 5
MAX_INPUT_CHARS: Final = 2_000
MAX_REPLY_CHARS: Final = 3_500
TOOL_TIMEOUT_S: Final = 2.5  # backend LLD 10 (Proposed): one internal tool call
PENDING_TTL: Final = timedelta(minutes=10)
# Tools that act for a known patient; an unlinked contact gets the others only.
PATIENT_TOOLS: Final = frozenset(
    {"book_appointment", "list_my_appointments", "reschedule_appointment", "cancel_appointment"}
)

CONFIRM, CHANGE, HANDOFF = "v1:confirm:", "v1:change:", "v1:handoff:staff"

TEXTS: Final[Mapping[str, Mapping[str, str]]] = {
    "en": {
        "fallback": "Sorry, something went wrong on our side. A member of our staff will reply here soon.",
        "blocked": "I can only help with appointments and questions about the hospital. A member of our "
        "staff can also help you here.",
        "menu": "Our assistant is not available right now. Tap 'Talk to staff' and a member of our staff "
        "will reply here.",
        "too_long": "Your message is too long. Please keep it under 2,000 characters.",
        "handoff": "Thank you. A member of our staff will reply here soon.",
        "change": "No problem. Tell me what you would like to change.",
        "expired": "That button has expired. Please tell me what you need.",
        "confirm": "Confirm",
        "edit": "Change",
        "staff": "Talk to staff",
    },
    "hi": {
        "fallback": "क्षमा करें, हमारी ओर से कुछ गड़बड़ हुई। हमारे कर्मचारी जल्द ही यहाँ जवाब देंगे।",
        "blocked": "मैं केवल अपॉइंटमेंट और अस्पताल से जुड़े सवालों में मदद कर सकता हूँ। हमारे कर्मचारी भी यहाँ मदद कर सकते हैं।",
        "menu": "हमारा सहायक अभी उपलब्ध नहीं है। 'कर्मचारी से बात करें' पर टैप करें, हमारे कर्मचारी यहाँ जवाब देंगे।",
        "too_long": "आपका संदेश बहुत लंबा है। कृपया 2,000 अक्षरों से कम लिखें।",
        "handoff": "धन्यवाद। हमारे कर्मचारी जल्द ही यहाँ जवाब देंगे।",
        "change": "ठीक है। बताइए आप क्या बदलना चाहते हैं।",
        "expired": "यह बटन अब मान्य नहीं है। कृपया बताइए आपको क्या चाहिए।",
        "confirm": "पुष्टि करें",
        "edit": "बदलें",
        "staff": "कर्मचारी से बात करें",
    },
}


def text_for(key: str, language: str) -> str:
    """An approved fixed text in the conversation's language, English where none is approved (E10-S05)."""
    return TEXTS.get(language, TEXTS["en"]).get(key) or TEXTS["en"][key]


def staff_button(language: str) -> list[list[dict[str, str]]]:
    return [[{"label": text_for("staff", language), "payload": HANDOFF}]]


@dataclass
class TurnContext:
    """One turn's services and findings; lives for the turn only, never in the checkpoint."""

    patient_id: uuid.UUID | None
    request_id: str
    language: str
    system: str
    gateway: ModelGateway
    gate: AiGate
    redactor: Redactor
    patterns: Sequence[IdentifierPattern]
    routing: RoutingTable
    registry: ToolRegistry
    services: AgentServices
    temperature: float
    thread_id: str
    now: datetime
    # The patient's words and the reply as sent live here, never in the checkpointed state, which keeps
    # redacted text only (E10-S08-T06).
    text: str = ""
    reply: str | None = None
    usage: list[UsageRecord] = field(default_factory=list)
    handoff_reason: str | None = None
    model: str | None = None
    redacted: Redacted | None = None
    answer: str | None = None
    evidence: list[str] = field(default_factory=list)
    staged: PendingAction | None = None


def turn_of(config: RunnableConfig) -> TurnContext:
    turn = (config.get("configurable") or {}).get("turn")
    if not isinstance(turn, TurnContext):
        raise TypeError("the chat graph runs only with its turn context")
    return turn


# --- input_guard ---


async def input_guard(state: AssistantState, config: RunnableConfig) -> dict[str, Any]:
    turn = turn_of(config)
    if state.get("action"):
        return {"outcome": "deterministic", "guard": None}
    text = turn.text
    if len(text) > MAX_INPUT_CHARS:
        return _fixed("too_long", turn, guard="too_long")
    if (code := screen(text)) is not None:
        log.warning("injection_screened", rule=code)
        return _fixed("blocked", turn, guard=f"injection.{code}", buttons=staff_button(turn.language))
    admission = await turn.gate.admit()
    if admission.refusal is not None:
        return _fixed("menu", turn, guard=f"gate.{admission.refusal}", buttons=staff_button(turn.language))
    return {"outcome": "agent", "guard": None}


def after_input_guard(state: AssistantState) -> str:
    outcome = state.get("outcome")
    return outcome if outcome in ("deterministic", "agent") else "done"


def _fixed(
    key: str,
    turn: TurnContext,
    *,
    guard: str | None = None,
    buttons: list[list[dict[str, str]]] | None = None,
) -> dict[str, Any]:
    turn.reply = text_for(key, turn.language)
    return {"outcome": "fixed", "guard": guard, "buttons": buttons or []}


# --- deterministic ---


async def deterministic(state: AssistantState, config: RunnableConfig) -> dict[str, Any]:
    turn = turn_of(config)
    action = state.get("action") or ""
    pending = state.get("pending")
    if action == HANDOFF:
        turn.handoff_reason = "patient_requested"
        return _fixed("handoff", turn, guard="handoff")
    for prefix in (CONFIRM, CHANGE):
        if action.startswith(prefix):
            token = action.removeprefix(prefix)
            if (
                pending is None
                or not secrets.compare_digest(pending["token"], token)
                or _expired(pending, turn)
            ):
                return {**_fixed("expired", turn), "pending": None}
            if prefix == CHANGE:
                return {**_fixed("change", turn), "pending": None}
            turn.reply = await _carry_out(pending, turn)
            return {"outcome": "fixed", "guard": None, "buttons": [], "pending": None}
    return _fixed("expired", turn)


def _expired(pending: Pending, turn: TurnContext) -> bool:
    return datetime.fromisoformat(pending["expires_at"]) < turn.now


async def _carry_out(pending: Pending, turn: TurnContext) -> str:
    """The staged change, as the patient confirmed it; the booking service checks the slot again."""
    if turn.patient_id is None:
        turn.handoff_reason = "registration_conflict"
        return text_for("handoff", turn.language)
    params, booking = pending["params"], turn.services.booking
    if pending["kind"] == "book":
        booked = await booking.book(
            patient_id=turn.patient_id,
            doctor_id=uuid.UUID(params["doctor_id"]),
            slot_start=datetime.fromisoformat(params["slot_start"]),
            source="bot",
        )
        if booked.code is ResultCode.OK and booked.slot is not None:
            return (
                f"Booked: {booked.doctor_name}, {_when(booked.slot.start, turn)}. "
                f"Your reference is {booked.reference}."
            )
        return "Sorry, that time is no longer free. Tell me another day or time and I will check again."
    if pending["kind"] == "cancel":
        changed = await booking.cancel(
            patient_id=turn.patient_id, appointment_id=uuid.UUID(params["appointment_id"])
        )
        if changed.code is ResultCode.OK:
            return f"Cancelled: your appointment {changed.reference or ''}".rstrip() + "."
    if pending["kind"] == "reschedule":
        moved = await booking.reschedule(
            patient_id=turn.patient_id,
            appointment_id=uuid.UUID(params["appointment_id"]),
            new_slot_start=datetime.fromisoformat(params["new_slot_start"]),
        )
        if moved.code is ResultCode.OK and moved.slot is not None:
            return f"Moved to {_when(moved.slot.start, turn)}. Your new reference is {moved.reference}."
    turn.handoff_reason = "change_within_cutoff"
    return "Sorry, I could not make that change here. A member of our staff will reply here soon."


def _when(start: datetime, turn: TurnContext) -> str:
    return f"{format_date_long(start.date())} at {format_time_12h(start)}"


# --- agent ---


async def agent(state: AssistantState, config: RunnableConfig) -> dict[str, Any]:
    turn = turn_of(config)
    text = turn.text
    try:
        redacted = await turn.redactor.redact(text, tenant_id=_tenant_of(turn), patterns=turn.patterns)
    except RedactionFailedError as exc:
        log.warning("turn_redaction_failed", reason=exc.reason)
        turn.handoff_reason = "agent_failed"
        return _fixed("fallback", turn, guard="redaction_failed")
    turn.redacted = redacted
    messages: list[UserMessage | ModelMessage | ToolResponses] = []
    for exchange in state.get("exchanges") or []:
        messages += [UserMessage(exchange["user"]), ModelMessage(exchange["reply"])]
    messages.append(UserMessage(redacted.text))
    route = turn.routing.route("patient_turn", "default")
    turn.model = route.model
    tools = _declarations(turn)
    calls = 0
    while True:
        try:
            reply = await turn.gateway.generate(
                ModelRequest(route, turn.system, tuple(messages), tools=tools, temperature=turn.temperature)
            )
        except ModelCallFailedError as failure:
            if (record := UsageRecord.of_failure(failure, "chat", thread_id=turn.thread_id)) is not None:
                turn.usage.append(record)
            log.warning("turn_model_failed", reason=failure.reason)
            turn.handoff_reason = "agent_failed"
            return _fixed("fallback", turn, guard=f"model.{failure.reason}")
        if (record := UsageRecord.of_reply(reply, "chat", thread_id=turn.thread_id)) is not None:
            turn.usage.append(record)
        message = reply.message
        if not message.tool_calls:
            turn.answer = (message.text or "").strip()
            return {"outcome": "answer", "guard": None}
        messages.append(message)
        responses = []
        for call in message.tool_calls:
            if calls >= MAX_TOOL_CALLS:
                log.warning("agent_tool_limit", limit=MAX_TOOL_CALLS)
                turn.handoff_reason = "agent_failed"
                return _fixed("fallback", turn, guard="tool_limit")
            calls += 1
            result = await _execute(turn, call)
            payload = result.payload()
            if result.code not in UNTRUSTED_RESULTS:  # an error echoing the model's own words grounds nothing
                turn.evidence.append(json.dumps(payload, ensure_ascii=False, default=str))
            responses.append(ToolResponse(call, payload))
        messages.append(ToolResponses(tuple(responses)))


def _tenant_of(turn: TurnContext) -> uuid.UUID:
    return uuid.UUID(turn.thread_id.split(":", 1)[0])


def _declarations(turn: TurnContext) -> tuple[ToolDeclaration, ...]:
    return tuple(
        ToolDeclaration(spec.name, spec.description, tool_json_schema(spec.args_model))
        for spec in turn.registry.specs
        if turn.patient_id is not None or spec.name not in PATIENT_TOOLS
    )


async def _execute(turn: TurnContext, call: ToolCall) -> ToolResult:
    spec = turn.registry.get(call.name)
    if spec is None or (turn.patient_id is None and call.name in PATIENT_TOOLS):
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

    def stage(kind: PendingKind, params: Mapping[str, Any]) -> PendingAction:
        if turn.staged is not None:
            raise SecondChangeError
        action = PendingAction(secrets.token_urlsafe(9), kind, dict(params), turn.now + PENDING_TTL)
        turn.staged = action
        return action

    # The read-only tools an unlinked contact gets never use the patient id; the nil id stands in for none.
    context = ToolContext(
        patient_id=turn.patient_id or uuid.UUID(int=0),
        request_id=turn.request_id,
        services=turn.services,
        stage=stage,
    )
    try:
        return await asyncio.wait_for(spec.executor(context, args), timeout=TOOL_TIMEOUT_S)
    except SecondChangeError:
        return ToolResult(
            ResultCode.INVALID_ARGS,
            {"problem": "One change already waits for the patient's confirmation. Ask about that one first."},
        )
    except TimeoutError:
        return ToolResult(ResultCode.ERROR, {"problem": "The system did not answer in time."})


# --- output_guard ---


async def output_guard(state: AssistantState, config: RunnableConfig) -> dict[str, Any]:
    turn = turn_of(config)
    answer, redacted = turn.answer or "", turn.redacted
    if turn.staged is not None and redacted is not None:
        return _confirmation(turn, turn.staged, redacted)
    if not answer or redacted is None or len(answer) > MAX_REPLY_CHARS:
        turn.handoff_reason = "agent_failed"
        return _fixed("fallback", turn, guard="empty_or_long")
    restored = redacted.restore(answer)
    if not is_grounded(restored, turn.evidence):
        log.warning("grounding_failed")
        turn.handoff_reason = "agent_failed"
        return _fixed("fallback", turn, guard="ungrounded")
    turn.reply = restored
    update: dict[str, Any] = {
        "outcome": "answer",
        "guard": None,
        "buttons": [],
        "exchanges": [Exchange(user=redacted.text, reply=answer)],
    }
    return update


def _confirmation(turn: TurnContext, staged: PendingAction, redacted: Redacted) -> dict[str, Any]:
    """The summary beside Confirm is rendered here from the staged change itself, never taken from the
    model's words, so the patient confirms exactly what the button carries out (Phase 1 summary())."""
    texts = CONFIRMATIONS.get(turn.language, CONFIRMATIONS["en"])
    body, confirm_label, keep_label = texts[staged.kind]
    params = _Blank({key: str(value) for key, value in staged.params.items()})
    turn.reply = body.format_map(params)
    return {
        "outcome": "answer",
        "guard": "confirmation",
        "exchanges": [Exchange(user=redacted.text, reply=turn.reply)],
        "pending": Pending(
            token=staged.token,
            kind=staged.kind,
            params=dict(params),
            expires_at=cast(datetime, staged.expires_at).astimezone(UTC).isoformat(),
        ),
        "buttons": [
            [
                {"label": confirm_label, "payload": CONFIRM + staged.token},
                {"label": keep_label, "payload": CHANGE + staged.token},
            ]
        ],
    }


class _Blank(dict[str, str]):
    def __missing__(self, key: str) -> str:
        return "-"


class SecondChangeError(Exception):
    """A tool tried to stage a second change in one turn; only one waits for a Confirm tap."""


# (summary, confirm label, change label) per staged kind, from the staged parameters only.
CONFIRMATIONS: Final[Mapping[str, Mapping[str, tuple[str, str, str]]]] = {
    "en": {
        "book": (
            "Please confirm your appointment:\nDoctor: {doctor}\nDate: {date}\nTime: {time}",
            "Confirm booking",
            "Change",
        ),
        "reschedule": (
            "Please confirm the change to {reference}:\nDoctor: {doctor}\n"
            "From: {old_date} at {old_time}\nTo: {date} at {time}",
            "Confirm change",
            "Keep current time",
        ),
        "cancel": (
            "Please confirm the cancellation:\nReference: {reference}\nDoctor: {doctor}\n"
            "Date: {date}\nTime: {time}",
            "Confirm cancellation",
            "Keep it",
        ),
    },
    "hi": {
        "book": (
            "कृपया अपनी अपॉइंटमेंट की पुष्टि करें:\nडॉक्टर: {doctor}\nतारीख: {date}\nसमय: {time}",
            "बुकिंग की पुष्टि करें",
            "बदलें",
        ),
        "reschedule": (
            "कृपया {reference} में बदलाव की पुष्टि करें:\nडॉक्टर: {doctor}\n"
            "पहले: {old_date}, {old_time}\nअब: {date}, {time}",
            "बदलाव की पुष्टि करें",
            "पहला समय रखें",
        ),
        "cancel": (
            "कृपया रद्द करने की पुष्टि करें:\nसंदर्भ: {reference}\nडॉक्टर: {doctor}\nतारीख: {date}\nसमय: {time}",
            "रद्द करने की पुष्टि करें",
            "रहने दें",
        ),
    },
}
