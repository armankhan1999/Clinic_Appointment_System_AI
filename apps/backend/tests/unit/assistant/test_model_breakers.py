"""P6-S02-AC4: while a model's breaker is open the boundary uses the configured fallback model, and with
none left the patient gets the deterministic reply with the hospital's phone in menu mode (P6-S02-T04)."""

import uuid

import httpx
import pytest
from langgraph.checkpoint.memory import InMemorySaver
from pydantic import SecretStr

from clinic.assistant.contracts import ModelCallFailedError, ModelReply, ModelRequest, UserMessage
from clinic.assistant.graph.nodes import text_for
from clinic.assistant.graph.supervisor import build_graph
from clinic.assistant.infra.vertex import GeminiGateway
from clinic.assistant.prompts.routing import load_routing
from clinic.shared.http import BreakerPolicy

from .test_chat_graph import TENANT_A, Gate, Script, run, turn

ROUTING = load_routing()
FLASH, FLASH_LITE = (ROUTING.route("patient_turn", tier).model for tier in ("hard", "default"))
DOWN = {"error": {"code": 503, "message": "The model is overloaded.", "status": "UNAVAILABLE"}}
REFUSED = {"error": {"code": 400, "message": "Bad request.", "status": "INVALID_ARGUMENT"}}
PHONE = "+91 80 4000 1234"


class Provider:
    """Answers 503 for the models in `down`, else a short text; keeps the model each call went to."""

    def __init__(self, *down: str) -> None:
        self.down = set(down)
        self.models: list[str] = []

    def __call__(self, request: httpx.Request) -> httpx.Response:
        model = request.url.path.rsplit("/", 1)[1].removesuffix(":generateContent")
        self.models.append(model)
        if model in self.down:
            return httpx.Response(503, json=DOWN)
        content = {"role": "model", "parts": [{"text": "Dr. Rao is free at 10:30."}]}
        return httpx.Response(200, json={"candidates": [{"content": content, "finishReason": "STOP"}]})


def hard_request() -> ModelRequest:
    return ModelRequest(
        ROUTING.route("patient_turn", "hard"),
        "You are the appointment assistant.",
        (UserMessage("Is Dr. Rao free?"),),
        retry_once=False,
        fallback=ROUTING.fallback("patient_turn", "hard"),
    )


def gateway(http: httpx.AsyncClient) -> GeminiGateway:
    # One failed call opens a breaker here, so the test needs no window of failures.
    return GeminiGateway.developer_api(
        SecretStr("test-key"), http_client=http, breaker=BreakerPolicy(min_calls=1)
    )


def test_only_the_hard_tier_has_a_fallback_and_it_is_flash_lite() -> None:
    assert ROUTING.fallback("patient_turn", "hard") == ROUTING.route("patient_turn", "default")
    assert ROUTING.fallback("patient_turn", "default") is None
    assert ROUTING.fallback("draft", "default") is None


async def test_flash_unavailable_falls_back_to_flash_lite_and_then_to_no_call() -> None:
    provider = Provider(FLASH)
    async with httpx.AsyncClient(transport=httpx.MockTransport(provider)) as http:
        gemini = gateway(http)
        with pytest.raises(ModelCallFailedError) as first:
            await gemini.generate(hard_request())  # flash fails; its breaker opens
        assert first.value.reason == "server_error"
        assert gemini.breaker(FLASH).state == "open"

        reply = await gemini.generate(hard_request())
        assert (reply.model, reply.message.text) == (FLASH_LITE, "Dr. Rao is free at 10:30.")
        assert provider.models == [FLASH, FLASH_LITE]

        provider.down.add(FLASH_LITE)
        with pytest.raises(ModelCallFailedError):
            await gemini.generate(hard_request())  # flash-lite fails too; its breaker opens
        with pytest.raises(ModelCallFailedError) as last:
            await gemini.generate(hard_request())
    assert (last.value.reason, last.value.usage) == ("circuit_open", None)
    assert provider.models == [FLASH, FLASH_LITE, FLASH_LITE]  # the last call was never sent


async def test_a_refusal_does_not_open_the_breaker() -> None:
    def refuse(request: httpx.Request) -> httpx.Response:
        return httpx.Response(400, json=REFUSED)

    async with httpx.AsyncClient(transport=httpx.MockTransport(refuse)) as http:
        gemini = gateway(http)
        with pytest.raises(ModelCallFailedError):
            await gemini.generate(hard_request())
    assert gemini.breaker(FLASH).state == "closed"


class Unavailable(Script):
    """Every model's breaker is open."""

    async def generate(self, request: ModelRequest) -> ModelReply:
        self.requests.append(request)
        raise ModelCallFailedError(
            "circuit_open", usage=None, provider="gemini_api", region="global", model=request.route.model,
            latency_ms=0,
        )  # fmt: skip


async def test_with_no_model_available_the_patient_gets_the_phone_and_the_menu() -> None:
    model = Unavailable()
    ctx = turn(model, Gate(), TENANT_A, uuid.uuid7())
    ctx.phone = PHONE
    state = await run(build_graph(InMemorySaver()), ctx, text="Is Dr. Rao free tomorrow?")

    assert [r.fallback for r in model.requests] == [None]  # a default-tier turn has no other model
    assert state["reply"] == text_for("unavailable", "en").replace("{phone}", PHONE)
    assert PHONE in state["reply"]
    assert state["buttons"][0][0]["payload"] == "v1:handoff:staff"
    assert state["guard"] == "model.circuit_open"
    assert ctx.handoff_reason is None  # menu mode: the patient chooses a person
