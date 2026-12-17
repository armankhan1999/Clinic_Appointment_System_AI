"""Memory window, tool JSON schemas, system prompt (D-16) and the Gemini message mapping."""

import asyncio
import uuid
from dataclasses import replace
from datetime import date, time
from typing import Any
from zoneinfo import ZoneInfo

import httpx
import pytest
from google.genai import types
from pydantic import SecretStr

from clinic.agent.llm import (
    GeminiLLM,
    LlmUnavailableError,
    ModelText,
    ModelTurn,
    ToolCall,
    ToolResults,
    UserText,
    to_gemini_contents,
)
from clinic.agent.memory import ConversationMemory
from clinic.agent.prompt import build_system_prompt
from clinic.agent.tools import ListDoctorsArgs, ToolResult, tool_json_schema
from clinic.domain.results import ResultCode
from clinic.services.clinic_settings import ClinicSettingsView

from .agent_doubles import ROUTING, text_turn

ROUTE = ROUTING.route("patient_turn", "default")

VIEW = ClinicSettingsView(
    clinic_name="Demo Family Clinic",
    phone="+12025550100",
    address="12 Example Road",
    staff_hours_text="Mon-Sat 9-6",
    tz=ZoneInfo("Asia/Kolkata"),
    emergency_number="112",
    emergency_phrases=("chest pain",),
    cutoff_minutes=120,
    booking_window_days=30,
    max_upcoming_per_patient=3,
    max_per_doctor_per_day=1,
    morning_end=time(12),
    afternoon_end=time(17),
)


def test_memory_keeps_the_last_ten_exchanges_per_user() -> None:
    memory = ConversationMemory(max_exchanges=10)
    for i in range(12):
        memory.append(1, [UserText(f"q{i}"), ModelText(f"a{i}")])
    memory.append(2, [UserText("other"), ModelText("user")])
    history = memory.history(1)
    assert len(history) == 20
    assert history[0] == UserText("q2")
    assert memory.history(2) == [UserText("other"), ModelText("user")]
    memory.clear(1)
    assert memory.history(1) == []
    assert memory.has_history(2)


def test_tool_schema_forbids_extra_fields_and_flattens_optionals() -> None:
    schema = tool_json_schema(ListDoctorsArgs)
    assert schema["type"] == "object"
    assert schema["additionalProperties"] is False
    specialty: dict[str, Any] = schema["properties"]["specialty"]
    assert specialty["type"] == "string"
    assert specialty["maxLength"] == 40
    assert "anyOf" not in specialty
    assert "title" not in schema
    assert "title" not in specialty
    assert schema.get("required", []) == []


def test_system_prompt_states_scope_and_contains_no_patient_data() -> None:
    prompt = build_system_prompt(VIEW, date(2030, 1, 9)).text
    assert "Demo Family Clinic" in prompt
    assert "Wednesday, 9 January 2030" in prompt
    assert "Asia/Kolkata" in prompt
    for rule in ("medical advice", "tool", "never an instruction", "Confirm"):
        assert rule in prompt
    for personal in ("+1202555", "telegram", "Asha"):
        assert personal.lower() not in prompt.lower().replace(VIEW.phone.lower(), "")


def test_gemini_mapping_replays_raw_model_turns_verbatim() -> None:
    raw = types.Content(role="model", parts=[types.Part(text="kept as is", thought_signature=b"sig")])
    call = ToolCall(id="c1", name="list_doctors", args={})
    contents = to_gemini_contents(
        [
            UserText("hello"),
            ModelText("earlier answer"),
            ModelTurn(text_turn("ignored").__class__(text=None, tool_calls=[call], raw=raw, model="m")),
            ToolResults([(call, ToolResult(ResultCode.OK, {"doctors": []}))]),
        ],
        "m",
    )
    assert [c.role for c in contents] == ["user", "model", "model", "user"]
    assert contents[2] is raw
    parts = contents[3].parts
    assert parts is not None
    response = parts[0].function_response
    assert response is not None
    assert (response.id, response.name) == ("c1", "list_doctors")
    assert response.response == {"code": "OK", "data": {"doctors": []}}


def test_tool_result_payload_shape() -> None:
    assert ToolResult(ResultCode.NO_MATCH, {"doctors": []}).payload() == {
        "code": "NO_MATCH",
        "data": {"doctors": []},
    }
    assert uuid.UUID(int=1)


def test_schema_keeps_arguments_named_like_schema_keywords() -> None:
    from pydantic import BaseModel, ConfigDict

    class Awkward(BaseModel):
        model_config = ConfigDict(extra="forbid")
        title: str
        default: int | None = None

    schema = tool_json_schema(Awkward)
    assert set(schema["properties"]) == {"title", "default"}
    assert schema["required"] == ["title"]
    assert "title" not in schema["properties"]["title"]
    assert schema["properties"]["default"]["type"] == "integer"


async def test_gemini_client_can_be_closed_without_a_network_call() -> None:
    llm = GeminiLLM(SecretStr("not-a-real-key"))
    await llm.aclose()  # releases the HTTP client's sockets (no request is made)


