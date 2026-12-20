"""WhatsApp message templates at Meta: submission and status changes (E03-S04-T02, AC1 and AC3; backend LLD
10.2).

Submission: `POST /{version}/{business_account_id}/message_templates` with the business token, one call per
language: name, language, category in capitals and one BODY component whose `{{n}}` blanks carry example
values (`example.body_text`, one list of strings). The answer's `id` is the template id that status changes
name, and its `status` is PENDING, APPROVED or REJECTED.

Status changes arrive on the business account's webhook as the field `message_template_status_update`, whose
value holds `event`, `message_template_id`, `message_template_name`, `message_template_language` and `reason`.
APPROVED, REJECTED, PAUSED and DISABLED (and REINSTATED, which is approved again) move `approval_status`;
other events (PENDING, FLAGGED, IN_APPEAL, ...) change nothing here. Send errors 132015 and 132016 mark a
template at once (`cloud.py`, `delivery.py`).

Field names as read on 21 Dec 2026 from the whatsapp-cloud-api-types and @solvejet/whatsapp-cloud-api
references of Graph API v26.0. Not verified in this session against a live business account (no Meta account
is connected); the contract tests use payloads in that documented shape.
"""

import json
import re
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from typing import Any, Final, Literal

import httpx

from clinic.shared.http import CallPolicy, ProviderCallError, ProviderHttp

SUBMIT_POLICY: Final = CallPolicy(read_s=10.0, attempt_s=10.0, retries=1)
_GRAPH_ID: Final = re.compile(r"[0-9]{1,30}")
_REASON: Final = re.compile(r"[A-Z_]{1,60}")

type ApprovalStatus = Literal["submitted", "approved", "rejected", "paused", "disabled"]

# Meta's template states -> message_templates.approval_status.
_STATES: Final[Mapping[str, ApprovalStatus]] = {
    "PENDING": "submitted",
    "APPROVED": "approved",
    "REINSTATED": "approved",
    "REJECTED": "rejected",
    "PAUSED": "paused",
    "DISABLED": "disabled",
}


@dataclass(frozen=True, slots=True)
class TemplateDraft:
    name: str
    locale: str  # BCP 47 as stored (`en`, `hi`); Meta's codes use an underscore
    category: str
    body_text: str
    examples: tuple[str, ...]  # one per blank, in order


@dataclass(frozen=True, slots=True)
class Submitted:
    provider_template_id: str
    approval_status: ApprovalStatus


@dataclass(frozen=True, slots=True)
class TemplateStatusChange:
    provider_template_id: str
    approval_status: ApprovalStatus
    reason: str | None  # Meta's reason code, such as INCORRECT_CATEGORY; None for NONE


class TemplateSubmitFailed(Exception):  # noqa: N818  # a provider answer, not a bug
    def __init__(self, provider_code: str | None) -> None:
        super().__init__("template submission failed")
        self.provider_code = provider_code


def meta_language(locale: str) -> str:
    return locale.replace("-", "_")


def submit_payload(draft: TemplateDraft) -> dict[str, Any]:
    body: dict[str, Any] = {"type": "BODY", "text": draft.body_text}
    if draft.examples:
        body["example"] = {"body_text": [list(draft.examples)]}
    return {
        "name": draft.name,
        "language": meta_language(draft.locale),
        "category": draft.category.upper(),
        "components": [body],
    }


def _error_code(response: httpx.Response) -> str | None:
    try:
        error = response.json().get("error")
    except ValueError, AttributeError:
        return None
    code = error.get("code") if isinstance(error, Mapping) else None
    return str(code) if isinstance(code, int) else None


class WhatsAppTemplateApi:
    def __init__(
        self, base_url: str, api_version: str | None, *, transport: httpx.AsyncBaseTransport | None = None
    ) -> None:
        self._version = api_version
        self._http = ProviderHttp("meta", base_url=base_url, error_code=_error_code, transport=transport)

    @property
    def configured(self) -> bool:
        return self._version is not None

    async def aclose(self) -> None:
        await self._http.aclose()

    async def submit(self, business_account_id: str, token: str, draft: TemplateDraft) -> Submitted:
        if self._version is None or not _GRAPH_ID.fullmatch(business_account_id):
            raise TemplateSubmitFailed(None)
        try:
            response = await self._http.request(
                "POST",
                f"/{self._version}/{business_account_id}/message_templates",
                operation="whatsapp.template_submit",
                policy=SUBMIT_POLICY,
                headers={"Authorization": f"Bearer {token}"},
                json=submit_payload(draft),
            )
        except ProviderCallError as exc:
            raise TemplateSubmitFailed(exc.provider_code) from None
        body = response.json()
        template_id = body.get("id") if isinstance(body, Mapping) else None
        status = (
            _STATES.get(str(body.get("status", "PENDING")).upper()) if isinstance(body, Mapping) else None
        )
        if not isinstance(template_id, str) or not _GRAPH_ID.fullmatch(template_id) or status is None:
            raise TemplateSubmitFailed(None)
        return Submitted(template_id, status)


def template_status_change(value: Mapping[str, Any]) -> TemplateStatusChange | None:
    """The value of one `message_template_status_update` change; None for an event that moves no state or a
    value that cannot be read."""
    event = value.get("event")
    template_id = value.get("message_template_id")
    state = _STATES.get(event) if isinstance(event, str) else None
    if isinstance(template_id, int) and not isinstance(template_id, bool):
        template_id = str(template_id)
    if state is None or state == "submitted" or not isinstance(template_id, str):
        return None
    if not _GRAPH_ID.fullmatch(template_id):
        return None
    reason = value.get("reason")
    readable = isinstance(reason, str) and _REASON.fullmatch(reason) and reason != "NONE"
    return TemplateStatusChange(template_id, state, reason if readable else None)


def template_status_body(body: bytes) -> TemplateStatusChange | None:
    """The stored inbox row of a template change (`clinic.channels.infra.webhooks`)."""
    try:
        stored = json.loads(body)
    except ValueError:
        return None
    value = stored.get("template_status") if isinstance(stored, dict) else None
    return template_status_change(value) if isinstance(value, dict) else None


def examples_for(variables: Sequence[str]) -> tuple[str, ...]:
    """Example values Meta asks for, made from the blanks' names, never from a patient's data."""
    return tuple(name.replace("_", " ").strip().title() or "Example" for name in variables)
