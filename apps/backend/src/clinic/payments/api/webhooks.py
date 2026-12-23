"""POST /v1/payments/razorpay/{gateway_account_id} on the hooks host (E19-S03-T01; backend LLD 7.6, 10.9).

The tenant comes from the route of the path's gateway account, approved by two operators (CTL-30), never from
the payload. `X-Razorpay-Signature` is then checked over the raw body with that account's own webhook secret
(sealed with the tenant's key), and the signed body must name that account's merchant id; any failure is a
401 and stores nothing (E19-S03-AC2). A revocation older than the account's latest connection is acknowledged
and dropped. The event is stored once by `x-razorpay-event-id`; the processor also refuses a body it already
has under another id, since the header is not signed. Processing happens on the inbox-payments queue.
"""

import uuid
from typing import Final

import structlog
from fastapi import APIRouter, Request, Response
from pydantic import SecretStr
from sqlalchemy import func, select

from clinic.channels.api.hooks import GatewayHooks
from clinic.payments.app.common import WEBHOOK_SECRET
from clinic.payments.infra.models import PaymentGatewayAccount
from clinic.payments.infra.razorpay_events import (
    EVENT_ID_HEADER,
    MalformedEventError,
    account_of,
    event_type_of,
    parse_event,
)
from clinic.shared.webhooks.inbox import MAX_EVENT_ID_CHARS, InboundEvent, store_once
from clinic.shared.webhooks.verify import WebhookRejectedError

log = structlog.get_logger(__name__)
PROVIDER: Final = "razorpay"


def payment_hooks_router(hooks: GatewayHooks) -> APIRouter:
    router = APIRouter(prefix="/v1")

    @router.post("/payments/razorpay/{gateway_account_id}", include_in_schema=False)
    async def razorpay(gateway_account_id: str, request: Request) -> Response:
        body = await hooks.verifier.body_to_verify(request, PROVIDER)
        try:
            account_id = uuid.UUID(gateway_account_id)
        except ValueError:
            return Response(status_code=404)
        event_id = request.headers.get(EVENT_ID_HEADER, "")
        if not 0 < len(event_id) <= MAX_EVENT_ID_CHARS:
            return Response(status_code=400)
        event_type = event_type_of(body)
        ctx = await hooks.channels.context(PROVIDER, str(account_id), event_type=event_type)
        if ctx is None:
            return Response(status_code=200)  # unrouted: recorded for operators, never stored
        keys = await hooks.crypto.keys(ctx)
        async with hooks.channels.open(ctx) as uow:
            account = (
                await uow.session.execute(
                    select(
                        PaymentGatewayAccount.merchant_account_id,
                        PaymentGatewayAccount.webhook_secret_ct,
                        func.coalesce(PaymentGatewayAccount.connected_at, PaymentGatewayAccount.created_at),
                    ).where(
                        PaymentGatewayAccount.id == account_id, PaymentGatewayAccount.provider == PROVIDER
                    )
                )
            ).first()
            secrets = (
                (SecretStr(keys.open_text(WEBHOOK_SECRET, account_id, account[1])),)
                if account is not None and account[1] is not None
                else ()
            )
            hooks.verifier.require_signature(request, PROVIDER, body, secrets)
            if account is None or account_of(body) != account[0]:
                log.warning("payment_webhook_account_mismatch", gateway_account_id=str(account_id))
                raise WebhookRejectedError(PROVIDER, 401)
            try:
                event = parse_event(body, {EVENT_ID_HEADER: event_id})
            except MalformedEventError:
                event = None  # stored as it came; the processor fails it, for operators to see
            if event is not None and event.kind == "authorization_revoked" and event.occurred_at < account[2]:
                log.warning("payment_webhook_stale_revocation", gateway_account_id=str(account_id))
                return Response(status_code=200)
            row_id = await store_once(uow, keys, InboundEvent(PROVIDER, event_id, event_type, body))
        if row_id is None:
            hooks.duplicates.add(1, {"provider": PROVIDER})
        log.info(
            "webhook_stored" if row_id else "webhook_duplicate",
            provider=PROVIDER,
            event_type=event_type,
            inbox_id=str(row_id) if row_id else None,
        )
        return Response(status_code=200)

    return router
