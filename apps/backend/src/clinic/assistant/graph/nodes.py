"""The nodes of the chat graph (E10-S01-T02..T04, E10-S02-T03, T06, T07, E10-S03-T02; backend LLD 9.2, 9.4).

The six subgraphs and their tool loop are in `assistant.graph.subgraphs`.

Every node reads the turn's services from `config["configurable"]["turn"]`, a `TurnContext` that is never
checkpointed. Identity comes only from it: the conversation's patient, never from model output (E10-S01-T04).

- input_guard: the injection screen and the AI gate. The emergency filter runs before the graph, in the
  turn runner, so it also covers chats staff own and tenants with AI off.
- deterministic: button taps; no model call (E10-S03-T02). Confirm carries out the staged change.
- router: picks one of the six subgraphs by rules (`subgraphs.route_for`); the subgraphs run the Phase 1
  loop on the model gateway (`subgraphs.loop`): redacted input, at most five tool calls, booking writes
  staged for the patient's Confirm tap.
- output_guard: the grounding check on the model's answer with its placeholders restored; a time or an
  amount no tool returned never reaches the patient (E10-S02-AC3).
"""

from __future__ import annotations

import asyncio
import re
import secrets
import uuid
from collections.abc import Mapping, Sequence
from dataclasses import dataclass, field
from datetime import UTC, datetime, timedelta
from types import MappingProxyType
from typing import Any, Final, cast

import structlog
from langchain_core.runnables import RunnableConfig
from pydantic import ValidationError

from clinic.agent.grounding import is_grounded
from clinic.agent.pending import PendingAction, PendingKind
from clinic.agent.tools import AgentServices, ToolContext, ToolRegistry
from clinic.assistant.app.locale import script_checked
from clinic.assistant.contracts import (
    AiGate,
    ModelGateway,
    ModelMessage,
    ToolCall,
    ToolResponses,
    UsageRecord,
    UserMessage,
)
from clinic.assistant.graph.state import AssistantState, Exchange, Offer, Pending
from clinic.assistant.graph.subgraphs import ROUTES, Route, route_for
from clinic.assistant.guards.injection import screen
from clinic.assistant.guards.redaction import IdentifierPattern, Redacted, Redactor
from clinic.assistant.prompts.routing import ModelTier, RoutingTable
from clinic.domain.results import ResultCode
from clinic.domain.slots import format_date_long, format_time_12h

log = structlog.get_logger(__name__)

MAX_INPUT_CHARS: Final = 2_000
MAX_REPLY_CHARS: Final = 3_500
PENDING_TTL: Final = timedelta(minutes=10)
TOOL_TIMEOUT_S: Final = 2.5  # backend LLD 10 (Proposed): one internal tool call
ROUTE_NAMES: Final[frozenset[Route]] = frozenset(ROUTES)
# Tools that act for a known patient; an unlinked contact gets the others only.
PATIENT_TOOLS: Final = frozenset(
    {"book_appointment", "list_my_appointments", "reschedule_appointment", "cancel_appointment"}
)

_NONE: Final[Mapping[str, str]] = MappingProxyType({})
CONFIRM, CHANGE, HANDOFF, PICK = "v1:confirm:", "v1:change:", "v1:handoff:staff", "v1:pick:"

