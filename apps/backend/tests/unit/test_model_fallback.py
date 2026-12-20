"""P6-S01-T05 (P6-S01-AC4, the fallback half of AC5): a failed model call is sent once more, then the patient
gets the fixed fallback with the hospital's phone number inside the turn budget, counted once per tenant.

The real GeminiLLM, loop and conversation service run over a fake HTTP transport. No network, no database.
"""

import asyncio
import time
from dataclasses import replace
from typing import Any
from uuid import UUID

import httpx
import pytest
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from clinic.agent.llm import LlmTurn, LlmUnavailableError, UserText
from clinic.agent.loop import AgentLoop, AuditEntry
from clinic.agent.memory import ConversationMemory
from clinic.agent.tools import AgentServices, ToolContext, ToolRegistry
from clinic.conversation.service import ConversationService
from clinic.domain.messages import IncomingUser
from clinic.observability import configure_logging
from clinic.services.alerts import AlertService
from clinic.services.availability import AvailabilityService
from clinic.services.booking import BookingService
from clinic.services.clinic_settings import ClinicSettingsService, ClinicSettingsView
from clinic.services.doctors import DoctorService
from clinic.services.faq import FaqService
from clinic.services.handoff import HandoffService
from clinic.services.patients import PatientService, PatientView
from clinic.shared.tenancy import TENANT_1_ID, tenant_scope

from .agent_doubles import NOT_A_KEY, PROMPT, ROUTING, gemini_answering
from .test_agent_parts import VIEW
from .test_observability_tenant import TENANT_A, TENANT_B, context, log_events

ROUTE = ROUTING.route("patient_turn", "default")
SERVED_BY = "gemini-3.6-flash"  # not always the model that was asked for
PROVIDER_TEXT = "quota text that names project 4242"
FALLBACK = (
    f"Sorry, I can't answer right now. Please try again in a moment, or call the clinic on {VIEW.phone}."
)
PER_DAY = "GenerateRequestsPerDayPerProjectPerModel-FreeTier"  # read from a live 429 (QUOTA-01)
PER_MINUTE = "GenerateRequestsPerMinutePerProjectPerModel-FreeTier"


def retry_info(delay: str) -> dict[str, Any]:
    return {"@type": "type.googleapis.com/google.rpc.RetryInfo", "retryDelay": delay}


def quota(quota_id: str) -> dict[str, Any]:
    return {"@type": "type.googleapis.com/google.rpc.QuotaFailure", "violations": [{"quotaId": quota_id}]}


def refusal(status: int, *details: Any) -> httpx.Response:
    error = {"code": status, "message": PROVIDER_TEXT, "status": "X", "details": list(details)}
    return httpx.Response(status, json={"error": error})


def answer() -> httpx.Response:
    content = {"role": "model", "parts": [{"text": "OK"}]}
    body = {"candidates": [{"content": content, "finishReason": "STOP"}], "modelVersion": SERVED_BY}
    return httpx.Response(200, json=body)


HANGS = None


class Provider:
    """Plays the outcomes in order, repeating the last one; counts the requests it got."""

    def __init__(self, *outcomes: httpx.Response | Exception | None) -> None:
        self._outcomes = outcomes
        self.requests = 0
        self.llm = gemini_answering(self._play)

    async def _play(self, request: httpx.Request) -> httpx.Response:
        outcome = self._outcomes[min(self.requests, len(self._outcomes) - 1)]
        self.requests += 1
        if outcome is HANGS:
            await asyncio.sleep(30)
        if isinstance(outcome, Exception):
            raise outcome
        assert outcome is not None
        return httpx.Response(outcome.status_code, content=outcome.content, headers=outcome.headers)

    async def call(self, timeout_seconds: float = 8.0) -> LlmTurn:
        route = replace(ROUTE, timeout_seconds=timeout_seconds)
        return await self.llm.generate(
            route=route,
            system="rules",
            temperature=0.2,
            transcript=[UserText("my private question")],
            tools=[],
        )


# ---- one retry per model call -----------------------------------------------------------------------


@pytest.mark.parametrize(
    "failure",
    [
        pytest.param(refusal(429), id="429-without-details"),
        pytest.param(refusal(429, quota(PER_MINUTE), retry_info("0.6s")), id="429-short-wait"),
        pytest.param(refusal(500), id="500"),
        pytest.param(refusal(503), id="503"),
        pytest.param(refusal(529), id="529"),
        pytest.param(httpx.ConnectError("no route"), id="connect-error"),
        pytest.param(httpx.RemoteProtocolError("closed"), id="closed-connection"),
    ],
)
async def test_a_failure_that_may_pass_is_retried_once(failure: httpx.Response | Exception) -> None:
    provider = Provider(failure, answer())
    assert (await provider.call()).text == "OK"
    assert provider.requests == 2


