"""The Phase 2 model boundary: the only assistant module that imports google-genai (backend LLD 9.2, 9.10).

`GeminiGateway` implements `assistant.contracts.ModelGateway`. Every call reports the tokens its response
counted, so the caller can write the one `ai_usage` row per call (P6-S07): in = prompt (cached part included)
plus tool-use prompt, out = candidates plus thoughts. The SDK documents total_token_count as the sum of those
four counts (google-genai 2.34.0, GenerateContentResponseUsageMetadata).

Until the Vertex AI client of P6-S01 exists (workload identity federation, asia-south1), the gateway runs on
the Gemini Developer API with an API key, outside production only: `build_model_gateway` gives no gateway in
production, so no Phase 2 path sends text to the free tier there (ADR-213), and every AI screen says AI is not
available. Phase 1's bot keeps its own client (clinic.agent.llm) unchanged.

Retries follow D-79, as Phase 1's client does: when the request asks for it, one more attempt after a timeout,
a 5xx, a connection error or a 429 whose wait is at most 2 s; never after a daily quota or another 4xx.

Each model has its own circuit breaker with the semantics of `shared/http.py` (P4-S05; P6-S02-T04): a
timeout, a 5xx, a connection error or a 429 counts against the model, since Google rations and fails per
model. While a model's breaker is open its calls are not sent: the request's configured fallback model takes
the call if its own breaker admits it, otherwise the call fails as `circuit_open` and the caller answers
without a model. The fallback is another model of the same provider and region only (ADR-228).
"""

from __future__ import annotations

import asyncio
import json
import random
import re
import time
from collections.abc import Callable, Sequence
from dataclasses import dataclass
from typing import Final, Literal

import httpx
import structlog
from google import genai
from google.genai import errors as genai_errors
from google.genai import types
from opentelemetry import metrics
from pydantic import SecretStr

from clinic.assistant.contracts import (
    EMBEDDING_DIMENSIONS,
    Message,
    ModelCallFailedError,
    ModelFailure,
    ModelMessage,
    ModelReply,
    ModelRequest,
    TokenUsage,
    ToolCall,
    ToolResponses,
    UsageRecord,
    UserMessage,
)
from clinic.shared.http import Admission, BreakerPolicy, CircuitBreaker
from clinic.shared.observability import safe_exception_fields

log = structlog.get_logger(__name__)

# What ai_usage records for a call through the Developer API: it has no region of its own.
DEVELOPER_API: Final = ("gemini_api", "global")
# The Developer API's embedding model; Vertex AI's text-embedding-005 in asia-south1 replaces it with P6-S01.
EMBEDDING_MODEL: Final = "gemini-embedding-001"
EMBED_TIMEOUT_S: Final = 3.0
# A model call is sent at most twice (P6-S01-AC4), so the SDK's own retries are off.
_SDK_RETRIES_OFF: Final = types.HttpRetryOptions(attempts=1)
_RETRY_WAIT_S: Final = 0.5
_RETRY_JITTER_S: Final = 0.25
_MAX_RETRY_WAIT_S: Final = 2.0
# Outcomes that say the model is not serving; any other answer, a refusal included, says it is.
_MODEL_DOWN: Final[frozenset[ModelFailure]] = frozenset(
    {"timeout", "server_error", "connection", "rate_limited", "quota_exhausted"}
)
_jitter = random.SystemRandom()


@dataclass(frozen=True, slots=True)
class _Failure:
    reason: ModelFailure
    status: int | None = None
    retry_after: float | None = None  # seconds; None when the same request cannot do better


def _short_wait() -> float:
    return _RETRY_WAIT_S + _jitter.uniform(0, _RETRY_JITTER_S)


def _rate_limit_failure(exc: genai_errors.APIError) -> _Failure:
    """Google puts the quota's name and the wait it asks for into the error body (RetryInfo, QuotaFailure)."""
    body = json.dumps(exc.details)
    if re.search(r'"quotaId": "[^"]*PerDay', body):
        return _Failure("quota_exhausted", exc.code)
    asked = re.search(r'"retryDelay": "(\d+(?:\.\d+)?)s"', body)
    wait = max(_short_wait(), float(asked[1])) if asked else _short_wait()
    return _Failure("rate_limited", exc.code, wait if wait <= _MAX_RETRY_WAIT_S else None)


