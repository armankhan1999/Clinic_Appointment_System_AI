"""Staff endpoints of the channels context: channel accounts, the inbox and its conversations (E03-S01,
E03-S08, E03-S11-T04, E10-S07; backend LLD 7.3).

`GET /events?topics=inbox` is a server-sent event stream (E10-S07-T04): every EVENT_POLL_S it reads the
fingerprint of the waiting tickets the caller can see and sends `event: inbox` when it changed, with the
server's time; a comment line keeps idle proxies from closing it. The stream ends after EVENT_STREAM_S and
the browser reconnects with its cookie, so a revoked session or a lost permission stops it within that time.
Until Valkey is set up (D-69) the fingerprint is a database read, one indexed aggregate per stream.
"""

import asyncio
import json
from collections.abc import AsyncIterator
from dataclasses import asdict, dataclass
from datetime import UTC, datetime
from typing import Annotated, Final, Literal
from uuid import UUID

import structlog
from fastapi import APIRouter, Depends, Query, Request, Response
from fastapi.responses import StreamingResponse
from pydantic import Field, SecretStr

from clinic.channels.app.channel_accounts import AccountView, WhatsAppSignup
from clinic.channels.app.inbox import ConversationView, InboxFilters, InboxItem
from clinic.channels.app.templates import TemplateView, Version
from clinic.channels.wiring import StaffChannels
from clinic.identity.api.deps import requires
from clinic.identity.app.access import StaffPrincipal
from clinic.identity.domain.permissions import Permission
from clinic.shared.api.client import origin_of
from clinic.shared.api.concurrency import ExpectedVersion, etag
from clinic.shared.api.endpoint import endpoint
from clinic.shared.api.idempotency import REPLAYED_HEADER, IdempotencyKeyHeader
from clinic.shared.api.pagination import CursorQuery
from clinic.shared.api.routing import StrictRoute
from clinic.shared.api.schemas import Identifier, PlainText, QueryParams, RequestBody
from clinic.shared.observability import safe_exception_fields
from clinic.shared.tenancy import current_tenant, tenant_scope

log = structlog.get_logger(__name__)

router = APIRouter(tags=["channels"], route_class=StrictRoute)

ChannelReader = Annotated[StaffPrincipal, requires(Permission.CHANNELS_READ)]
ChannelManager = Annotated[StaffPrincipal, requires(Permission.CHANNELS_MANAGE)]
InboxReader = Annotated[StaffPrincipal, requires(Permission.CONVERSATIONS_READ)]
Replier = Annotated[StaffPrincipal, requires(Permission.CONVERSATIONS_REPLY)]

# BotFather's tokens: the bot id, a colon and 35 characters (channels/infra/telegram.py checks it again).
BOT_KEY_SHAPE: Final = r"^[0-9]{5,20}:[A-Za-z0-9_-]{30,80}$"
GRAPH_ID: Final = r"^[0-9]{5,30}$"
MAX_REPLY: Final = 4000
EVENT_POLL_S: Final = 5.0
EVENT_PING_S: Final = 15.0
EVENT_STREAM_S: Final = 300.0


def channel_services(request: Request) -> StaffChannels:
    services: StaffChannels = request.app.state.channels
    return services


Channels = Annotated[StaffChannels, Depends(channel_services)]


class TelegramIn(RequestBody):
    bot_token: str = Field(min_length=36, max_length=101, pattern=BOT_KEY_SHAPE)
    branch_id: UUID | None = None


class WhatsAppIn(RequestBody):
    waba_id: str = Field(min_length=5, max_length=30, pattern=GRAPH_ID)
    phone_number_id: str = Field(min_length=5, max_length=30, pattern=GRAPH_ID)
    code: str = Field(min_length=10, max_length=1024, pattern=r"^[A-Za-z0-9_.\-]+$")


class EventParams(QueryParams):
    topics: Literal["inbox"]


class AccountPatch(RequestBody):
    status: Literal["active", "disabled"]


class InboxParams(CursorQuery):
    channel: Literal["whatsapp", "telegram", "sms", "email", "webchat"] | None = None
    status: Literal["open", "claimed", "waiting"] = "waiting"
    mine: bool = False
    branch_id: UUID | None = None


TemplateName = Annotated[str, Field(min_length=2, max_length=40, pattern=r"^[a-z_]+$")]
VariableName = Annotated[str, Field(min_length=1, max_length=40, pattern=r"^[a-z][a-z0-9_]*$")]