@pytest.mark.parametrize(
    "outcomes",
    [
        pytest.param((refusal(429), refusal(503), answer()), id="429-then-503"),
        pytest.param((refusal(503), HANGS, answer()), id="503-then-no-answer"),
        pytest.param((HANGS, refusal(503), answer()), id="no-answer-then-503"),
        pytest.param((HANGS, HANGS, answer()), id="no-answer-twice"),
    ],
)
async def test_a_second_failure_ends_the_call_whatever_the_two_failures_were(
    outcomes: tuple[httpx.Response | Exception | None, ...],
) -> None:
    provider = Provider(*outcomes)
    with pytest.raises(LlmUnavailableError):
        await provider.call(timeout_seconds=0.2)
    assert provider.requests == 2


@pytest.mark.parametrize(
    "details",
    [
        pytest.param((quota(PER_DAY), retry_info("51140s")), id="recorded-daily-quota"),
        pytest.param((quota(PER_DAY),), id="daily-quota-without-a-wait"),
        pytest.param((quota(PER_DAY), retry_info("1s")), id="daily-quota-with-a-short-wait"),
        pytest.param((quota(PER_MINUTE), retry_info("34.07s")), id="longer-than-a-patient-waits"),
    ],
)
async def test_a_quota_that_will_not_recover_in_time_is_not_asked_again(details: tuple[Any, ...]) -> None:
    provider = Provider(refusal(429, *details), answer())
    with pytest.raises(LlmUnavailableError):
        await provider.call()
    assert provider.requests == 1


async def test_the_wait_the_provider_asks_for_is_kept() -> None:
    provider = Provider(refusal(429, retry_info("1.1s")), answer())
    started = time.monotonic()
    await provider.call()
    assert time.monotonic() - started >= 1.1


@pytest.mark.parametrize(
    "details", [["text"], [retry_info("soon")], [{"@type": "x", "violations": "no"}], [quota("")]]
)
async def test_unreadable_error_details_are_no_reason_to_fail_differently(details: list[Any]) -> None:
    provider = Provider(refusal(429, *details), answer())
    assert (await provider.call()).text == "OK"


@pytest.mark.parametrize("status", [400, 401, 402, 403, 404])
async def test_a_refused_request_is_not_repeated(status: int) -> None:
    provider = Provider(refusal(status), answer())
    with pytest.raises(LlmUnavailableError):
        await provider.call()
    assert provider.requests == 1


class TokenExchangeFailedError(Exception):
    """Stands for what google-auth raises when the federation token exchange fails (P6-S01-AC5)."""


async def test_a_failed_credential_exchange_is_a_failed_model_call(
    capsys: pytest.CaptureFixture[str],
) -> None:
    configure_logging("DEBUG")
    provider = Provider(TokenExchangeFailedError("subject_token=abc.secret"), answer())
    with pytest.raises(LlmUnavailableError):
        await provider.call()
    assert provider.requests == 1
    output = capsys.readouterr().out
    [line] = log_events(output)
    assert (line["event"], line["reason"], line["error"]) == (
        "llm_unavailable",
        "unexpected",
        "TokenExchangeFailedError",
    )
    assert "secret" not in output


# ---- what the log says -----------------------------------------------------------------------------


async def test_each_call_logs_its_route_outcome_attempts_and_time_and_nothing_else(
    capsys: pytest.CaptureFixture[str],
) -> None:
    configure_logging("DEBUG")
    with tenant_scope(context()):
        await Provider(refusal(503), answer()).call()
        with pytest.raises(LlmUnavailableError):
            await Provider(refusal(429, quota(PER_DAY), retry_info("51140s"))).call()
        with pytest.raises(LlmUnavailableError):
            await Provider(HANGS).call(timeout_seconds=0.05)
    output = capsys.readouterr().out
    lines = log_events(output)
    assert [(e["event"], e.get("reason"), e.get("status"), e.get("attempts")) for e in lines] == [
        ("llm_retry", "server_error", 503, None),
        ("llm_call", None, None, 2),
        ("llm_unavailable", "quota_exhausted", 429, 1),
        ("llm_retry", "timeout", None, None),
        ("llm_unavailable", "timeout", None, 2),
    ]
    for line in lines:
        assert (line["tenant_id"], line["task"], line["model"]) == (
            str(TENANT_A),
            "patient_turn",
            ROUTE.model,
        )
    assert all(isinstance(e["duration_ms"], int) for e in lines if e["event"] != "llm_retry")
    assert lines[1]["served_by"] == SERVED_BY
    for private in (PROVIDER_TEXT, NOT_A_KEY, "private question", "rules"):
        assert private not in output


# ---- the whole turn --------------------------------------------------------------------------------


