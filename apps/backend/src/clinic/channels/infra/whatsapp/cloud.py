"""Sending through the WhatsApp Cloud API (backend LLD 10.2; E03-S04, E03-S11).

`POST /{version}/{phone_number_id}/messages` with the number's business token: free text inside the 24-hour
customer service window, an approved template (name, language, body parameters) outside it. The answer's
`messages[0].id` (the wamid) is the provider message id that statuses refer to.

Error classes follow LLD 10.2's table of Cloud API codes: permanent codes go to the next channel at once;
throughput and unknown errors are retried by shared.http and then by the queue. Template codes 132015 and
132016 come back as `template_paused` and `template_disabled` so the caller can mark the template.

The breaker is per number (E03-S11-AC3): half of at least 10 calls in 60 s failing with 5xx opens it for 60 s,
then one probe. It lives in this process until Valkey is set up (decision D-69).

Not verified in this session (no Meta account is connected): the payloads against a live number; the
request shape follows Meta's Cloud API message reference as read for LLD 10.2.
"""

from collections.abc import Mapping
from typing import Any, Final

import httpx

from clinic.channels.app.ports import Delivery, DeliveryFailed, SendingAccount
from clinic.shared.http import BreakerPolicy, CallPolicy, CircuitOpenError, ProviderCallError, ProviderHttp

# Two attempts at most: the send runs inside the handler's transaction (delivery.py).
SEND_POLICY: Final = CallPolicy(read_s=8.0, attempt_s=8.0, retries=1)
BREAKER: Final = BreakerPolicy(window_s=60.0, failure_ratio=0.5, min_calls=10, probe_s=60.0)
MAX_BUTTONS: Final = 3

# LLD 10.2 "Cloud API errors": code -> (error class, opted out of WhatsApp).
PERMANENT: Final[Mapping[str, str]] = {
    "131047": "outside_service_window",
    "131026": "not_on_whatsapp",
    "132000": "template_params",
    "132001": "template_missing",
    "132005": "template_params",
    "132007": "template_policy",
    "132012": "template_params",
    "132015": "template_paused",
    "132016": "template_disabled",
    "0": "credentials_rejected",
    "190": "credentials_rejected",
    "3": "permission_missing",
    "10": "permission_missing",
    "131005": "permission_missing",
    "131042": "payment_problem",
    "368": "account_restricted",
    "131031": "account_restricted",
    "131048": "account_restricted",
    "133010": "number_not_registered",
    "131051": "unsupported_message",
    "131052": "media_failed",
    "131053": "media_failed",
}


def _error_code(response: httpx.Response) -> str | None:
    body = response.json()
    error = body.get("error") if isinstance(body, Mapping) else None
    code = error.get("code") if isinstance(error, Mapping) else None
    return str(code) if isinstance(code, int) else None


def payload(delivery: Delivery) -> dict[str, Any]:
    base: dict[str, Any] = {
        "messaging_product": "whatsapp",
        "recipient_type": "individual",
        "to": delivery.to,
    }
    if delivery.template is not None:
        template: dict[str, Any] = {
            "name": delivery.template.name,
            "language": {"code": delivery.template.locale},
        }
        if delivery.template.params:
            parameters = [{"type": "text", "text": param} for param in delivery.template.params]
            template["components"] = [{"type": "body", "parameters": parameters}]
        return {**base, "type": "template", "template": template}
    buttons = [action for row in delivery.actions for action in row][:MAX_BUTTONS]
    if buttons:
        return {
            **base,
            "type": "interactive",
            "interactive": {
                "type": "button",
                "body": {"text": delivery.text},
                "action": {
                    "buttons": [
                        {"type": "reply", "reply": {"id": a.payload, "title": a.label[:20]}} for a in buttons
                    ]
                },
            },
        }
    return {**base, "type": "text", "text": {"body": delivery.text}}


class WhatsAppCloudSender:
    def __init__(
        self, base_url: str, api_version: str | None, *, transport: httpx.AsyncBaseTransport | None = None
    ) -> None:
        self._version = api_version
        self._http = ProviderHttp(
            "meta", base_url=base_url, error_code=_error_code, breaker=BREAKER, transport=transport
        )

    async def aclose(self) -> None:
        await self._http.aclose()

    async def send(self, account: SendingAccount, delivery: Delivery) -> str:
        if self._version is None:
            raise DeliveryFailed("provider_not_connected", permanent=True)
        try:
            response = await self._http.request(
                "POST",
                f"/{self._version}/{account.external_account_id}/messages",
                operation="whatsapp.send",
                policy=SEND_POLICY,
                headers={"Authorization": f"Bearer {account.credentials}"},
                json=payload(delivery),
                account=str(account.id) if account.id else None,
            )
        except CircuitOpenError:
            raise DeliveryFailed("circuit_open", permanent=False) from None
        except ProviderCallError as exc:
            code = exc.provider_code
            if code is not None and code in PERMANENT:
                raise DeliveryFailed(PERMANENT[code], permanent=True, provider_code=code) from None
            if exc.status is not None and 400 <= exc.status < 500 and exc.status not in (408, 429):
                raise DeliveryFailed("bad_request", permanent=True, provider_code=code) from None
            raise DeliveryFailed("provider_error", permanent=False, provider_code=code) from exc
        body = response.json()
        messages = body.get("messages") if isinstance(body, Mapping) else None
        first = messages[0] if isinstance(messages, list) and messages else None
        wamid = first.get("id") if isinstance(first, Mapping) else None
        if not isinstance(wamid, str) or not 0 < len(wamid) <= 255:
            raise DeliveryFailed("unreadable_answer", permanent=False)
        return wamid