def _failure(exc: Exception) -> _Failure:
    match exc:
        case TimeoutError() | httpx.TimeoutException():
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


def usage_of(response: types.GenerateContentResponse) -> TokenUsage:
    """The response's own counts; a response without usage metadata counts none."""
    meta = response.usage_metadata
    if meta is None:
        return TokenUsage(0, 0)
    tokens_in = (meta.prompt_token_count or 0) + (meta.tool_use_prompt_token_count or 0)
    tokens_out = (meta.candidates_token_count or 0) + (meta.thoughts_token_count or 0)
    return TokenUsage(tokens_in, tokens_out)


def _model_content(message: ModelMessage, model: str) -> types.Content:
    # Another model's turn goes without its thought signatures: they are checked only within the current
    # turn, and a turn never changes model.
    if isinstance(message.raw, types.Content) and message.model == model:
        return message.raw
    parts = [
        types.Part(function_call=types.FunctionCall(id=call.id, name=call.name, args=dict(call.args)))
        for call in message.tool_calls
    ]
    if message.text:
        parts.insert(0, types.Part.from_text(text=message.text))
    return types.Content(role="model", parts=parts)


def to_contents(messages: Sequence[Message], model: str) -> list[types.Content]:
    contents: list[types.Content] = []
    for message in messages:
        match message:
            case UserMessage(text):
                contents.append(types.Content(role="user", parts=[types.Part.from_text(text=text)]))
            case ModelMessage():
                contents.append(_model_content(message, model))
            case ToolResponses(responses):
                parts = [
                    types.Part(
                        function_response=types.FunctionResponse(
                            id=each.call.id, name=each.call.name, response=dict(each.payload)
                        )
                    )
                    for each in responses
                ]
                contents.append(types.Content(role="user", parts=parts))
    return contents


def _config(request: ModelRequest) -> types.GenerateContentConfig:
    route = request.route
    declarations = [
        types.FunctionDeclaration(
            name=tool.name, description=tool.description, parameters_json_schema=dict(tool.parameters)
        )
        for tool in request.tools
    ]
    return types.GenerateContentConfig(
        system_instruction=request.system,
        tools=[types.Tool(function_declarations=declarations)] if declarations else None,
        automatic_function_calling=types.AutomaticFunctionCallingConfig(disable=True),
        temperature=request.temperature,
        max_output_tokens=route.max_output_tokens,
        thinking_config=types.ThinkingConfig(thinking_level=types.ThinkingLevel(route.thinking_level.upper()))
        if route.thinking_level
        else None,
    )