async def no_audit(entry: AuditEntry) -> None:
    return None


async def run_turn(provider: Provider, *, budget_seconds: float = 25.0) -> str | None:
    loop = AgentLoop(provider.llm, ToolRegistry([]), no_audit, routing=ROUTING, budget_seconds=budget_seconds)
    ctx = ToolContext(patient_id=TENANT_A, request_id="req-1")
    return (await loop.run(ctx, ConversationMemory(), 1, "hello", PROMPT)).stopped


@pytest.mark.parametrize("outcome", [refusal(503), refusal(429, retry_info("1.9s")), HANGS])
async def test_a_turn_ends_at_its_budget_whatever_the_retries_do(
    outcome: httpx.Response | None, capsys: pytest.CaptureFixture[str]
) -> None:
    """The budget is shorter than the wait before the retry, and than the time one call may take."""
    configure_logging("INFO")
    provider = Provider(outcome)
    assert await run_turn(provider, budget_seconds=0.3) == "llm_error"
    assert provider.requests == 1
    events = [e["event"] for e in log_events(capsys.readouterr().out)]
    assert events[-2:] == ["agent_budget_exhausted", "agent_turn"]


async def test_a_failed_turn_is_counted_once_for_its_own_tenant(capsys: pytest.CaptureFixture[str]) -> None:
    configure_logging("INFO")
    with tenant_scope(context(TENANT_A)):
        await run_turn(Provider(refusal(503)))
        await run_turn(Provider(answer()))
    with tenant_scope(context(TENANT_B)):
        await run_turn(Provider(refusal(429, quota(PER_DAY))))
        await run_turn(Provider(HANGS), budget_seconds=0.1)
    turns = [e for e in log_events(capsys.readouterr().out) if e["event"] == "agent_turn"]
    assert [(e["tenant_id"], e["outcome"]) for e in turns] == [
        (str(TENANT_A), "llm_error"),
        (str(TENANT_A), "reply"),
        (str(TENANT_B), "llm_error"),
        (str(TENANT_B), "llm_error"),
    ]


# The two reads a text message makes before the model, without a database; nothing here is under test.
NO_DATABASE: async_sessionmaker[AsyncSession] = async_sessionmaker()


class OnePatient(PatientService):
    async def get_by_telegram(self, telegram_user_id: int) -> PatientView:
        return PatientView(UUID(int=7), "Asha Rao", "+919800000000", telegram_user_id)


class TenantSettings(ClinicSettingsService):
    async def get(self, branch_id: UUID | None = None) -> ClinicSettingsView:
        return VIEW


def conversation(provider: Provider) -> ConversationService:
    settings = TenantSettings(NO_DATABASE)
    services = AgentServices(
        doctors=DoctorService(NO_DATABASE),
        availability=AvailabilityService(NO_DATABASE, settings),
        booking=BookingService(NO_DATABASE, settings),
        alerts=AlertService(NO_DATABASE),
        faq=FaqService(NO_DATABASE),
        handoff=HandoffService(NO_DATABASE),
    )
    return ConversationService(
        patients=OnePatient(NO_DATABASE),
        settings=settings,
        agent=AgentLoop(provider.llm, ToolRegistry([]), no_audit, routing=ROUTING, budget_seconds=25.0),
        memory=ConversationMemory(),
        services=services,
    )


@pytest.mark.parametrize(
    "outcomes",
    [
        pytest.param((refusal(429), refusal(503)), id="429-then-5xx"),
        pytest.param((refusal(429, quota(PER_DAY), retry_info("51140s")),), id="daily-quota"),
        pytest.param((TokenExchangeFailedError("secret"),), id="token-exchange"),
        pytest.param((httpx.Response(200, text="not json"),), id="unreadable-answer"),
    ],
)
async def test_the_patient_gets_the_phone_number_and_the_tenant_gets_one_count(
    outcomes: tuple[httpx.Response | Exception, ...], capsys: pytest.CaptureFixture[str]
) -> None:
    """P6-S01-AC4: 429 then 5xx gives the fallback inside the 25 s budget and one count for the tenant."""
    configure_logging("INFO")
    started = time.monotonic()
    replies = await conversation(Provider(*outcomes)).handle_text(IncomingUser(5), "Can I book for Monday?")
    assert time.monotonic() - started < 25
    assert [reply.text for reply in replies] == ["Hi Asha!", FALLBACK]
    output = capsys.readouterr().out
    failed = [e for e in log_events(output) if e["event"] == "agent_turn" and e["outcome"] == "llm_error"]
    assert [e["tenant_id"] for e in failed] == [str(TENANT_1_ID)]
    for private in ("book for Monday", VIEW.phone, "Asha", PROVIDER_TEXT, "secret"):
        assert private not in output
