"""`routing.models`: which model each AI task uses, as a versioned file (P6-S02-AC1; backend LLD 9.9, 9.10).

Feature code names a task and a tier; the model, its limits and the version come from here. Versions per
tenant (P6-S02-T03) and the fallback model while a breaker is open (P6-S02-T04) choose between tables and
routes; neither needs a change in the code that asks for a route.
"""

from __future__ import annotations

import tomllib
from dataclasses import dataclass
from importlib import resources
from typing import Annotated, Literal

from pydantic import BaseModel, ConfigDict, Field, ValidationError

ROUTING_KEY = "routing.models"
ACTIVE_ROUTING_VERSION = 2

# patient_turn: the chat graph. draft and summary: model calls outside it (AiTasks, backend LLD 9.3), from
# version 2 on.
type ModelTask = Literal["patient_turn", "draft", "summary"]
type ModelTier = Literal["default", "hard"]
type ThinkingLevel = Literal["minimal", "low", "medium", "high"]


class RoutingTableError(ValueError):
    """The routing table cannot be used; the process must not start with it."""


@dataclass(frozen=True)
class ModelRoute:
    """One resolved choice: what a model call needs, and what its run and trace record."""

    task: ModelTask
    tier: ModelTier
    model: str
    timeout_seconds: float
    max_output_tokens: int
    thinking_level: ThinkingLevel | None
    routing_version: int


class _Entry(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True, strict=True)


type Seconds = Annotated[float, Field(gt=0, allow_inf_nan=False)]


class ModelChoice(_Entry):
    # Goes into the request path, so nothing but a Gemini model name.
    model: str = Field(pattern=r"^gemini-[a-z0-9][a-z0-9.-]*$")
    timeout_seconds: Seconds
    max_output_tokens: int = Field(gt=0)
    thinking_level: ThinkingLevel | None = None


class PatientTurn(_Entry):
    default: ModelChoice
    hard: ModelChoice
    hard_after_failed_tool_calls: int = Field(ge=1)
    max_hard_turns_per_conversation: int = Field(ge=0)


class TaskRoute(_Entry):
    """A task outside the chat graph: one model, no harder tier."""

    default: ModelChoice


class _Tasks(_Entry):
    patient_turn: PatientTurn
    draft: TaskRoute | None = None
    summary: TaskRoute | None = None


class _Document(_Entry):
    tasks: _Tasks


@dataclass(frozen=True)
class RoutingTable:
    version: int
    patient_turn: PatientTurn
    # LLM_TIMEOUT_SECONDS: one limit for every call, for a provider slower than the table expects.
    timeout_override: float | None = None
    draft: TaskRoute | None = None
    summary: TaskRoute | None = None

    def route(self, task: ModelTask, tier: ModelTier) -> ModelRoute:
        if task == "patient_turn":
            choice = self.patient_turn.hard if tier == "hard" else self.patient_turn.default
        else:
            entry = self.draft if task == "draft" else self.summary
            if entry is None or tier == "hard":
                raise RoutingTableError(f"{ROUTING_KEY} v{self.version:03d} has no {tier} route for {task}")
            choice = entry.default
        return ModelRoute(
            task=task,
            tier=tier,
            model=choice.model,
            timeout_seconds=self.timeout_override or choice.timeout_seconds,
            max_output_tokens=choice.max_output_tokens,
            thinking_level=choice.thinking_level,
            routing_version=self.version,
        )

    def fallback(self, task: ModelTask, tier: ModelTier) -> ModelRoute | None:
        """The model a call may use while its own is unavailable (P6-S02-AC4): the hard tier falls back to
        the default tier, flash to flash-lite. The default tier and the tasks have none, and no route ever
        names another provider or region (ADR-228), so the caller's deterministic path takes over."""
        if task != "patient_turn" or tier != "hard":
            return None
        default = self.route(task, "default")
        return None if default.model == self.route(task, "hard").model else default

    def require_turn_budget(self, seconds: float) -> None:
        """A turn must have time for at least one whole model call, on either tier."""
        longest = max(
            self.route("patient_turn", "default").timeout_seconds,
            self.route("patient_turn", "hard").timeout_seconds,
        )
        if seconds < longest:
            raise RoutingTableError(
                f"AGENT_TURN_BUDGET_SECONDS is {seconds:g} but one model call may take {longest:g} s"
            )


def describe(exc: ValidationError) -> str:
    return "; ".join(f"{'.'.join(map(str, e['loc']))}: {e['msg']}" for e in exc.errors())


def parse_routing(version: int, text: str, *, timeout_override: float | None = None) -> RoutingTable:
    name = f"{ROUTING_KEY} v{version:03d}"
    try:
        document = _Document.model_validate(tomllib.loads(text))
    except tomllib.TOMLDecodeError as exc:
        raise RoutingTableError(f"{name} is not valid TOML: {exc}") from None
    except ValidationError as exc:
        raise RoutingTableError(f"{name} is not usable: {describe(exc)}") from None
    tasks = document.tasks
    return RoutingTable(version, tasks.patient_turn, timeout_override, tasks.draft, tasks.summary)


def load_routing(
    version: int = ACTIVE_ROUTING_VERSION, *, timeout_override: float | None = None
) -> RoutingTable:
    """Read and validate a version, or raise RoutingTableError naming every problem."""
    file = resources.files(__package__).joinpath(ROUTING_KEY, f"v{version:03d}.toml")
    if not file.is_file():
        raise RoutingTableError(f"{ROUTING_KEY} has no version {version}")
    return parse_routing(version, file.read_text(encoding="utf-8"), timeout_override=timeout_override)
