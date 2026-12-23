"""POST /v1/payments/razorpay/{gateway_account_id} on the hooks host (E19-S03-T01; backend LLD 7.6, 10.9;
security review of 23 Dec 2026).

Nothing before the signature check writes anything or touches what the channel webhooks share:

1. At most MAX_PER_SOURCE_PER_MINUTE deliveries a minute from one source (an IPv6 /64 counts as one): 429.
2. The signature header's shape (401), the body's size (413), the path's id (404), the event-id header (400).
3. `X-Razorpay-Signature` over the raw body with RAZORPAY_WEBHOOK_SECRETS, the partner app's secrets, before
   any lookup. A delivery that verifies finds the route of the path's gateway account (approved by two
   operators, CTL-30) in a cache that only verified deliveries use, so no unsigned flood can use up its
   budget for unknown identities.
4. A delivery that does not verify may still be signed with the account's own secret, which verifies once the
   account's webhook is registered with it (`PaymentGateway.register_webhook`) and is kept after a
   disconnect until its links and refunds are done (`gateway_accounts.retire_webhook_secrets`). Its route
   comes from a second cache, and each source may miss there at most MAX_MISSES_PER_SOURCE_PER_MINUTE times
   a minute, well below that cache's budget; past that it is refused without a lookup.
5. An account without a route answers the same 401 as a bad signature. Only a delivery whose signature
   verified is recorded as unrouted, and Razorpay keeps retrying it until operators approve the route.
6. The signed body must name the routed account's merchant id: that binds the event to the tenant
   (E19-S03-AC2). Any failure is 401 and stores nothing. Neither cache records a miss anywhere, and neither
   is the channels' cache.

A revocation older than the account's latest connection is acknowledged and dropped. The event is stored once
by `x-razorpay-event-id`; the processor also refuses a body it already has under another id, since the header
is not signed. Processing happens on the inbox-payments queue.
"""

import uuid
from dataclasses import dataclass, field
from typing import Final

import structlog
from fastapi import APIRouter, Request, Response
from pydantic import SecretStr
from sqlalchemy import func, select

from clinic.channels.api.hooks import GatewayHooks
from clinic.channels.app.routing import ChannelRoutes, UnroutedWebhooks, routed_context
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
from clinic.shared.webhooks.limits import SourceLimiter
from clinic.shared.webhooks.verify import PROVIDERS, WebhookRejectedError

log = structlog.get_logger(__name__)
PROVIDER: Final = "razorpay"
# Razorpay sends every hospital's events from a few addresses, so the limit is per source, and generous.
MAX_PER_SOURCE_PER_MINUTE: Final = 600
# Route misses of deliveries not signed by the partner app: far below routing.MAX_UNKNOWN_IDENTITIES.
MAX_MISSES_PER_SOURCE_PER_MINUTE: Final = 20


@dataclass(frozen=True, slots=True)
class PaymentHooks:
    """The channels' verifier, keys and units of work, with this route's own two route caches (`signed` for
    deliveries the partner app's secret verified, `routes` for the rest) and its limits. The unrouted recorder
    is the process's one (`UnroutedWebhooks`), used only after a verified signature."""

    hooks: GatewayHooks
    routes: ChannelRoutes
    signed: ChannelRoutes
    unrouted: UnroutedWebhooks
    limiter: SourceLimiter = field(default_factory=lambda: SourceLimiter(MAX_PER_SOURCE_PER_MINUTE))
    misses: SourceLimiter = field(
        default_factory=lambda: SourceLimiter(MAX_MISSES_PER_SOURCE_PER_MINUTE, name="unsigned_route_misses")
    )


def payment_hooks_router(payments: PaymentHooks) -> APIRouter:
    router = APIRouter(prefix="/v1")
    hooks = payments.hooks

    @router.post("/payments/razorpay/{gateway_account_id}", include_in_schema=False)
    async def razorpay(gateway_account_id: str, request: Request) -> Response:
        if not payments.limiter.admit(request, PROVIDER):
            raise WebhookRejectedError(PROVIDER, 429)
        body = await hooks.verifier.body_to_verify(request, PROVIDER)
        try:
            account_id = uuid.UUID(gateway_account_id)
        except ValueError:
            return Response(status_code=404)
        event_id = request.headers.get(EVENT_ID_HEADER, "")
        if not 0 < len(event_id) <= MAX_EVENT_ID_CHARS:
            return Response(status_code=400)
        event_type = event_type_of(body)
        platform = tuple(hooks.verifier.secrets.get(PROVIDER, ()))
        scheme = PROVIDERS[PROVIDER]
        if scheme.check(body, request.headers.getlist(scheme.header), platform) is None:
            route = await payments.signed.resolve_channel(PROVIDER, str(account_id))
            if route is None:
                await payments.unrouted.record(PROVIDER, str(account_id), event_type)
                log.warning("payment_webhook_unrouted", gateway_account_id=str(account_id))
                raise WebhookRejectedError(PROVIDER, 401)
        else:
            if payments.misses.spent(request):
                hooks.verifier.require_signature(request, PROVIDER, body, platform)  # 401, logged
            route = await payments.routes.resolve_channel(PROVIDER, str(account_id))
            if route is None:
                payments.misses.admit(request, PROVIDER)
                hooks.verifier.require_signature(request, PROVIDER, body, platform)  # 401, logged
                raise WebhookRejectedError(PROVIDER, 401)  # not reached: it did not verify
        ctx = routed_context(route)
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
            own = (
                (SecretStr(keys.open_text(WEBHOOK_SECRET, account_id, account[1])),)
                if account is not None and account[1] is not None
                else ()
            )
            hooks.verifier.require_signature(request, PROVIDER, body, (*platform, *own))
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