class GeminiGateway:
    """`ModelGateway` over google-genai. One per process: the client keeps its connections."""

    def __init__(
        self,
        client: genai.Client,
        *,
        provider: str,
        region: str,
        clock: Callable[[], float] = time.perf_counter,
        breaker: BreakerPolicy | None = None,
        breaker_clock: Callable[[], float] = time.monotonic,
    ) -> None:
        self._client = client
        self._provider = provider
        self._region = region
        self._clock = clock
        self._breaker_policy = breaker or BreakerPolicy()
        self._breaker_clock = breaker_clock
        self._transitions = metrics.get_meter(__name__).create_counter(
            "circuit_breaker_transitions",
            description="Circuit breaker state changes per provider and account",
        )
        self._breakers: dict[str, CircuitBreaker] = {}

    @classmethod
    def developer_api(
        cls,
        api_key: SecretStr,
        *,
        http_client: httpx.AsyncClient | None = None,
        breaker: BreakerPolicy | None = None,
    ) -> GeminiGateway:
        client = genai.Client(
            api_key=api_key.get_secret_value(),
            http_options=types.HttpOptions(retry_options=_SDK_RETRIES_OFF, httpx_async_client=http_client),
        )
        provider, region = DEVELOPER_API
        return cls(client, provider=provider, region=region, breaker=breaker)

    async def aclose(self) -> None:
        await self._client.aio.aclose()

    async def embed(
        self,
        texts: Sequence[str],
        *,
        task: Literal["query", "document"],
        usage: list[UsageRecord] | None = None,
    ) -> list[list[float]]:
        """`Embedder` for knowledge search (E10-S04): one call for the batch, no retry, a short timeout."""
        started = self._clock()
        config = types.EmbedContentConfig(
            task_type="RETRIEVAL_QUERY" if task == "query" else "RETRIEVAL_DOCUMENT",
            output_dimensionality=EMBEDDING_DIMENSIONS,
        )
        contents: list[types.ContentUnion] = [*texts]
        try:
            async with asyncio.timeout(EMBED_TIMEOUT_S):
                response = await self._client.aio.models.embed_content(
                    model=EMBEDDING_MODEL, contents=contents, config=config
                )
        except Exception as exc:  # the caller searches by text alone; cancellation still propagates
            failure = _failure(exc)
            latency_ms = int((self._clock() - started) * 1000)
            log.warning(
                "embedding_unavailable",
                reason=failure.reason,
                status=failure.status,
                **safe_exception_fields(exc),
            )
            raise self._failed(failure.reason, None, EMBEDDING_MODEL, latency_ms) from exc
        vectors = [list(each.values or []) for each in response.embeddings or []]
        latency_ms = int((self._clock() - started) * 1000)
        if len(vectors) != len(texts) or any(len(v) != EMBEDDING_DIMENSIONS for v in vectors):
            raise self._failed("empty", None, EMBEDDING_MODEL, latency_ms)
        if usage is not None:
            usage.append(self._embedding_usage(texts, response, latency_ms))
        return vectors

    def _embedding_usage(
        self, texts: Sequence[str], response: types.EmbedContentResponse, latency_ms: int
    ) -> UsageRecord:
        reported = sum(
            int(each.statistics.token_count or 0) for each in response.embeddings or [] if each.statistics
        )
        # Vertex AI reports each input's token count; the Developer API does not (google-genai 2.34 fills
        # `statistics` on Vertex AI only). Then the input's characters are counted instead, so for this
        # model tokens_in holds characters, the unit Vertex AI prices text embeddings in.
        counted = reported or sum(len(text) for text in texts)
        return UsageRecord(
            "embedding",
            TokenUsage(counted, 0),
            "ok",
            self._provider,
            self._region,
            EMBEDDING_MODEL,
            latency_ms,
        )

    def breaker(self, model: str) -> CircuitBreaker:
        """The model's breaker; its account label is the model's name."""
        if (found := self._breakers.get(model)) is None:
            found = CircuitBreaker(
                self._provider, model, self._breaker_policy, self._breaker_clock, self._transitions
            )
            self._breakers[model] = found
        return found

    async def generate(self, request: ModelRequest) -> ModelReply:
        route = request.route
        admission = self._admit(request)
        if admission is None and request.fallback is not None:
            fallback = ModelRequest(
                request.fallback,
                request.system,
                request.messages,
                request.tools,
                request.temperature,
                request.retry_once,
            )
            if (admission := self._admit(fallback)) is not None:
                log.warning(
                    "model_fallback", task=route.task, model=route.model, fallback=fallback.route.model
                )
                request = fallback
        if admission is None:
            log.warning("model_circuit_open", task=route.task, model=route.model)
            raise self._failed("circuit_open", None, route.model, 0)
        failed: bool | None = None
        try:
            reply = await self._generate(request)
        except ModelCallFailedError as failure:
            failed = failure.reason in _MODEL_DOWN
            raise
        else:
            failed = False
            return reply
        finally:
            self.breaker(request.route.model).record(admission, failed=failed)

    def _admit(self, request: ModelRequest) -> Admission | None:
        route = request.route
        attempts = 2 if request.retry_once else 1
        # A probe is given up for lost after its whole call could have ended: every attempt and the wait.
        return self.breaker(route.model).admit(attempts * route.timeout_seconds + _MAX_RETRY_WAIT_S)

    async def _generate(self, request: ModelRequest) -> ModelReply:
        route = request.route
        started = self._clock()
        response = await self._send(request, to_contents(request.messages, route.model), _config(request))
        latency_ms = int((self._clock() - started) * 1000)
        usage = usage_of(response)
        candidates = response.candidates or []
        content = candidates[0].content if candidates else None
        if content is None or not content.parts:
            # A blocked or empty answer still costs what the provider counted (P6-S07-AC2).
            finish = candidates[0].finish_reason if candidates else None
            log.warning(
                "model_empty_response", task=route.task, model=route.model, finish_reason=str(finish or "")
            )
            raise self._failed("empty", usage, route.model, latency_ms)
        calls = tuple(
            ToolCall(id=call.id, name=call.name or "", args=dict(call.args or {}))
            for call in response.function_calls or []
        )
        text = "".join(part.text for part in content.parts if part.text and not part.thought)
        return ModelReply(
            message=ModelMessage(text or None, calls, raw=content, model=route.model),
            usage=usage,
            provider=self._provider,
            region=self._region,
            model=route.model,
            served_by=response.model_version,
            latency_ms=latency_ms,
        )

    def _failed(
        self, reason: ModelFailure, usage: TokenUsage | None, model: str, latency_ms: int
    ) -> ModelCallFailedError:
        return ModelCallFailedError(
            reason,
            usage=usage,
            provider=self._provider,
            region=self._region,
            model=model,
            latency_ms=latency_ms,
        )

    async def _send(
        self, request: ModelRequest, contents: list[types.Content], config: types.GenerateContentConfig
    ) -> types.GenerateContentResponse:
        route = request.route
        facts = {
            "task": route.task,
            "tier": route.tier,
            "model": route.model,
            "routing_version": route.routing_version,
        }
        started = self._clock()
        attempts = 0
        while True:
            attempts += 1
            try:
                async with asyncio.timeout(route.timeout_seconds):
                    response = await self._client.aio.models.generate_content(
                        model=route.model, contents=contents, config=config
                    )
            # Any failure, not only the provider's error classes: a failed credential exchange raises its own,
            # and the caller answers without the model the same way. Cancellation still propagates.
            except Exception as exc:
                failure = _failure(exc)
                if request.retry_once and failure.retry_after is not None and attempts == 1:
                    log.warning("model_retry", reason=failure.reason, status=failure.status, **facts)
                    await asyncio.sleep(failure.retry_after)
                    continue
                latency_ms = int((self._clock() - started) * 1000)
                log.warning(
                    "model_unavailable",
                    reason=failure.reason,
                    status=failure.status,
                    attempts=attempts,
                    duration_ms=latency_ms,
                    **facts,
                    **safe_exception_fields(exc),  # the message can hold the provider's error body
                )
                # No response, so no counts: nothing is known to be billed (P6-S07-AC2).
                raise self._failed(failure.reason, None, route.model, latency_ms) from exc
            log.info(
                "model_call",
                attempts=attempts,
                duration_ms=int((self._clock() - started) * 1000),
                served_by=response.model_version,
                **facts,
            )
            return response


def build_model_gateway(env: str, api_key: SecretStr | None) -> GeminiGateway | None:
    """The process's gateway, or None when no model may be used here.

    Production gets none until the Vertex AI client of P6-S01 is built: the Developer API key is the free
    tier, and patient text never goes there (ADR-213, NFR-AI-5). Elsewhere a missing key gives none too; the
    AI screens then say AI is not available and the manual work goes on.
    """
    if env == "production":
        log.warning("model_gateway_not_configured", reason="vertex_ai_not_built")
        return None
    if api_key is None or not api_key.get_secret_value():
        log.warning("model_gateway_not_configured", reason="no_api_key")
        return None
    return GeminiGateway.developer_api(api_key)