class TemplateVersionIn(RequestBody):
    locale: Literal["en", "hi"]
    body_text: PlainText = Field(min_length=1, max_length=1024)
    variables: list[VariableName] = Field(default_factory=list, max_length=20)


class TemplateIn(RequestBody):
    channel_account_id: UUID
    name: TemplateName
    category: Literal["utility", "authentication", "marketing"]
    versions: list[TemplateVersionIn] = Field(min_length=1, max_length=2)


class TemplateVersionPatch(RequestBody):
    locale: Literal["en", "hi"]
    body_text: PlainText = Field(min_length=1, max_length=1024)
    variables: list[VariableName] = Field(default_factory=list, max_length=20)


class TemplateParams(QueryParams):
    channel_account_id: UUID | None = None


@dataclass(frozen=True)
class TemplateOut:
    id: UUID
    channel_account_id: UUID
    name: str
    locale: str
    category: str
    body_text: str
    variables: list[str]
    approval_status: str
    rejected_reason: str | None
    updated_at: datetime
    version: int


@dataclass(frozen=True)
class TemplatesOut:
    items: list[TemplateOut]


def template_out(view: TemplateView) -> TemplateOut:
    return TemplateOut(**{**asdict(view), "variables": list(view.variables)})


class ReplyIn(RequestBody):
    text: PlainText = Field(min_length=1, max_length=MAX_REPLY)
    # The Suggest reply draft this text was written from, if any (E10-S09-T02).
    draft_id: Identifier | None = None


@dataclass(frozen=True)
class AccountOut:
    id: UUID
    channel: str
    provider: str
    external_account_id: str
    display_number: str | None
    branch_id: UUID | None
    status: str
    incoming: str
    quality_rating: str | None
    messaging_tier: str | None
    inr_billing_confirmed: bool
    sent_last_hour: int
    failed_last_hour: int
    version: int
    updated_at: datetime


@dataclass(frozen=True)
class AccountsOut:
    items: list[AccountOut]


@dataclass(frozen=True)
class InboxItemOut:
    ticket_id: UUID
    conversation_id: UUID | None
    channel: str | None
    person_name: str | None
    branch_id: UUID | None
    reason: str
    status: str
    priority: str
    assigned_to_me: bool
    claimed: bool
    created_at: datetime
    sla_due_at: datetime | None
    breached: bool


@dataclass(frozen=True)
class InboxOut:
    items: list[InboxItemOut]
    next_cursor: str | None
    server_time: datetime


@dataclass(frozen=True)
class LineOut:
    id: UUID
    direction: str
    sender_kind: str
    kind: str
    text: str | None
    status: str
    created_at: datetime


@dataclass(frozen=True)
class ConversationOut:
    id: UUID
    channel: str
    status: str
    ai_active: bool
    branch_id: UUID | None
    person_name: str | None
    claimed: bool
    assigned_to_me: bool
    reply_window_ends_at: datetime | None
    messages: list[LineOut]
    server_time: datetime


@dataclass(frozen=True)
class QueuedOut:
    message_id: UUID


def account_out(view: AccountView) -> AccountOut:
    return AccountOut(**asdict(view))


def item_out(item: InboxItem) -> InboxItemOut:
    return InboxItemOut(
        ticket_id=item.ticket_id,
        conversation_id=item.conversation_id,
        channel=item.channel,
        person_name=item.person_name,
        branch_id=item.branch_id,
        reason=item.reason,
        status=item.status,
        priority=item.priority,
        assigned_to_me=item.assigned_to_me,
        claimed=item.assigned_staff_user_id is not None,
        created_at=item.created_at,
        sla_due_at=item.sla_due_at,
        breached=item.breached,
    )


def conversation_out(view: ConversationView) -> ConversationOut:
    return ConversationOut(
        id=view.id,
        channel=view.channel,
        status=view.status,
        ai_active=view.ai_active,
        branch_id=view.branch_id,
        person_name=view.person_name,
        claimed=view.assigned_staff_user_id is not None,
        assigned_to_me=view.assigned_to_me,
        reply_window_ends_at=view.reply_window_ends_at,
        messages=[LineOut(**asdict(line)) for line in view.messages],
        server_time=view.server_time,
    )


# --- channel accounts ---