TEXTS: Final[Mapping[str, Mapping[str, str]]] = {
    "en": {
        "fallback": "Sorry, something went wrong on our side. A member of our staff will reply here soon.",
        "blocked": "I can only help with appointments and questions about the hospital. A member of our "
        "staff can also help you here.",
        "menu": "Our assistant is not available right now. Tap 'Talk to staff' and a member of our staff "
        "will reply here.",
        "unavailable": "Our assistant is not available right now. Call us on {phone}, or tap 'Talk to "
        "staff' and a member of our staff will reply here.",
        "too_long": "Your message is too long. Please keep it under 2,000 characters.",
        "handoff": "Thank you. A member of our staff will reply here soon.",
        "change": "No problem. Tell me what you would like to change.",
        "expired": "That button has expired. Please tell me what you need.",
        "taken": "Sorry, that time is no longer free. Tell me another day or time and I will check again.",
        "source": "Source: ",
        "test_handoff": "Tests and health-check packages cannot be booked by chat yet. A member of our staff "
        "will reply here to book it for you.",
        "confirm": "Confirm",
        "edit": "Change",
        "staff": "Talk to staff",
        "languages_offered": "I can chat with you in: {languages}.",
    },
    "hi": {
        "fallback": "क्षमा करें, हमारी ओर से कुछ गड़बड़ हुई। हमारे कर्मचारी जल्द ही यहाँ जवाब देंगे।",
        "blocked": "मैं केवल अपॉइंटमेंट और अस्पताल से जुड़े सवालों में मदद कर सकता हूँ। हमारे कर्मचारी भी यहाँ मदद कर सकते हैं।",
        "menu": "हमारा सहायक अभी उपलब्ध नहीं है। 'कर्मचारी से बात करें' पर टैप करें, हमारे कर्मचारी यहाँ जवाब देंगे।",
        "unavailable": "हमारा सहायक अभी उपलब्ध नहीं है। हमें {phone} पर कॉल करें, या 'कर्मचारी से बात करें' पर टैप करें, "
        "हमारे कर्मचारी यहाँ जवाब देंगे।",
        "too_long": "आपका संदेश बहुत लंबा है। कृपया 2,000 अक्षरों से कम लिखें।",
        "handoff": "धन्यवाद। हमारे कर्मचारी जल्द ही यहाँ जवाब देंगे।",
        "change": "ठीक है। बताइए आप क्या बदलना चाहते हैं।",
        "expired": "यह बटन अब मान्य नहीं है। कृपया बताइए आपको क्या चाहिए।",
        "taken": "क्षमा करें, वह समय अब खाली नहीं है। कोई और दिन या समय बताइए, मैं फिर से देख लूँगा।",
        "source": "स्रोत: ",
        "test_handoff": "टेस्ट और हेल्थ-चेक पैकेज की बुकिंग अभी चैट से नहीं होती। हमारे कर्मचारी यहाँ जवाब देकर आपकी "
        "बुकिंग करेंगे।",
        "confirm": "पुष्टि करें",
        "edit": "बदलें",
        "staff": "कर्मचारी से बात करें",
        "languages_offered": "मैं इन भाषाओं में आपसे बात कर सकता हूँ: {languages}।",
    },
}


def text_for(key: str, language: str, hospital: Mapping[str, str] = _NONE) -> str:
    """An approved fixed text in the conversation's language (E10-S05-AC2): the hospital's own approved
    wording (`platform.app.texts.served_texts`), else the product's, else the product's English."""
    return hospital.get(key) or TEXTS.get(language, TEXTS["en"]).get(key) or TEXTS["en"][key]


OFFER_KEY: Final = "languages_offered"
# Each language by its own name, as a patient looks for it.
NATIVE_NAMES: Final = {
    "en": "English", "hi": "हिन्दी", "mr": "मराठी", "ta": "தமிழ்", "te": "తెలుగు", "bn": "বাংলা",
    "kn": "ಕನ್ನಡ", "gu": "ગુજરાતી",
}  # fmt: skip


def languages_offer(enabled: Sequence[str], language: str, hospital: Mapping[str, str] = _NONE) -> str:
    """The line telling a patient which languages the hospital offers (E10-S06-AC4)."""
    names = ", ".join(NATIVE_NAMES.get(code, code) for code in enabled)
    return text_for(OFFER_KEY, language, hospital).replace("{languages}", names)


