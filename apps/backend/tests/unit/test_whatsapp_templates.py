"""E03-S04-T02 contract tests: template submission to Meta and template status webhooks, with payloads in the
shape of Meta's Graph API v26.0 references (channels/infra/whatsapp/templates.py names the sources)."""

import json

import httpx
import pytest

from clinic.channels.infra.webhooks import split_whatsapp
from clinic.channels.infra.whatsapp.templates import (
    TemplateDraft,
    TemplateSubmitFailed,
    WhatsAppTemplateApi,
    examples_for,
    template_status_body,
    template_status_change,
)

DRAFT = TemplateDraft(
    "reminder", "hi", "utility", "{{1}} जी, कल {{2}} बजे आपका अपॉइंटमेंट है।", ("Patient Name", "Time")
)


def api(handler: httpx.MockTransport) -> WhatsAppTemplateApi:
    return WhatsAppTemplateApi("https://graph.example.test", "v26.0", transport=handler)


async def test_a_language_version_is_submitted_to_the_business_account_with_examples() -> None:
    seen: list[httpx.Request] = []

    def answer(request: httpx.Request) -> httpx.Response:
        seen.append(request)
        return httpx.Response(200, json={"id": "1234567890", "status": "PENDING", "category": "UTILITY"})

    submitted = await api(httpx.MockTransport(answer)).submit("102290129340398", "business-token", DRAFT)
    assert (submitted.provider_template_id, submitted.approval_status) == ("1234567890", "submitted")
    [request] = seen
    assert request.url.path == "/v26.0/102290129340398/message_templates"
    assert request.headers["Authorization"] == "Bearer business-token"
    assert json.loads(request.content) == {
        "name": "reminder",
        "language": "hi",
        "category": "UTILITY",
        "components": [
            {"type": "BODY", "text": DRAFT.body_text, "example": {"body_text": [["Patient Name", "Time"]]}}
        ],
    }


async def test_a_refused_submission_carries_meta_s_code_and_no_body_text() -> None:
    def refuse(_: httpx.Request) -> httpx.Response:
        return httpx.Response(400, json={"error": {"code": 100, "message": "Invalid parameter"}})

    with pytest.raises(TemplateSubmitFailed) as refused:
        await api(httpx.MockTransport(refuse)).submit("102290129340398", "business-token", DRAFT)
    assert refused.value.provider_code == "100"
    assert DRAFT.body_text not in str(refused.value)


async def test_an_unknown_business_account_id_is_never_sent() -> None:
    def fail(_: httpx.Request) -> httpx.Response:
        raise AssertionError("no call expected")

    with pytest.raises(TemplateSubmitFailed):
        await api(httpx.MockTransport(fail)).submit("../me", "business-token", DRAFT)


def delivery(value: dict[str, object], account: str = "102290129340398") -> bytes:
    change = {"value": value, "field": "message_template_status_update"}
    return json.dumps(
        {
            "object": "whatsapp_business_account",
            "entry": [{"id": account, "time": 1766300000, "changes": [change]}],
        }
    ).encode()


REJECTED = {
    "event": "REJECTED",
    "message_template_id": 1234567890,
    "message_template_name": "reminder",
    "message_template_language": "hi",
    "reason": "INCORRECT_CATEGORY",
}


def test_a_status_change_is_routed_by_the_business_account_and_read_back() -> None:
    [routed] = split_whatsapp(delivery(REJECTED)).events
    assert routed.external_key == "102290129340398"
    assert routed.event.event_type == "template_status"
    assert routed.event.provider_event_id == "1234567890:REJECTED:1766300000"
    change = template_status_body(routed.event.body)
    assert change is not None
    assert (change.provider_template_id, change.approval_status, change.reason) == (
        "1234567890",
        "rejected",
        "INCORRECT_CATEGORY",
    )


@pytest.mark.parametrize(
    ("event", "state"),
    [("APPROVED", "approved"), ("REINSTATED", "approved"), ("PAUSED", "paused"), ("DISABLED", "disabled")],
)
def test_meta_s_states_map_to_the_template_s(event: str, state: str) -> None:
    change = template_status_change({**REJECTED, "event": event, "reason": "NONE"})
    assert change is not None
    assert (change.approval_status, change.reason) == (state, None)


@pytest.mark.parametrize("event", ["PENDING", "FLAGGED", "IN_APPEAL", "made_up"])
def test_events_that_move_no_state_change_nothing(event: str) -> None:
    assert template_status_change({**REJECTED, "event": event}) is None


def test_an_unreadable_template_change_is_skipped_not_stored() -> None:
    split = split_whatsapp(delivery({**REJECTED, "message_template_id": "12; DROP"}))
    assert (split.events, split.skipped_changes) == ((), 1)


def test_examples_come_from_the_blank_names_only() -> None:
    assert examples_for(["patient_name", "time"]) == ("Patient Name", "Time")