@router.get("/channel-accounts")
@endpoint(auth="staff", entitlement=None, idempotency="none", rate_limit="R")
async def list_channel_accounts(principal: ChannelReader, channels: Channels) -> AccountsOut:
    return AccountsOut([account_out(view) for view in await channels.accounts.list(principal)])


@router.get("/channel-accounts/{account_id}")
@endpoint(auth="staff", entitlement=None, idempotency="none", rate_limit="R")
async def get_channel_account(
    account_id: UUID, request: Request, response: Response, principal: ChannelReader, channels: Channels
) -> AccountOut:
    view = await channels.accounts.get(principal, account_id, origin_of(request))
    response.headers["ETag"] = etag(view.version)
    return account_out(view)


@router.post("/channel-accounts/telegram", status_code=201)
@endpoint(auth="staff", entitlement=None, idempotency="key", rate_limit="W")
async def connect_telegram(
    body: TelegramIn,
    key: IdempotencyKeyHeader,
    request: Request,
    response: Response,
    principal: ChannelManager,
    channels: Channels,
) -> AccountOut:
    connected = await channels.accounts.enable_telegram(
        principal, SecretStr(body.bot_token), body.branch_id, origin_of(request), idempotency_key=key
    )
    response.headers["ETag"] = etag(connected.account.version)
    if connected.replayed:
        response.headers[REPLAYED_HEADER] = "true"
    return account_out(connected.account)


@router.post("/channel-accounts/whatsapp", status_code=201)
@endpoint(auth="staff", entitlement=None, idempotency="key", rate_limit="W")
async def connect_whatsapp(
    body: WhatsAppIn,
    key: IdempotencyKeyHeader,
    request: Request,
    response: Response,
    principal: ChannelManager,
    channels: Channels,
) -> AccountOut:
    signup = WhatsAppSignup(body.waba_id, body.phone_number_id, SecretStr(body.code))
    connected = await channels.accounts.connect_whatsapp(
        principal, signup, origin_of(request), idempotency_key=key
    )
    response.headers["ETag"] = etag(connected.account.version)
    if connected.replayed:
        response.headers[REPLAYED_HEADER] = "true"
    return account_out(connected.account)


@router.patch("/channel-accounts/{account_id}")
@endpoint(auth="staff", entitlement=None, idempotency="natural", rate_limit="W")
async def patch_channel_account(
    account_id: UUID,
    body: AccountPatch,
    version: ExpectedVersion,
    request: Request,
    response: Response,
    principal: ChannelManager,
    channels: Channels,
) -> AccountOut:
    view = await channels.accounts.set_status(principal, account_id, body.status, origin_of(request), version)
    response.headers["ETag"] = etag(view.version)
    return account_out(view)


# --- inbox ---


@router.get("/inbox")
@endpoint(auth="staff", entitlement=None, idempotency="none", rate_limit="R")
async def list_inbox(
    query: Annotated[InboxParams, Query()], principal: InboxReader, channels: Channels
) -> InboxOut:
    filters = InboxFilters(query.channel, query.status, query.mine, query.branch_id)
    found = await channels.inbox.items(principal, filters, limit=query.limit, cursor=query.cursor)
    return InboxOut([item_out(item) for item in found.page.items], found.page.next_cursor, found.server_time)


@router.get("/events", response_class=StreamingResponse)
@endpoint(auth="staff", entitlement=None, idempotency="none", rate_limit="R", activity=False)
async def stream_events(
    query: Annotated[EventParams, Query()], request: Request, principal: InboxReader, channels: Channels
) -> StreamingResponse:
    ctx = current_tenant()

    async def stream() -> AsyncIterator[str]:
        yield "retry: 5000\n\n"
        loop = asyncio.get_running_loop()
        started = pinged = loop.time()
        seen: str | None = None
        while loop.time() - started < EVENT_STREAM_S and not await request.is_disconnected():
            try:
                with tenant_scope(ctx):
                    current = await channels.inbox.signature(principal)
            except Exception as exc:  # the browser reconnects; the page keeps its 30 s refresh meanwhile
                log.warning("event_stream_failed", topic=query.topics, **safe_exception_fields(exc))
                return
            if current != seen:
                data = json.dumps({"server_time": datetime.now(UTC).isoformat()})
                yield f"event: {query.topics}\ndata: {data}\n\n"
                seen, pinged = current, loop.time()
            elif loop.time() - pinged >= EVENT_PING_S:
                yield ": ping\n\n"
                pinged = loop.time()
            await asyncio.sleep(EVENT_POLL_S)

    return StreamingResponse(
        stream(),
        media_type="text/event-stream",
        headers={"Cache-Control": "no-store", "X-Accel-Buffering": "no"},
    )


