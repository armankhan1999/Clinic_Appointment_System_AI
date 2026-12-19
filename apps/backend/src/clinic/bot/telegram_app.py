"""Telegram adapter (python-telegram-bot, long polling, D-18). No business rules live here."""

import asyncio
from collections.abc import AsyncIterator, Callable, Coroutine
from contextlib import asynccontextmanager
from typing import Any

import structlog
from telegram import (
    Update,
)
from telegram.constants import ChatAction, ChatType
from telegram.error import BadRequest, TelegramError
from telegram.ext import (
    Application,
    ApplicationBuilder,
    CallbackQueryHandler,
    ContextTypes,
    ExtBot,
    JobQueue,
    MessageHandler,
    filters,
)

from clinic.bot.telegram_send import Markup, send_reply
from clinic.conversation.service import ConversationService
from clinic.domain.messages import IncomingUser
from clinic.observability import safe_exception_fields
from clinic.services.reminders import ReminderService
from clinic.shared.tenancy import Actor, tenant_one_scope

log = structlog.get_logger(__name__)

type BotApplication = Application[
    ExtBot[None],
    ContextTypes.DEFAULT_TYPE,
    dict[Any, Any],
    dict[Any, Any],
    dict[Any, Any],
    JobQueue[ContextTypes.DEFAULT_TYPE],
]


def serves_chat(chat_type: str) -> bool:
    """Contact sharing only works in private chats, and patient data must never reach a group."""
    return chat_type == ChatType.PRIVATE


class UserLocks:
    """One update at a time per user (consistent registration state and memory) while different users are
    served concurrently. A lock is dropped once nobody holds or waits for it, so the map stays bounded."""

    def __init__(self) -> None:
        self._locks: dict[int, tuple[asyncio.Lock, int]] = {}

    @asynccontextmanager
    async def hold(self, user_id: int) -> AsyncIterator[None]:
        lock, users = self._locks.get(user_id, (asyncio.Lock(), 0))
        self._locks[user_id] = (lock, users + 1)
        try:
            async with lock:
                yield
        finally:
            lock, users = self._locks[user_id]
            if users <= 1:
                del self._locks[user_id]
            else:
                self._locks[user_id] = (lock, users - 1)

    def active(self) -> int:
        return len(self._locks)


# Seconds; E4-S1-AC1: the reminder job runs every 5 minutes. The worker sends clinic notices (P4-S01-T05).
JOB_INTERVALS = {"reminders": 300}


def schedule_jobs(application: BotApplication, reminders: ReminderService) -> None:
    job_queue = application.job_queue
    if job_queue is None:
        raise RuntimeError("python-telegram-bot was installed without the job-queue extra")

    # Release N0 (data LLD 4.5): each run is tenant 1's until jobs carry their tenant in the envelope.
    async def run_reminders(_: ContextTypes.DEFAULT_TYPE) -> None:
        with tenant_one_scope(
            "job.reminders", source="job", actor=Actor(kind="system", audit_id="reminders")
        ):
            try:
                await reminders.run_once()
            except Exception as exc:  # one bad run must not stop the scheduler; logged
                log.error("reminder_job_failed", **safe_exception_fields(exc))
            log.info("scheduler_heartbeat", job="reminders")

    job_queue.run_repeating(run_reminders, interval=JOB_INTERVALS["reminders"], first=15, name="reminders")


TYPING_REFRESH_S = 4.0  # Telegram shows "typing" for 5 s or less per call (Bot.send_chat_action)


@asynccontextmanager
async def keep_typing(
    send: Callable[[], Coroutine[Any, Any, object]], interval: float = TYPING_REFRESH_S
) -> AsyncIterator[None]:
    """Shows "typing..." while a reply is prepared; a failed status update never delays or blocks it."""

    async def renew() -> None:
        while True:
            try:
                await send()
            except TelegramError as exc:
                log.info("typing_status_failed", error=type(exc).__name__)
            await asyncio.sleep(interval)

    task = asyncio.create_task(renew())
    try:
        yield
    finally:
        task.cancel()
        await asyncio.gather(task, return_exceptions=True)


class TelegramAdapter:
    def __init__(self, conversation: ConversationService) -> None:
        self._conversation = conversation
        self._locks = UserLocks()

    async def on_text(self, update: Update, _: ContextTypes.DEFAULT_TYPE) -> None:
        message, user = update.effective_message, update.effective_user
        if message is None or user is None or message.text is None:
            return
        async with (
            self._locks.hold(user.id),
            keep_typing(lambda: message.reply_chat_action(ChatAction.TYPING)),
        ):
            replies = await self._conversation.handle_text(IncomingUser(user.id), message.text)
        for reply in replies:
            await send_reply(message.reply_text, reply)

    async def on_contact(self, update: Update, _: ContextTypes.DEFAULT_TYPE) -> None:
        message, user = update.effective_message, update.effective_user
        if message is None or user is None or message.contact is None:
            return
        async with self._locks.hold(user.id):
            replies = await self._conversation.handle_contact(
                IncomingUser(user.id),
                contact_user_id=message.contact.user_id,
                phone=message.contact.phone_number,
            )
        for reply in replies:
            await send_reply(message.reply_text, reply)

    async def on_callback(self, update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
        query = update.callback_query
        chat = update.effective_chat
        if query is None or chat is None or not serves_chat(chat.type):
            return
        await query.answer()
        try:
            await query.edit_message_reply_markup(reply_markup=None)  # one tap per button set
        except BadRequest as exc:
            log.info("callback_markup_not_removed", error=exc.message)
        async with self._locks.hold(query.from_user.id):
            replies = await self._conversation.handle_callback(
                IncomingUser(query.from_user.id), query.data or ""
            )

        async def send(text: str, reply_markup: Markup = None) -> object:
            return await context.bot.send_message(chat.id, text, reply_markup=reply_markup)

        for reply in replies:
            await send_reply(send, reply)

    async def on_error(self, _: object, context: ContextTypes.DEFAULT_TYPE) -> None:
        if context.error is not None:
            log.error("telegram_handler_error", **safe_exception_fields(context.error))


def build_application(
    token: str,
    conversation: ConversationService,
    *,
    on_shutdown: Callable[[BotApplication], Coroutine[Any, Any, None]],
) -> BotApplication:
    adapter = TelegramAdapter(conversation)
    application = (
        ApplicationBuilder().token(token).concurrent_updates(True).post_shutdown(on_shutdown).build()
    )
    private_messages = filters.ChatType.PRIVATE & filters.UpdateType.MESSAGE
    application.add_handler(MessageHandler(private_messages & filters.CONTACT, adapter.on_contact))
    application.add_handler(MessageHandler(private_messages & filters.TEXT, adapter.on_text))
    application.add_handler(CallbackQueryHandler(adapter.on_callback))
    application.add_error_handler(adapter.on_error)
    return application
