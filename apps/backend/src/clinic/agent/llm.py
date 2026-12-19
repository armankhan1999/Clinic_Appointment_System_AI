"""LLM adapter boundary: a provider-neutral transcript plus the Gemini implementation (D-03, D-16).

Gemini 3 models attach thought signatures to function-call turns and reject a follow-up request
whose history drops them (verified 2026-11-03: HTTP 400 "Function call is missing a
thought_signature"). Model turns are therefore replayed from the provider's raw content.
"""

from __future__ import annotations

import asyncio
import json
import random
import re
import time
from collections.abc import Sequence
from dataclasses import dataclass, field
from typing import TYPE_CHECKING, Any, Literal, Protocol

import httpx
import structlog
from google import genai
from google.genai import errors as genai_errors
from google.genai import types
from pydantic import SecretStr

from clinic.assistant.prompts.routing import ModelRoute
from clinic.observability import safe_exception_fields

if TYPE_CHECKING:
    from clinic.agent.tools import ToolResult, ToolSpec

log = structlog.get_logger(__name__)

# A model call is sent at most twice, whatever fails (P6-S01-AC4), so the SDK's own retries are off.
SDK_RETRIES_OFF = types.HttpRetryOptions(attempts=1)
RETRY_WAIT_SECONDS = 0.5
RETRY_JITTER_SECONDS = 0.25
# A longer wait than this is not worth the patient's time: the fallback with the phone number comes first.
MAX_RETRY_WAIT_SECONDS = 2.0
_jitter = random.SystemRandom()


class LlmUnavailableError(Exception):
    """The model could not produce a usable turn (outage, timeout, quota, blocked or empty response)."""


@dataclass(frozen=True)
class ToolCall:
    id: str | None
    name: str
    args: dict[str, Any]


@dataclass(frozen=True)
class LlmTurn:
    text: str | None
    tool_calls: list[ToolCall]
    raw: object = field(default=None, compare=False, repr=False)  # provider message, replayed verbatim
    model: str | None = None  # which model wrote `raw`


@dataclass(frozen=True)
class UserText:
    text: str


@dataclass(frozen=True)
class ModelText:
    text: str
    trusted: bool = False  # written by code (e.g. a booking result), not by the model


@dataclass(frozen=True)
class ModelTurn:
    turn: LlmTurn


@dataclass(frozen=True)
class ToolResults:
    results: list[tuple[ToolCall, ToolResult]]


type TranscriptItem = UserText | ModelText | ModelTurn | ToolResults


type FailureReason = Literal[
    "timeout", "server_error", "connection", "rate_limited", "quota_exhausted", "rejected", "unexpected"
]


@dataclass(frozen=True)
class _Failure:
    reason: FailureReason
    status: int | None = None
    retry_after: float | None = None  # seconds; None when sending the same request again cannot help


def _short_wait() -> float:
    return RETRY_WAIT_SECONDS + _jitter.uniform(0, RETRY_JITTER_SECONDS)


def _rate_limit_failure(exc: genai_errors.APIError) -> _Failure:
    """Google puts the quota's name and the wait it asks for into the error body (RetryInfo, QuotaFailure)."""
    body = json.dumps(exc.details)
    if re.search(r'"quotaId": "[^"]*PerDay', body):
        return _Failure("quota_exhausted", exc.code)
    asked = re.search(r'"retryDelay": "(\d+(?:\.\d+)?)s"', body)
    wait = max(_short_wait(), float(asked[1])) if asked else _short_wait()
    return _Failure("rate_limited", exc.code, wait if wait <= MAX_RETRY_WAIT_SECONDS else None)


def _failure(exc: Exception) -> _Failure:
    match exc:
        case TimeoutError() | httpx.TimeoutException():
            # The free tier sometimes takes 15-51 s for a call that usually takes about 1.2 s, and the next
            # one is fast again (D-54). The patient has already waited, so it goes out at once.
            return _Failure("timeout", retry_after=0)
        case genai_errors.APIError(code=429):
            return _rate_limit_failure(exc)
        case genai_errors.APIError():
            if exc.code >= 500:
                return _Failure("server_error", exc.code, _short_wait())
            return _Failure("rejected", exc.code)
        case httpx.TransportError() | OSError():
            return _Failure("connection", retry_after=_short_wait())
        case _:
            return _Failure("unexpected")


class LLM(Protocol):
    async def generate(
        self,
        *,
        route: ModelRoute,
        system: str,
        temperature: float,
        transcript: Sequence[TranscriptItem],
        tools: Sequence[ToolSpec[Any]],
    ) -> LlmTurn: ...


