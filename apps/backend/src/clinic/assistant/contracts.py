"""What other code uses of the assistant's model access (backend LLD 6.2, 9.3, 9.10; P6-S07, P6-S08,
E10-S02-T05).

- `ModelGateway` is the one provider boundary for Phase 2: only `assistant.infra.vertex` implements it and
  only that module imports google-genai (Phase 1's `clinic.agent.llm` keeps its own client unchanged).
- `AiGate.admit()` comes before every model call: the tenant's AI switch, read at most 30 s ago, then its
  limits (model calls per minute, tokens per day).
- `UsageMeter.record(uow, record)` adds the call's one `ai_usage` row and its `ai.usage_recorded` event to the
  caller's unit of work. Open that unit of work after the call: no transaction stays open across a model call.
- `AiTasks.run(task, inputs)` is the whole chain for model calls outside the chat graph: gate, emergency
  filter on patient text, redaction, the call, metering, grounding.

The tenant always comes from `current_tenant()`, never from an argument. Nothing here carries patient text
except a redacted prompt and the model's answer to it.
"""

from __future__ import annotations

import re
import uuid
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass, field
from typing import Final, Literal, Protocol

from clinic.assistant.prompts.routing import ModelRoute, ModelTask
from clinic.shared.db.unit_of_work import UnitOfWork

# ck_ai_usage_purpose of revisions 0019 and 0033 (data LLD 3.8).
type AiPurpose = Literal[
    "chat",
    "voice",
    "summary",
    "embedding",
    "translation",
    "classification",
    "document_read",
    "dictation",
    "draft",
]
type UsageStatus = Literal["ok", "failed_billed"]
type GateRefusal = Literal["ai_off", "rate_limited", "token_budget"]
type ModelFailure = Literal[
    "timeout",
    "server_error",
    "connection",
    "rate_limited",
    "quota_exhausted",
    "rejected",
    "empty",
    "unexpected",
    "circuit_open",  # the model's breaker is open and no fallback model could take the call: not sent
]
type AiTaskOutcome = Literal[
    "ok",
    "not_configured",  # no model is set up for this environment: the screen says AI is not available
    "ai_off",
    "rate_limited",
    "token_budget",
    "emergency",
    "redaction_failed",
    "model_unavailable",
    "ungrounded",
]
# Grounding: is every fact in the text (first argument) backed by the evidence (second)?
type Grounding = Callable[[str, Sequence[str]], bool]

_TASK_NAME: Final = re.compile(r"[a-z][a-z0-9_]{0,63}")


@dataclass(frozen=True, slots=True)
class TokenUsage:
    """Tokens as the response reports them: in = prompt (cached part included) plus tool-use prompt; out =
    candidates plus thinking, which is billed as output (backend LLD 9.10)."""

    tokens_in: int
    tokens_out: int

    def __post_init__(self) -> None:
        if self.tokens_in < 0 or self.tokens_out < 0:
            raise ValueError("token counts are never negative")

    @property
    def total(self) -> int:
        return self.tokens_in + self.tokens_out


NO_TOKENS: Final = TokenUsage(0, 0)


# --- messages of a model call ---


@dataclass(frozen=True, slots=True)
class ToolDeclaration:
    name: str
    description: str
    parameters: Mapping[str, object]  # JSON schema of the arguments


@dataclass(frozen=True, slots=True)
class ToolCall:
    id: str | None
    name: str
    args: Mapping[str, object]


@dataclass(frozen=True, slots=True)
class UserMessage:
    text: str  # redacted


@dataclass(frozen=True, slots=True)
class ModelMessage:
    text: str | None
    tool_calls: tuple[ToolCall, ...] = ()
    # The provider's own form of the turn, replayed as it is: Gemini 3 rejects a follow-up whose history lost
    # the thought signatures of a function-call turn (see clinic.agent.llm).
    raw: object = field(default=None, compare=False, repr=False)
    model: str | None = None  # which model wrote `raw`