def staff_button(language: str, hospital: Mapping[str, str] = _NONE) -> list[list[dict[str, str]]]:
    return [[{"label": text_for("staff", language, hospital), "payload": HANDOFF}]]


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
    citations: list[str] = field(default_factory=list)
    systems: Mapping[str, str] = field(
        default_factory=dict
    )  # a subgraph's own prompt, rendered  # source titles of the knowledge used this turn
    # The subgraphs the tenant's plan includes (`subgraphs.entitled_routes`), and this turn's choice
    routes: frozenset[Route] = ROUTE_NAMES
    route: str | None = None
    # The tool loop's working set: messages with tool payloads, never checkpointed
    messages: list[UserMessage | ModelMessage | ToolResponses] = field(default_factory=list)
    requested: tuple[ToolCall, ...] = ()
    calls: int = 0
    failed_tool_calls: int = 0  # this turn's, counted by run_tools
    tier: ModelTier | None = None  # chosen at the turn's first model call
    # Prompt version ids by route, "" for the default prompt: logged with a blocked reply (E10-S02-AC3)
    prompt_versions: Mapping[str, str] = field(default_factory=dict)
    # The hospital's approved fixed texts in the turn's language (`platform.app.texts.served_texts`)
    texts: Mapping[str, str] = field(default_factory=dict)
    # The conversation's locale with its script, such as hi-Latn (`assistant.app.locale`); "" means
    # `language`. Output guard step 5 checks the reply against it, after one stricter try (E10-S05-AC1).
    locale: str = ""
    language_retry: bool = False
    phone: str = ""  # the hospital's, for the reply while no model is available

    @property
    def reply_locale(self) -> str:
        return self.locale or self.language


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
        return _fixed(
            "blocked", turn, guard=f"injection.{code}", buttons=staff_button(turn.language, turn.texts)
        )
    admission = await turn.gate.admit()
    if admission.refusal is not None:
        return _fixed(
            "menu", turn, guard=f"gate.{admission.refusal}", buttons=staff_button(turn.language, turn.texts)
        )
    return {"outcome": "router", "guard": None}


def after_input_guard(state: AssistantState) -> str:
    outcome = state.get("outcome")
    return outcome if outcome in ("deterministic", "router") else "done"


def _fixed(
    key: str,
    turn: TurnContext,
    *,
    guard: str | None = None,
    buttons: list[list[dict[str, str]]] | None = None,
) -> dict[str, Any]:
    turn.reply = text_for(key, turn.language, turn.texts)
    return {"outcome": "fixed", "guard": guard, "buttons": buttons or []}


# --- deterministic ---


async def deterministic(state: AssistantState, config: RunnableConfig) -> dict[str, Any]:
    turn = turn_of(config)
    action = state.get("action") or ""
    pending = state.get("pending")
    if action == HANDOFF:
        turn.handoff_reason = "patient_requested"
        return _fixed("handoff", turn, guard="handoff")
    if action.startswith(PICK):
        return await _pick(state.get("offer"), action.removeprefix(PICK), turn)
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


def _expired(pending: Pending | Offer, turn: TurnContext) -> bool:
    return datetime.fromisoformat(pending["expires_at"]) < turn.now


async def _pick(offer: Offer | None, value: str, turn: TurnContext) -> dict[str, Any]:
    """A tapped slot from a code-rendered list: staged through book_appointment's own checks, then the
    Confirm summary as if the model had asked for it. A stale or foreign button changes nothing."""
    token, _, index = value.partition(":")
    spec = turn.registry.get("book_appointment")
    if (
        offer is None
        or not secrets.compare_digest(offer["token"], token)
        or _expired(offer, turn)
        or not index.isdigit()
        or int(index) >= len(offer["options"])
        or spec is None
        or turn.patient_id is None
    ):
        return {**_fixed("expired", turn), "offer": None}
    option = offer["options"][int(index)]
    try:
        args = spec.args_model.model_validate(option)
        result = await asyncio.wait_for(spec.executor(tool_context(turn), args), timeout=TOOL_TIMEOUT_S)
    except ValidationError, TimeoutError, SecondChangeError:
        turn.handoff_reason = "agent_failed"
        return {**_fixed("fallback", turn), "offer": None}
    if turn.staged is None:
        # The slot went or a booking limit applies; the tool's own wording says which.
        turn.reply = str(result.data.get("problem") or text_for("taken", turn.language, turn.texts))
        return {"outcome": "fixed", "guard": None, "buttons": [], "offer": None}
    return {**_confirmation(turn, turn.staged, f"[tapped {option.get('slot_start', '')}]"), "offer": None}


async def _carry_out(pending: Pending, turn: TurnContext) -> str:
    """The staged change, as the patient confirmed it; the booking service checks the slot again."""
    if turn.patient_id is None:
        turn.handoff_reason = "registration_conflict"
        return text_for("handoff", turn.language, turn.texts)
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


# --- router ---


