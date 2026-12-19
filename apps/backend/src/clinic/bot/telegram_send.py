"""Sending a Reply through the Telegram Bot API: markup, long texts and one retry after a network failure.

Apart from the bot (telegram_app.py), so the worker can send clinic notices without loading the conversation.
"""

import asyncio
from collections.abc import Callable, Coroutine
from typing import Any, Protocol

import structlog
from telegram import (
    InlineKeyboardButton,
    InlineKeyboardMarkup,
    KeyboardButton,
    ReplyKeyboardMarkup,
    ReplyKeyboardRemove,
)
from telegram.error import BadRequest, NetworkError, TelegramError

from clinic.domain.messages import Reply
from clinic.services.reminders import DeliveryError

log = structlog.get_logger(__name__)

type Markup = InlineKeyboardMarkup | ReplyKeyboardMarkup | ReplyKeyboardRemove | None


def to_markup(reply: Reply) -> Markup:
    if reply.contact_button is not None:
        button = KeyboardButton(reply.contact_button.text, request_contact=True)
        return ReplyKeyboardMarkup([[button]], one_time_keyboard=True, resize_keyboard=True)
    if reply.inline_buttons:
        return InlineKeyboardMarkup(
            [
                [InlineKeyboardButton(b.text, callback_data=b.callback_data) for b in row]
                for row in reply.inline_buttons
            ]
        )
    if reply.remove_keyboard:
        return ReplyKeyboardRemove()
    return None


TELEGRAM_MAX_MESSAGE = 4096  # Bot API limit for a text message


def split_message(text: str, limit: int = TELEGRAM_MAX_MESSAGE) -> list[str]:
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
    return parts


type Sender = Callable[..., Coroutine[Any, Any, object]]


async def send_reply(send: Sender, reply: Reply, *, retry_delay: float = 1.0) -> None:
    """Send one reply; a network failure (not a malformed request) gets one more try.

    A reply can follow up to a minute of work, so losing it to one network blip is worse than the rare
    duplicate when the first attempt did reach Telegram but its answer timed out.
    """
    chunks = split_message(reply.text)
    for index, chunk in enumerate(chunks):
        markup = to_markup(reply) if index == len(chunks) - 1 else None
        try:
            await send(chunk, reply_markup=markup)
        except BadRequest:
            raise
        except NetworkError as exc:
            log.warning("reply_send_retry", error=type(exc).__name__)
            await asyncio.sleep(retry_delay)
            await send(chunk, reply_markup=markup)


class _SendsMessages(Protocol):
    async def send_message(self, chat_id: int, text: str, *, reply_markup: Markup = None) -> object: ...


class TelegramSender:
    """MessageSender for reminders and clinic notices; every Telegram failure becomes a DeliveryError."""

    def __init__(self, bot: _SendsMessages) -> None:
        self._bot = bot

    async def send(self, chat_id: int, reply: Reply) -> None:
        async def send_text(text: str, reply_markup: Markup = None) -> object:
            return await self._bot.send_message(chat_id, text, reply_markup=reply_markup)

        try:
            await send_reply(send_text, reply)
        except TelegramError as exc:
            raise DeliveryError(type(exc).__name__) from exc
