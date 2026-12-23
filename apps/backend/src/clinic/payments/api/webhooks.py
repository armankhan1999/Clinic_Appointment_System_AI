"""POST /v1/payments/razorpay/{gateway_account_id} on the hooks host (E19-S03-T01; backend LLD 7.6, 10.9).

`X-Razorpay-Signature` is checked over the raw body before anything is read (E19-S03-AC2: 401 and
`security.webhook_signature_invalid`). The tenant comes from the route of the endpoint's gateway account,
approved by two operators (CTL-30), never from the payload. The event is stored once by
`x-razorpay-event-id` and acknowledged; processing happens on the inbox-payments queue.
"""

import uuid

from fastapi import APIRouter, Request, Response

from clinic.channels.api.hooks import GatewayHooks
from clinic.payments.infra.razorpay_events import EVENT_ID_HEADER, event_type_of
from clinic.shared.webhooks.inbox import MAX_EVENT_ID_CHARS, InboundEvent


def payment_hooks_router(hooks: GatewayHooks) -> APIRouter:
    router = APIRouter(prefix="/v1")

    @router.post("/payments/razorpay/{gateway_account_id}", include_in_schema=False)
    async def razorpay(gateway_account_id: str, request: Request) -> Response:
        body = await hooks.verifier.verified_body(request, "razorpay")
        try:
            account = uuid.UUID(gateway_account_id)
        except ValueError:
            return Response(status_code=404)
        event_id = request.headers.get(EVENT_ID_HEADER, "")
        if not 0 < len(event_id) <= MAX_EVENT_ID_CHARS:
            return Response(status_code=400)
        await hooks.store(
            "razorpay", str(account), InboundEvent("razorpay", event_id, event_type_of(body), body)
        )
        return Response(status_code=200)

    return router