@router.get("/conversations/{conversation_id}")
@endpoint(auth="staff", entitlement=None, idempotency="none", rate_limit="R")
async def get_conversation(
    conversation_id: UUID, request: Request, principal: InboxReader, channels: Channels
) -> ConversationOut:
    view = await channels.inbox.conversation(principal, conversation_id, origin_of(request))
    return conversation_out(view)


@router.post("/conversations/{conversation_id}/claim", status_code=204)
@endpoint(auth="staff", entitlement=None, idempotency="natural", rate_limit="W")
async def claim_conversation(
    conversation_id: UUID, request: Request, principal: Replier, channels: Channels
) -> None:
    await channels.inbox.claim(principal, conversation_id, origin_of(request))


@router.post("/conversations/{conversation_id}/release", status_code=204)
@endpoint(auth="staff", entitlement=None, idempotency="natural", rate_limit="W")
async def release_conversation(
    conversation_id: UUID, request: Request, principal: Replier, channels: Channels
) -> None:
    await channels.inbox.release(principal, conversation_id, origin_of(request))


@router.post("/conversations/{conversation_id}/messages", status_code=202)
@endpoint(auth="staff", entitlement=None, idempotency="key", rate_limit="W")
async def reply_in_conversation(
    conversation_id: UUID,
    body: ReplyIn,
    key: IdempotencyKeyHeader,
    request: Request,
    principal: Replier,
    channels: Channels,
) -> QueuedOut:
    message_id = await channels.inbox.reply(
        principal, conversation_id, body.text, origin_of(request), idempotency_key=key, draft_id=body.draft_id
    )
    return QueuedOut(message_id)


# --- message templates ---


@router.get("/message-templates")
@endpoint(auth="staff", entitlement=None, idempotency="none", rate_limit="R")
async def list_message_templates(
    query: Annotated[TemplateParams, Query()], principal: ChannelReader, channels: Channels
) -> TemplatesOut:
    views = await channels.templates.list(principal, query.channel_account_id)
    return TemplatesOut([template_out(view) for view in views])


@router.get("/message-templates/{template_id}")
@endpoint(auth="staff", entitlement=None, idempotency="none", rate_limit="R")
async def get_message_template(
    template_id: UUID, request: Request, response: Response, principal: ChannelReader, channels: Channels
) -> TemplateOut:
    view = await channels.templates.get(principal, template_id, origin_of(request))
    response.headers["ETag"] = etag(view.version)
    return template_out(view)


@router.patch("/message-templates/{template_id}")
@endpoint(auth="staff", entitlement=None, idempotency="natural", rate_limit="W")
async def patch_message_template(
    template_id: UUID,
    body: TemplateVersionPatch,
    version: ExpectedVersion,
    request: Request,
    response: Response,
    principal: ChannelManager,
    channels: Channels,
) -> TemplateOut:
    edited = Version(body.locale, body.body_text, tuple(body.variables))
    view = await channels.templates.update(principal, template_id, edited, origin_of(request), version)
    response.headers["ETag"] = etag(view.version)
    return template_out(view)


@router.post("/message-templates/{template_id}/submit")
@endpoint(auth="staff", entitlement=None, idempotency="state", rate_limit="W")
async def submit_message_template(
    template_id: UUID, request: Request, principal: ChannelManager, channels: Channels
) -> TemplatesOut:
    views = await channels.templates.submit(principal, template_id, origin_of(request))
    return TemplatesOut([template_out(view) for view in views])


@router.post("/message-templates", status_code=201)
@endpoint(auth="staff", entitlement=None, idempotency="key", rate_limit="W")
async def create_message_templates(
    body: TemplateIn,
    key: IdempotencyKeyHeader,
    request: Request,
    response: Response,
    principal: ChannelManager,
    channels: Channels,
) -> TemplatesOut:
    versions = [Version(v.locale, v.body_text, tuple(v.variables)) for v in body.versions]
    created = await channels.templates.create(
        principal,
        body.channel_account_id,
        body.name,
        body.category,
        versions,
        origin_of(request),
        idempotency_key=key,
    )
    if created.replayed:
        response.headers[REPLAYED_HEADER] = "true"
    return TemplatesOut([template_out(view) for view in created.items])
