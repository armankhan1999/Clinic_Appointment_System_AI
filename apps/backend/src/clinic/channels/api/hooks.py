"""The gateway's channel webhooks (P4-S04-T02, E03-S08; backend LLD 7.6, 10.2, 10.3): verify, route, store
once, answer.

- GET /v1/whatsapp: Meta's one-off check of the address. `hub.mode` must be `subscribe` and
  `hub.verify_token` one of META_WEBHOOK_VERIFY_TOKEN's values; the answer is `hub.challenge`, which Meta
  sends as an integer and is echoed only as one (developers.facebook.com/docs/graph-api/webhooks/
  getting-started, fetched 20 Dec 2026).
- POST /v1/whatsapp: X-Hub-Signature-256 over the raw body, then one inbox row per message and status.
- POST /v1/telegram/{bot_id}: the bot's derived secret in X-Telegram-Bot-Api-Secret-Token, then the update.

Each event is stored in its own tenant's transaction, with that tenant's key. A failure answers 5xx, so the
provider sends the whole delivery again; the rows already stored are then skipped as duplicates.
"""

import re
from collections.abc import Sequence
from dataclasses import dataclass, field
from typing import Final

import structlog
from fastapi import APIRouter, Request, Response
from opentelemetry import metrics
from pydantic import SecretStr

from clinic.channels.app.routing import ChannelKind, InboundChannels
from clinic.channels.infra.webhooks import is_bot_id, split_whatsapp, telegram_event
from clinic.shared.crypto import Crypto
from clinic.shared.observability import Counter
from clinic.shared.webhooks.inbox import InboundEvent, store_once
from clinic.shared.webhooks.verify import WebhookVerifier, derived_secret, secret_matches

log = structlog.get_logger(__name__)

TELEGRAM_HEADER: Final = "X-Telegram-Bot-Api-Secret-Token"
_CHALLENGE: Final = re.compile(r"[0-9]{1,20}")


def telegram_secrets(keys: Sequence[SecretStr], bot_id: str) -> list[str]:
    """The secrets a bot's updates may carry: one per configured key, current first."""
    return [derived_secret(key, f"telegram|{bot_id}") for key in keys if key.get_secret_value()]


@dataclass(frozen=True, slots=True)
class GatewayHooks:
    verifier: WebhookVerifier
    channels: InboundChannels
    crypto: Crypto
    meta_verify_tokens: Sequence[SecretStr]
    telegram_keys: Sequence[SecretStr]
    # Exported as webhook_duplicates_total (E03-S02-AC2): the provider's re-deliveries, which store nothing.
    duplicates: Counter = field(
        default_factory=lambda: metrics.get_meter(__name__).create_counter(
            "webhook_duplicates", description="Webhook events already in the inbox, by provider"
        )
    )

    async def store(self, kind: ChannelKind, external_key: str, event: InboundEvent) -> None:
        ctx = await self.channels.context(kind, external_key, event_type=event.event_type)
        if ctx is None:
            return
        keys = await self.crypto.keys(ctx)
        async with self.channels.open(ctx) as uow:
            row_id = await store_once(uow, keys, event)
        if row_id is None:
            self.duplicates.add(1, {"provider": event.provider})
        log.info(
            "webhook_stored" if row_id else "webhook_duplicate",
            provider=event.provider,
            event_type=event.event_type,
            inbox_id=str(row_id) if row_id else None,
        )


def hooks_router(hooks: GatewayHooks) -> APIRouter:
    router = APIRouter(prefix="/v1")

    @router.get("/whatsapp", include_in_schema=False)
    async def whatsapp_check(request: Request) -> Response:
        query = request.query_params
        token = query.get("hub.verify_token") or ""
        challenge = query.get("hub.challenge") or ""
        expected = [each.get_secret_value() for each in hooks.meta_verify_tokens]
        if not any(expected):
            raise hooks.verifier.refuse_secret(request, "meta", "provider_not_configured")
        if query.get("hub.mode") != "subscribe" or not _CHALLENGE.fullmatch(challenge):
            raise hooks.verifier.refuse_secret(request, "meta", "malformed_check")
        if not secret_matches(token, expected):
            raise hooks.verifier.refuse_secret(request, "meta", "secret_mismatch")
        return Response(content=challenge, media_type="text/plain")

    @router.post("/whatsapp", include_in_schema=False)
    async def whatsapp(request: Request) -> Response:
        body = await hooks.verifier.verified_body(request, "meta")
        for routed in split_whatsapp(body).events:
            await hooks.store("whatsapp", routed.external_key, routed.event)
        return Response(status_code=200)

    @router.post("/telegram/{bot_id}", include_in_schema=False)
    async def telegram(bot_id: str, request: Request) -> Response:
        if not is_bot_id(bot_id):
            raise hooks.verifier.refuse_secret(request, "telegram", "unknown_bot")
        expected = telegram_secrets(hooks.telegram_keys, bot_id)
        body = await hooks.verifier.body_with_secret(request, "telegram", TELEGRAM_HEADER, expected)
        event = telegram_event(bot_id, body)
        if event is not None:
            await hooks.store("telegram", bot_id, event)
        return Response(status_code=200)

    return router