async def router(state: AssistantState, config: RunnableConfig) -> dict[str, Any]:
    """Rules on the message, never a model; a subgraph the plan lacks is never picked (E10-S01-T03)."""
    turn = turn_of(config)
    route = route_for(turn.text, turn.routes, state.get("route"))
    turn.route = route
    return {"route": route, "offer": None}


# --- the tools' context, shared by the subgraphs and the pick buttons ---


class SecondChangeError(Exception):
    """A tool tried to stage a second change in one turn; only one waits for a Confirm tap."""


def tool_context(turn: TurnContext) -> ToolContext:
    """Identity from the session only (E10-S01-AC2); a staged write waits for the patient's Confirm tap."""

    def stage(kind: PendingKind, params: Mapping[str, Any]) -> PendingAction:
        if turn.staged is not None:
            raise SecondChangeError
        action = PendingAction(secrets.token_urlsafe(9), kind, dict(params), turn.now + PENDING_TTL)
        turn.staged = action
        return action

    # The read-only tools an unlinked contact gets never use the patient id; the nil id stands in for none.
    return ToolContext(
        patient_id=turn.patient_id or uuid.UUID(int=0),
        request_id=turn.request_id,
        services=turn.services,
        stage=stage,
        language=turn.language,
    )


# --- output_guard ---


async def output_guard(state: AssistantState, config: RunnableConfig) -> dict[str, Any]:
    turn = turn_of(config)
    answer, redacted = turn.answer or "", turn.redacted
    if turn.staged is not None and redacted is not None:
        return _confirmation(turn, turn.staged, redacted.text)
    if not answer or redacted is None or len(answer) > MAX_REPLY_CHARS:
        turn.handoff_reason = "agent_failed"
        return _fixed("fallback", turn, guard="empty_or_long")
    if _leaked(redacted, answer, turn.evidence):
        # Output guard step 3 (LLD 9.8, point 3): the model saw placeholders only, so a value of the patient's
        # in its words came from nowhere this turn trusts. Logged without the value.
        log.warning("reply_leak_blocked", route=turn.route)
        turn.handoff_reason = "agent_failed"
        return _fixed("fallback", turn, guard="leak")
    restored = redacted.restore(answer)
    if not is_grounded(restored, turn.evidence):
        versions = turn.prompt_versions
        log.warning(
            "grounding_failed",
            route=turn.route,
            prompt_version=versions.get(turn.route or "", versions.get("")),
        )
        turn.handoff_reason = "agent_failed"
        return _fixed("fallback", turn, guard="ungrounded")
    if not script_checked(turn.reply_locale, restored):
        log.warning("reply_language_mismatch", locale=turn.reply_locale)
        turn.handoff_reason = "agent_failed"  # the fallback promises a person
        return _fixed("fallback", turn, guard="language")
    turn.reply = restored
    if turn.citations:  # the source is rendered by code, never left to the model (E10-S04-AC1)
        turn.reply += (
            "\n\n" + text_for("source", turn.language, turn.texts) + ", ".join(dict.fromkeys(turn.citations))
        )
    update: dict[str, Any] = {
        "outcome": "answer",
        "guard": None,
        "buttons": [],
        "exchanges": [Exchange(user=redacted.text, reply=answer)],
    }
    return update


def _leaked(redacted: Redacted, answer: str, evidence: Sequence[str]) -> bool:
    """A redacted value of the patient's, as a whole word, in the model's own answer, unless a tool result of
    this turn carries it too (the patient's own booking names them)."""
    for value in redacted.vault.values():
        word = re.compile(rf"(?<!\w){re.escape(value)}(?!\w)")
        if word.search(answer) and not any(word.search(each) for each in evidence):
            return True
    return False


def _confirmation(turn: TurnContext, staged: PendingAction, user: str) -> dict[str, Any]:
    """The summary beside Confirm is rendered here from the staged change itself, never taken from the
    model's words, so the patient confirms exactly what the button carries out (Phase 1 summary())."""
    texts = CONFIRMATIONS.get(turn.language, CONFIRMATIONS["en"])
    body, confirm_label, keep_label = texts[staged.kind]
    params = _Blank({key: str(value) for key, value in staged.params.items()})
    turn.reply = body.format_map(params)
    return {
        "outcome": "answer",
        "guard": "confirmation",
        "exchanges": [Exchange(user=user, reply=turn.reply)],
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
