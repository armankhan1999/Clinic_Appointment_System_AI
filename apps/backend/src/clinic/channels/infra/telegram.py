"""Telegram Bot API adapter: a tenant's bot in webhook mode (E03-S08-T01, T03; backend LLD 10.3).

- `getMe` learns the bot id, the routing key; `setWebhook` registers the gateway address with the bot's
  derived secret, `allowed_updates` message and callback_query and `max_connections` 40; `deleteWebhook`
  stops updates when a hospital disables the bot.
- Sending keeps Phase 1's rendering (bot/telegram_send.py): the 4,096-character split on line breaks and
  inline buttons whose callback data keeps the v1:<kind>:<value> grammar within 64 bytes.
- Errors (10.3): 400 is permanent; 403 means the person blocked the bot, permanent and an opt-out; 401 and
  404 mean the token no longer works; 429 and 5xx are retried by shared.http, then left to the queue.

Every call goes through shared.http (P4-S05): its logs and errors carry no URL, and the token travels only in
the path Telegram requires (`/bot<token>/<method>`).
"""

import re
from collections.abc import Mapping
from typing import Any, Final

import httpx

from clinic.channels.app.ports import Delivery, DeliveryFailed, SendingAccount
from clinic.shared.http import CallPolicy, ProviderCallError, ProviderHttp

ALLOWED_UPDATES: Final = ("message", "callback_query")
MAX_CONNECTIONS: Final = 40
MAX_MESSAGE_CHARS: Final = 4096
MAX_CALLBACK_BYTES: Final = 64
TOKEN: Final = re.compile(r"[0-9]{5,20}:[A-Za-z0-9_-]{30,64}")
# One send is on a patient's path; setup calls are made while an admin waits (10 s budget, E03-S01-AC4).
SEND_POLICY: Final = CallPolicy(read_s=8.0, attempt_s=8.0, retries=1)
SETUP_POLICY: Final = CallPolicy(read_s=5.0, attempt_s=5.0, retries=2)


class TelegramTokenRejected(Exception):  # noqa: N818  # a refusal, not a failure of ours
    """Telegram does not accept the token (401 or 404)."""


def bot_id_of(token: str) -> str:
    """The number before the colon: public, and the bot's routing key."""
    return token.partition(":")[0]


def _error_code(response: httpx.Response) -> str | None:
    body = response.json()
    code = body.get("error_code") if isinstance(body, Mapping) else None
    return str(code) if isinstance(code, int) else None


def split_message(text: str, limit: int = MAX_MESSAGE_CHARS) -> list[str]:
    """Split on line breaks where possible, hard-splitting any single line longer than the limit."""
    parts: list[str] = []
    current = ""
    for line in text.split("\n"):
        while len(line) > limit:
            if current:
                parts.append(current)
                current = ""
            parts.append(line[:limit])
            line = line[limit:]
        candidate = f"{current}\n{line}" if current else line
        if len(candidate) > limit:
            parts.append(current)
            current = line
        else:
            current = candidate
    parts.append(current)
    return [part for part in parts if part]


def inline_keyboard(delivery: Delivery) -> dict[str, Any] | None:
    rows = [
        [
            {"text": action.label, "callback_data": action.payload}
            for action in row
            if len(action.payload.encode()) <= MAX_CALLBACK_BYTES
        ]
        for row in delivery.actions
    ]
    rows = [row for row in rows if row]
    return {"inline_keyboard": rows} if rows else None


class TelegramBotApi:
    def __init__(self, base_url: str, *, transport: httpx.AsyncBaseTransport | None = None) -> None:
        self._http = ProviderHttp("telegram", base_url=base_url, error_code=_error_code, transport=transport)

    async def aclose(self) -> None:
        await self._http.aclose()

    async def _call(
        self, token: str, method: str, payload: Mapping[str, Any], *, policy: CallPolicy, account: str
    ) -> Any:
        if not TOKEN.fullmatch(token):
            raise TelegramTokenRejected()
        try:
            response = await self._http.request(
                "POST",
                f"/bot{token}/{method}",
                operation=f"telegram.{method.lower()}",
                policy=policy,
                json=dict(payload),
                account=account,
            )
        except ProviderCallError as exc:
            if exc.status in (401, 404):
                raise TelegramTokenRejected() from None
            raise
        body = response.json()
        if not isinstance(body, Mapping) or body.get("ok") is not True:
            raise ProviderCallError("telegram", method.lower(), "not_ok", temporary=False)
        return body.get("result")

    async def get_me(self, token: str) -> str:
        """The bot id Telegram reports for the token, checked against the token's own prefix."""
        result = await self._call(token, "getMe", {}, policy=SETUP_POLICY, account=bot_id_of(token))
        bot_id = str(result.get("id")) if isinstance(result, Mapping) else ""
        if bot_id != bot_id_of(token):
            raise TelegramTokenRejected()
        return bot_id

    async def set_webhook(self, token: str, url: str, secret: str) -> None:
        payload = {
            "url": url,
            "secret_token": secret,
            "allowed_updates": list(ALLOWED_UPDATES),
            "max_connections": MAX_CONNECTIONS,
        }
        await self._call(token, "setWebhook", payload, policy=SETUP_POLICY, account=bot_id_of(token))

    async def delete_webhook(self, token: str) -> None:
        await self._call(token, "deleteWebhook", {}, policy=SETUP_POLICY, account=bot_id_of(token))

    async def send_message(self, token: str, chat_id: str, text: str, markup: dict[str, Any] | None) -> str:
        payload: dict[str, Any] = {"chat_id": chat_id, "text": text}
        if markup is not None:
            payload["reply_markup"] = markup
        result = await self._call(token, "sendMessage", payload, policy=SEND_POLICY, account=bot_id_of(token))
        message_id = result.get("message_id") if isinstance(result, Mapping) else None
        return str(message_id) if isinstance(message_id, int) else ""


class TelegramSender:
    """The ChannelSender for Telegram. A long text goes in parts; the buttons ride on the last part, and the
    provider message id is the last part's (a status never arrives for Telegram: 10.1 capabilities)."""

    def __init__(self, api: TelegramBotApi) -> None:
        self._api = api

    async def send(self, account: SendingAccount, delivery: Delivery) -> str:
        parts = split_message(delivery.text)
        if not parts:
            raise DeliveryFailed("empty_message", permanent=True)
        markup = inline_keyboard(delivery)
        sent = ""
        try:
            for index, part in enumerate(parts):
                last = index == len(parts) - 1
                sent = await self._api.send_message(
                    account.credentials, delivery.to, part, markup if last else None
                )
        except TelegramTokenRejected:
            raise DeliveryFailed("credentials_rejected", permanent=True) from None
        except ProviderCallError as exc:
            if exc.status == 403:
                raise DeliveryFailed("recipient_blocked", permanent=True, opted_out=True) from None
            if exc.status == 400:
                raise DeliveryFailed("bad_request", permanent=True, provider_code=exc.provider_code) from None
            raise DeliveryFailed("provider_error", permanent=False, provider_code=exc.provider_code) from exc
        # Telegram numbers messages per chat; the bot id keeps ours apart from other bots'. No chat id here:
        # this column is not encrypted.
        return f"tg:{account.external_account_id}:{delivery.message_id}:{sent}" if sent else ""