@dataclass(frozen=True, slots=True)
class ToolResponse:
    call: ToolCall
    payload: Mapping[str, object]


@dataclass(frozen=True, slots=True)
class ToolResponses:
    responses: tuple[ToolResponse, ...]


type Message = UserMessage | ModelMessage | ToolResponses


@dataclass(frozen=True, slots=True)
class ModelRequest:
    route: ModelRoute  # model, time limit, token limit and thinking level from routing.models
    system: str  # tenant configuration only, never patient data
    messages: tuple[Message, ...]
    tools: tuple[ToolDeclaration, ...] = ()
    temperature: float = 0.2
    # D-79: a patient turn is sent once more after a timeout, a 5xx, a connection error or a short 429. The
    # LLD 9.10 routes for drafts, tags, summaries and translations are sent once.
    retry_once: bool = True
    # The configured model for while route.model's breaker is open (P6-S02-AC4); None: no other model.
    fallback: ModelRoute | None = None


@dataclass(frozen=True, slots=True)
class ModelReply:
    message: ModelMessage
    usage: TokenUsage
    provider: str  # vertex_ai, or gemini_api for the Developer API outside production
    region: str
    model: str  # the model asked for
    served_by: str | None  # the model that answered: Google may serve a newer one under the same name
    latency_ms: int


class ModelCallFailedError(Exception):
    """No usable answer. `usage` holds the tokens the provider still reported (and bills), else None."""

    def __init__(
        self,
        reason: ModelFailure,
        *,
        usage: TokenUsage | None,
        provider: str,
        region: str,
        model: str,
        latency_ms: int,
    ) -> None:
        super().__init__(f"model call failed: {reason}")
        self.reason: ModelFailure = reason
        self.usage = usage
        self.provider = provider
        self.region = region
        self.model = model
        self.latency_ms = latency_ms


class ModelGateway(Protocol):
    async def generate(self, request: ModelRequest) -> ModelReply:
        """One model call (and at most one retry); raises ModelCallFailedError. Cancellation propagates."""
        ...


EMBEDDING_DIMENSIONS: Final = 768  # knowledge_chunks.embedding is halfvec(768) (data LLD 3.9)


class Embedder(Protocol):
    """Vectors for knowledge search (E10-S04). Only redacted or staff-approved text is ever sent."""

    async def embed(
        self,
        texts: Sequence[str],
        *,
        task: Literal["query", "document"],
        usage: list[UsageRecord] | None = None,
    ) -> list[list[float]]:
        """One vector of EMBEDDING_DIMENSIONS per text; raises ModelCallFailedError. A billed call appends its
        `UsageRecord` (purpose `embedding`) to `usage`, for the caller to meter in its unit of work."""
        ...


# --- before the call: the AI switch and the tenant's limits ---


@dataclass(frozen=True, slots=True)
class Admission:
    refusal: GateRefusal | None
    waited_ms: int = 0

    @property
    def allowed(self) -> bool:
        return self.refusal is None


class AiGate(Protocol):
    async def admit(self) -> Admission:
        """For the current tenant: refused at once when AI is off or today's tokens are used up; over the
        per-minute limit it waits up to 10 s for a slot, then refuses (menu mode, P6-S08-AC1). An admission
        counts as one model call."""
        ...

    async def ai_enabled(self) -> bool:
        """The current tenant's AI switch alone, without taking a slot (menus, screens)."""
        ...

    def invalidate(self, tenant_id: uuid.UUID) -> None:
        """Forget a tenant's cached switch and token count, so this process reads them again at once."""
        ...

    def spent(self, tenant_id: uuid.UUID, tokens: int) -> None:
        """Count tokens a call used against the day's budget until the next read from the database."""
        ...


# --- after the call: one usage row per call ---