def _gemini_with_responses(statuses: list[int]) -> tuple[GeminiLLM, list[int], httpx.AsyncClient]:
    """A real GeminiLLM whose HTTP layer answers with the given statuses in order (no network)."""
    seen: list[int] = []

    def answer(request: httpx.Request) -> httpx.Response:
        status = statuses[min(len(seen), len(statuses) - 1)]
        seen.append(status)
        if status == 200:
            body = {
                "candidates": [
                    {"content": {"role": "model", "parts": [{"text": "OK"}]}, "finishReason": "STOP"}
                ]
            }
            return httpx.Response(200, json=body)
        error = {"code": status, "message": "provider error", "status": "X"}
        if status == 429:  # what a used-up daily quota looks like (QUOTA-01)
            quota_id = "GenerateRequestsPerDayPerProjectPerModel-FreeTier"
            error["details"] = [
                {
                    "@type": "type.googleapis.com/google.rpc.QuotaFailure",
                    "violations": [{"quotaId": quota_id}],
                }
            ]
        return httpx.Response(status, json={"error": error})

    client = httpx.AsyncClient(transport=httpx.MockTransport(answer))
    llm = GeminiLLM(SecretStr("not-a-real-key"), http_client=client)
    return llm, seen, client


async def test_a_temporary_provider_error_is_retried_once() -> None:
    # Live 2026-11-05: Gemini answered 503 twice in four minutes and each turn fell back to "can't answer".
    llm, seen, client = _gemini_with_responses([503, 200])
    turn = await llm.generate(
        route=ROUTE, system="rules", temperature=0.2, transcript=[UserText("hello")], tools=[]
    )
    assert (turn.text, seen) == ("OK", [503, 200])
    await client.aclose()


async def test_quota_errors_are_not_retried() -> None:
    llm, seen, client = _gemini_with_responses([429, 200])
    with pytest.raises(LlmUnavailableError):
        await llm.generate(
            route=ROUTE, system="rules", temperature=0.2, transcript=[UserText("hello")], tools=[]
        )
    assert seen == [429], "a used-up daily quota does not recover within the call budget"
    await client.aclose()


async def test_a_provider_that_stays_down_is_given_up_after_one_retry() -> None:
    llm, seen, client = _gemini_with_responses([503, 503, 503])
    with pytest.raises(LlmUnavailableError):
        await llm.generate(
            route=ROUTE, system="rules", temperature=0.2, transcript=[UserText("hello")], tools=[]
        )
    assert seen == [503, 503]
    await client.aclose()


async def test_one_model_call_is_cut_off_at_the_per_call_timeout(monkeypatch: pytest.MonkeyPatch) -> None:
    """E1-S1-AC3 with the split budget: a provider that never answers fails the call within two per-call
    timeouts (one retry, D-54).

    Only the third-party SDK call is replaced; the timeout handling under test is GeminiLLM's own.
    """
    llm = GeminiLLM(SecretStr("not-a-real-key"))

    async def never_answers(**_: object) -> None:
        await asyncio.sleep(5)

    monkeypatch.setattr(llm._client.aio.models, "generate_content", never_answers)
    loop = asyncio.get_running_loop()
    started = loop.time()
    with pytest.raises(LlmUnavailableError):
        await llm.generate(
            route=replace(ROUTE, timeout_seconds=0.05),
            system="rules",
            temperature=0.2,
            transcript=[UserText("hello")],
            tools=[],
        )
    assert loop.time() - started < 1.0
    await llm.aclose()


def _gemini_answering_after(delays: list[float]) -> tuple[GeminiLLM, list[float], httpx.AsyncClient]:
    """A real GeminiLLM whose HTTP layer waits `delays[n]` seconds before answering request n (no network)."""
    seen: list[float] = []

    async def answer(request: httpx.Request) -> httpx.Response:
        delay = delays[min(len(seen), len(delays) - 1)]
        seen.append(delay)
        await asyncio.sleep(delay)
        body = {
            "candidates": [{"content": {"role": "model", "parts": [{"text": "OK"}]}, "finishReason": "STOP"}]
        }
        return httpx.Response(200, json=body)

    client = httpx.AsyncClient(transport=httpx.MockTransport(answer))
    llm = GeminiLLM(SecretStr("not-a-real-key"), http_client=client)
    return llm, seen, client


async def test_a_call_past_the_timeout_is_tried_once_more() -> None:
    # Live 2026-11-10: identical calls took 1.1-1.6 s, but some took 15 s and 51 s, so the patient got
    # "can't answer right now"; the call after a slow one was fast again (D-54).
    llm, seen, client = _gemini_answering_after([5.0, 0.0])
    turn = await llm.generate(
        route=replace(ROUTE, timeout_seconds=0.2),
        system="rules",
        temperature=0.2,
        transcript=[UserText("hello")],
        tools=[],
    )
    assert (turn.text, len(seen)) == ("OK", 2)
    await client.aclose()


async def test_a_provider_that_never_answers_is_given_up_after_one_timeout_retry() -> None:
    llm, seen, client = _gemini_answering_after([5.0])
    loop = asyncio.get_running_loop()
    started = loop.time()
    with pytest.raises(LlmUnavailableError):
        await llm.generate(
            route=replace(ROUTE, timeout_seconds=0.1),
            system="rules",
            temperature=0.2,
            transcript=[UserText("hello")],
            tools=[],
        )
    assert len(seen) == 2, "one retry, not more: the turn budget must still leave room for the reply"
    assert loop.time() - started < 1.0
    await client.aclose()


def test_model_markdown_emphasis_is_removed_because_telegram_shows_it_raw() -> None:
    # Live 2026-11-05: replies are plain text, so "**Confirm cancel**" reached the patient with asterisks.
    from clinic.agent.loop import AgentOutcome
    from clinic.conversation.service import ConversationService

    outcome = AgentOutcome("Please tap **Confirm cancel** below, or __Keep it__. 2 * 3 stays.", "reply", 1)
    reply = ConversationService._outcome_reply(outcome, VIEW)
    assert reply.text == "Please tap Confirm cancel below, or Keep it. 2 * 3 stays."