def _model_turn_content(turn: LlmTurn, model: str) -> types.Content:
    # Another model's turn goes without its thought signatures. The provider requires them only within the
    # current turn, and a turn never changes model.
    if isinstance(turn.raw, types.Content) and turn.model == model:
        return turn.raw
    parts = [
        types.Part(function_call=types.FunctionCall(id=c.id, name=c.name, args=c.args))
        for c in turn.tool_calls
    ]
    if turn.text:
        parts.insert(0, types.Part.from_text(text=turn.text))
    return types.Content(role="model", parts=parts)


def to_gemini_contents(transcript: Sequence[TranscriptItem], model: str) -> list[types.Content]:
    contents: list[types.Content] = []
    for item in transcript:
        match item:
            case UserText(text):
                contents.append(types.Content(role="user", parts=[types.Part.from_text(text=text)]))
            case ModelText(text, _):
                contents.append(types.Content(role="model", parts=[types.Part.from_text(text=text)]))
            case ModelTurn(turn):
                contents.append(_model_turn_content(turn, model))
            case ToolResults(results):
                parts = [
                    types.Part(
                        function_response=types.FunctionResponse(
                            id=call.id, name=call.name, response=result.payload()
                        )
                    )
                    for call, result in results
                ]
                contents.append(types.Content(role="user", parts=parts))
    return contents


class GeminiLLM:
    def __init__(self, api_key: SecretStr, *, http_client: httpx.AsyncClient | None = None) -> None:
        self._client = genai.Client(
            api_key=api_key.get_secret_value(),
            http_options=types.HttpOptions(retry_options=SDK_RETRIES_OFF, httpx_async_client=http_client),
        )

    async def aclose(self) -> None:
        """Release the HTTP client's connections (process shutdown, test sessions)."""
        await self._client.aio.aclose()

    async def generate(
        self,
        *,
        route: ModelRoute,
        system: str,
        temperature: float,
        transcript: Sequence[TranscriptItem],
        tools: Sequence[ToolSpec[Any]],
    ) -> LlmTurn:
        from clinic.agent.tools import tool_json_schema

        declarations = [
            types.FunctionDeclaration(
                name=spec.name,
                description=spec.description,
                parameters_json_schema=tool_json_schema(spec.args_model),
            )
            for spec in tools
        ]
        config = types.GenerateContentConfig(
            system_instruction=system,
            tools=[types.Tool(function_declarations=declarations)] if declarations else None,
            automatic_function_calling=types.AutomaticFunctionCallingConfig(disable=True),
            temperature=temperature,
            max_output_tokens=route.max_output_tokens,
            thinking_config=types.ThinkingConfig(
                thinking_level=types.ThinkingLevel(route.thinking_level.upper())
            )
            if route.thinking_level
            else None,
        )
        contents = to_gemini_contents(transcript, route.model)
        response = await self._call(route, contents, config)
        candidates = response.candidates or []
        content = candidates[0].content if candidates else None
        if content is None or not content.parts:
            log.warning("llm_empty_response", task=route.task, model=route.model)
            raise LlmUnavailableError("empty response")
        calls = [
            ToolCall(id=c.id, name=c.name or "", args=dict(c.args or {}))
            for c in response.function_calls or []
        ]
        text = "".join(part.text for part in content.parts if part.text and not part.thought)
        return LlmTurn(text=text or None, tool_calls=calls, raw=content, model=route.model)

    async def _call(
        self, route: ModelRoute, contents: list[types.Content], config: types.GenerateContentConfig
    ) -> types.GenerateContentResponse:
        """Send the request, and once more when that can help; then the caller answers without the model."""
        facts = {
            "task": route.task,
            "tier": route.tier,
            "model": route.model,
            "routing_version": route.routing_version,
        }
        started = time.perf_counter()
        attempts = 0
        while True:
            attempts += 1
            try:
                async with asyncio.timeout(route.timeout_seconds):
                    response = await self._client.aio.models.generate_content(
                        model=route.model, contents=contents, config=config
                    )
            # Any failure, not only the provider's error classes: a credential exchange that fails raises
            # its own (P6-S01-AC5), and the patient gets the same fallback. Cancellation still propagates.
            except Exception as exc:
                failure = _failure(exc)
                if failure.retry_after is not None and attempts == 1:
                    log.warning("llm_retry", reason=failure.reason, status=failure.status, **facts)
                    await asyncio.sleep(failure.retry_after)
                    continue
                log.warning(
                    "llm_unavailable",
                    reason=failure.reason,
                    status=failure.status,
                    attempts=attempts,
                    duration_ms=int((time.perf_counter() - started) * 1000),
                    **facts,
                    **safe_exception_fields(exc),  # the message can hold the provider's error body
                )
                raise LlmUnavailableError(failure.reason) from exc
            log.info(
                "llm_call",
                attempts=attempts,
                duration_ms=int((time.perf_counter() - started) * 1000),
                served_by=response.model_version,  # Google can route a model name to a newer model
                **facts,
            )
            return response