@dataclass(frozen=True, slots=True)
class UsageRecord:
    purpose: AiPurpose
    usage: TokenUsage
    status: UsageStatus
    provider: str
    region: str
    model: str
    latency_ms: int
    thread_id: str | None = None  # "<tenant_id>:<conversation_id>" for a patient thread (E10-S11)
    agent_run_id: uuid.UUID | None = None
    # The registry's version id of the prompt sent ("booking.v001"), for the trace (P6-S05-AC4); the ledger
    # row reaches it through agent_run_id.
    prompt_version: str | None = None

    @classmethod
    def of_reply(
        cls,
        reply: ModelReply,
        purpose: AiPurpose,
        *,
        thread_id: str | None = None,
        agent_run_id: uuid.UUID | None = None,
    ) -> UsageRecord | None:
        """The record of a completed call, or None when the response reported no tokens (P6-S07-AC2)."""
        if reply.usage.total == 0:
            return None
        return cls(
            purpose, reply.usage, "ok", reply.provider, reply.region, reply.model, reply.latency_ms,
            thread_id, agent_run_id,
        )  # fmt: skip

    @classmethod
    def of_failure(
        cls,
        failure: ModelCallFailedError,
        purpose: AiPurpose,
        *,
        thread_id: str | None = None,
        agent_run_id: uuid.UUID | None = None,
    ) -> UsageRecord | None:
        """A failed call the provider still billed, or None when it reported no tokens (P6-S07-AC2)."""
        if failure.usage is None or failure.usage.total == 0:
            return None
        return cls(
            purpose, failure.usage, "failed_billed", failure.provider, failure.region, failure.model,
            failure.latency_ms, thread_id, agent_run_id,
        )  # fmt: skip


class UsageMeter(Protocol):
    def record(self, uow: UnitOfWork, record: UsageRecord) -> uuid.UUID:
        """Add the `ai_usage` row and `ai.usage_recorded` to `uow`; they commit or roll back with it."""
        ...


# --- model calls outside the chat graph ---


@dataclass(frozen=True, slots=True)
class AiTask:
    """One kind of non-conversational model call (backend LLD 9.3 table), declared once by its owner."""

    name: str  # lower snake case, such as reply_draft; names the task in logs and traces
    purpose: AiPurpose
    route: ModelTask  # its row of routing.models
    system: str  # the instruction; tenant configuration only
    patient_text: bool  # the input holds text a patient wrote: the emergency filter runs first
    grounding: Grounding  # run on the answer, with placeholders restored, against the input's evidence
    allow_names: bool = False  # only for the flows backend LLD 9.8 lists
    # The registry's version id when `system` is a registered prompt; None for an instruction in the code.
    prompt_version: str | None = None

    def __post_init__(self) -> None:
        if not _TASK_NAME.fullmatch(self.name):
            raise ValueError("a task name is lower snake case, at most 64 characters")
        if self.route == "patient_turn":
            raise ValueError("patient turns run in the chat graph, not as an AI task")
        if not self.system.strip():
            raise ValueError("a task needs its instruction")


@dataclass(frozen=True, slots=True)
class AiTaskInput:
    text: str  # what the model reads; redacted before it leaves the process
    evidence: tuple[str, ...] = ()  # trusted, code-written facts the answer may state (grounding)
    emergency_phrases: tuple[str, ...] = ()  # the tenant's and branch's, for a task with patient text
    thread_id: str | None = None


@dataclass(frozen=True, slots=True)
class AiTaskResult:
    outcome: AiTaskOutcome
    text: str | None = None  # only when outcome is "ok": the answer with the placeholders' values back
    usage_id: uuid.UUID | None = None  # the call's ai_usage row, when the provider billed it
    # What answered, for the audit row of the action (P6-S05-AC4); None when no model was called.
    model: str | None = None
    prompt_version: str | None = None

    @property
    def ok(self) -> bool:
        return self.outcome == "ok"


class AiTasks(Protocol):
    async def run(self, task: AiTask, inputs: AiTaskInput) -> AiTaskResult:
        """Never raises for an expected failure: the outcome says why there is no text, and the caller keeps
        its manual path ("Draft not available"). Needs a tenant scope."""
        ...
