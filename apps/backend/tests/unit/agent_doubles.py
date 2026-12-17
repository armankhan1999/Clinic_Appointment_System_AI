"""Test doubles for the LLM adapter: the external dependency, never the loop under test."""

import asyncio
from collections.abc import Awaitable, Callable, Sequence
from functools import cache
from typing import Any

import httpx
from pydantic import SecretStr

from clinic.agent.llm import GeminiLLM, LlmTurn, LlmUnavailableError, ToolCall, TranscriptItem
from clinic.agent.prompt import SystemPrompt
from clinic.agent.tools import ToolSpec
from clinic.assistant.prompts.routing import ModelRoute, load_routing

ROUTING = load_routing()  # the table the bot runs with
PROMPT = SystemPrompt("rules", temperature=0.4, version_id="test.v001")


class ScriptedLLM:
    """Returns scripted turns in order and records every transcript it was given."""

    def __init__(self, *turns: LlmTurn | Exception) -> None:
        self._turns = list(turns)
        self.transcripts: list[list[TranscriptItem]] = []
        self.systems: list[str] = []

    async def generate(
        self,
        *,
        route: ModelRoute,
        system: str,
        temperature: float,
        transcript: Sequence[TranscriptItem],
        tools: Sequence[ToolSpec[Any]],
    ) -> LlmTurn:
        self.systems.append(system)
        self.transcripts.append(list(transcript))
        turn = self._turns.pop(0)
        if isinstance(turn, Exception):
            raise turn
        return turn


class SlowLLM:
    def __init__(self, seconds: float) -> None:
        self.seconds = seconds

    async def generate(
        self,
        *,
        route: ModelRoute,
        system: str,
        temperature: float,
        transcript: Sequence[TranscriptItem],
        tools: Sequence[ToolSpec[Any]],
    ) -> LlmTurn:
        await asyncio.sleep(self.seconds)
        return text_turn("too late")


def text_turn(text: str) -> LlmTurn:
    return LlmTurn(text=text, tool_calls=[], raw=None)


def call_turn(*calls: tuple[str, dict[str, Any]]) -> LlmTurn:
    return LlmTurn(
        text=None,
        tool_calls=[ToolCall(id=f"call-{i}", name=name, args=args) for i, (name, args) in enumerate(calls)],
        raw=None,
    )


UNAVAILABLE = LlmUnavailableError("simulated outage")


NOT_A_KEY = "not-a-real-key"
type HttpHandler = Callable[[httpx.Request], Awaitable[httpx.Response]]


class _Wire:
    """The provider's end of the HTTP connection; the test that runs sets what it answers."""

    handler: HttpHandler

    async def __call__(self, request: httpx.Request) -> httpx.Response:
        return await self.handler(request)


_wire = _Wire()


@cache
def _gemini() -> GeminiLLM:
    client = httpx.AsyncClient(transport=httpx.MockTransport(_wire))
    return GeminiLLM(SecretStr(NOT_A_KEY), http_client=client)


def gemini_answering(handler: HttpHandler) -> GeminiLLM:
    """The real GeminiLLM over a fake transport (no network). One client for every test: the SDK reads the CA
    bundle twice for each client it makes, about two seconds of CPU time."""
    _wire.handler = handler
    return _gemini()
