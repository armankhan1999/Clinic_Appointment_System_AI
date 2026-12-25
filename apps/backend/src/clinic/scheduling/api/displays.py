"""Waiting-hall screens (E13-S04; backend LLD 7.3). Plan feature F13.

Branch admins create a screen for a branch and its rooms, list the screens, pair one with the code its TV
shows, and revoke one. The TV itself has no session: it asks for a pairing code, which also sets its device
token as an httpOnly cookie for the display paths only, then reads its feed and event stream with that
cookie. No other route accepts the cookie, and these routes accept nothing else. Both TV calls are limited
per address. A device that is unknown, not paired yet or revoked gets one and the same 401.
"""

import asyncio
import json
from collections.abc import AsyncIterator
from dataclasses import asdict, dataclass
from datetime import UTC, datetime
from typing import Annotated, Final
from uuid import UUID

import structlog
from fastapi import APIRouter, Query, Request, Response
from fastapi.responses import StreamingResponse
from pydantic import Field, StringConstraints

from clinic.agent.rate_limit import RateLimiter
from clinic.api.deps import Api
from clinic.identity.api.deps import requires
from clinic.identity.api.patient import client_of
from clinic.identity.app.access import StaffPrincipal
from clinic.identity.domain.permissions import Permission
from clinic.scheduling.api.deps import Scheduling
from clinic.scheduling.api.queue import QUEUE_FEATURE
from clinic.scheduling.app.displays import DisplayFeed, DisplayView
from clinic.shared.api.client import client_key
from clinic.shared.api.endpoint import endpoint
from clinic.shared.api.idempotency import IdempotencyKeyHeader
from clinic.shared.api.routing import StrictRoute
from clinic.shared.api.schemas import Identifier, PlainText, QueryParams, RequestBody, Room
from clinic.shared.errors import RateLimited, Unauthenticated
from clinic.shared.observability import new_request_id, request_id_var, safe_exception_fields
from clinic.shared.tenancy import Actor, TenantContext, tenant_scope

log = structlog.get_logger(__name__)

router = APIRouter(tags=["queue"], route_class=StrictRoute)

DEVICE_COOKIE: Final = "display_device"
DEVICE_COOKIE_PATH: Final = "/api/v1/queue/display"  # the feed and its stream, nothing else
DEVICE_COOKIE_DAYS: Final = 400  # the longest a browser keeps a cookie; revoking ends it sooner
STREAM_S: Final = 300.0  # the browser reconnects with its cookie, so the token is proven again
POLL_S: Final = 2.0  # a call reaches the screen within 5 s (E13-S04-AC2)
PING_S: Final = 15.0

Manager = Annotated[StaffPrincipal, requires(Permission.QUEUE_DISPLAYS_MANAGE)]  # branch admin

PairingCode = Annotated[str, StringConstraints(min_length=6, max_length=6, pattern=r"^[0-9]{6}$")]


class DisplayIn(RequestBody):
    branch_id: Identifier
    name: PlainText = Field(min_length=1, max_length=120)
    rooms: list[Room] = Field(default_factory=list, max_length=100)  # none: the whole branch


class DisplayParams(QueryParams):
    branch_id: Identifier | None = None


class PairIn(RequestBody):
    code: PairingCode


@dataclass(frozen=True)
class DisplayOut:
    id: UUID
    branch_id: UUID
    name: str
    rooms: list[str]
    status: str
    paired_at: datetime | None
    last_seen_at: datetime | None
    display_path: str
    version: int


@dataclass(frozen=True)
class DisplayList:
    items: list[DisplayOut]


def display_out(view: DisplayView) -> DisplayOut:
    return DisplayOut(
        view.device_id,
        view.branch_id,
        view.name,
        list(view.rooms),
        view.status,
        view.paired_at,
        view.last_seen_at,
        view.display_path,
        view.version,
    )


@router.post("/display-devices", status_code=201)
@endpoint(auth="staff", entitlement=QUEUE_FEATURE, idempotency="key", rate_limit="W")
async def create_display(
    body: DisplayIn, key: IdempotencyKeyHeader, request: Request, principal: Manager, scheduling: Scheduling
) -> DisplayOut:
    """A screen waiting to be paired; open `display_path` on the TV to show its code. A branch outside the
    caller's reach is 404. A retry with the same Idempotency-Key answers the first screen."""
    view = await scheduling.displays.create(
        principal, body.branch_id, body.name, body.rooms, client_of(request), key=key
    )
    return display_out(view)


@router.get("/display-devices")
@endpoint(auth="staff", entitlement=QUEUE_FEATURE, idempotency="none", rate_limit="R")
async def list_displays(
    query: Annotated[DisplayParams, Query()], principal: Manager, scheduling: Scheduling
) -> DisplayList:
    """The screens of the caller's branches (at most 200), revoked ones last."""
    views = await scheduling.displays.list(principal, query.branch_id)
    return DisplayList([display_out(each) for each in views])


@router.post("/display-devices/{device_id}/pair")
@endpoint(auth="staff", entitlement=QUEUE_FEATURE, idempotency="state", rate_limit="W")
async def pair_display(
    device_id: UUID, body: PairIn, request: Request, principal: Manager, scheduling: Scheduling
) -> DisplayOut:
    """The admin types the 6-digit code the TV shows. A wrong or expired code, or a screen not waiting to be
    paired, is 422 VALIDATION_ERROR."""
    return display_out(await scheduling.displays.pair(principal, device_id, body.code, client_of(request)))


@router.delete("/display-devices/{device_id}", status_code=204)
@endpoint(auth="staff", entitlement=QUEUE_FEATURE, idempotency="natural", rate_limit="W")
async def revoke_display(
    device_id: UUID, request: Request, principal: Manager, scheduling: Scheduling
) -> None:
    """The screen stops showing the queue at its next check (within 60 s)."""
    await scheduling.displays.revoke(principal, device_id, client_of(request))


@dataclass(frozen=True)
class PairingCodeOut:
    code: str
    expires_at: datetime


@dataclass(frozen=True)
class CalledOut:
    label: str
    room: str | None
    status: str
    called_at: datetime | None


@dataclass(frozen=True)
class DisplayFeedOut:
    name: str
    rooms: list[str]
    called: list[CalledOut]
    server_time: datetime


def feed_out(feed: DisplayFeed) -> DisplayFeedOut:
    called = [CalledOut(each.label, each.room, each.status, each.called_at) for each in feed.called]
    return DisplayFeedOut(feed.name, list(feed.rooms), called, feed.server_time)


def _limit(limiter: RateLimiter, request: Request) -> None:
    if limiter.check(client_key(request)) != "ok":
        raise RateLimited("Too many requests from this screen. Please wait a minute.")


def _screen_context(tenant_id: UUID, device_id: UUID) -> TenantContext:
    return TenantContext(
        tenant_id=tenant_id,
        actor=Actor(kind="system", audit_id=f"display:{device_id}"),
        source="display",
        request_id=request_id_var.get() or new_request_id(),
    )


@router.post("/display-devices/{device_id}/pairing-codes", status_code=201)
@endpoint(auth="public", entitlement=QUEUE_FEATURE, idempotency="state", rate_limit="A")
async def request_pairing_code(
    device_id: UUID, request: Request, response: Response, scheduling: Scheduling, api: Api
) -> PairingCodeOut:
    """For the TV at the screen's display URL: a 6-digit code to show, valid 10 minutes, replacing any earlier
    one, and a new device token in an httpOnly cookie that works once the admin pairs the screen. A screen
    already paired or revoked, or an unknown id, is 404."""
    _limit(scheduling.screen_codes, request)
    tenant_id = await scheduling.displays.waiting_screen(device_id)
    with tenant_scope(_screen_context(tenant_id, device_id)):
        issued = await scheduling.displays.issue_code(device_id)
    response.set_cookie(
        DEVICE_COOKIE,
        issued.device_token,
        max_age=DEVICE_COOKIE_DAYS * 24 * 3600,
        httponly=True,
        samesite="strict",
        secure=api.settings.env == "production",
        path=DEVICE_COOKIE_PATH,
    )
    response.headers["Cache-Control"] = "no-store"
    return PairingCodeOut(issued.code, issued.expires_at)


@router.get("/queue/display")
@endpoint(auth="public", entitlement=QUEUE_FEATURE, idempotency="none", rate_limit="R")
async def display_feed(request: Request, response: Response, scheduling: Scheduling) -> DisplayFeedOut:
    """The latest calls for the screen's rooms (the whole branch when it has none): token labels, rooms and
    states only. 401 until the admin pairs the screen, and again once it is revoked."""
    _limit(scheduling.screen_reads, request)
    screen = await scheduling.displays.paired_screen(request.cookies.get(DEVICE_COOKIE))
    with tenant_scope(_screen_context(screen.tenant_id, screen.device_id)):
        feed = await scheduling.displays.feed(screen)
    response.headers["Cache-Control"] = "no-store"
    return feed_out(feed)


@router.get("/queue/display/events", response_class=StreamingResponse)
@endpoint(auth="public", entitlement=QUEUE_FEATURE, idempotency="none", rate_limit="S", activity=False)
async def display_events(request: Request, scheduling: Scheduling) -> StreamingResponse:
    """`event: feed` with the feed whenever it changes, checked every 2 s against the device token, so a
    revoked screen gets `event: unpaired` and the stream ends within seconds; `event: alive` every 15 s
    otherwise. The stream ends after 5 minutes and the browser reconnects with its cookie."""
    _limit(scheduling.screen_reads, request)
    screen = await scheduling.displays.paired_screen(request.cookies.get(DEVICE_COOKIE))
    ctx = _screen_context(screen.tenant_id, screen.device_id)
    with tenant_scope(ctx):
        first = await scheduling.displays.feed(screen)

    async def stream() -> AsyncIterator[str]:
        yield "retry: 5000\n\n"
        loop = asyncio.get_running_loop()
        started = pinged = loop.time()
        feed: DisplayFeed | None = first
        seen: object = None
        while loop.time() - started < STREAM_S and not await request.is_disconnected():
            if feed is not None and (feed.name, feed.rooms, feed.called) != seen:
                yield f"event: feed\ndata: {_json(feed)}\n\n"
                seen, pinged = (feed.name, feed.rooms, feed.called), loop.time()
            elif loop.time() - pinged >= PING_S:  # named, so the page sees the stream is alive (AC3)
                yield f"event: alive\ndata: {json.dumps({'server_time': datetime.now(UTC).isoformat()})}\n\n"
                pinged = loop.time()
            await asyncio.sleep(POLL_S)
            try:
                with tenant_scope(ctx):
                    feed = await scheduling.displays.feed(screen)
            except Unauthenticated:
                yield "event: unpaired\ndata: {}\n\n"
                return
            except Exception as exc:  # the browser reconnects; the page polls meanwhile
                log.warning("display_stream_failed", **safe_exception_fields(exc))
                return

    return StreamingResponse(
        stream(),
        media_type="text/event-stream",
        headers={"Cache-Control": "no-store", "X-Accel-Buffering": "no"},
    )


def _json(feed: DisplayFeed) -> str:
    return json.dumps(asdict(feed_out(feed)), default=_iso, separators=(",", ":"))


def _iso(value: object) -> str:
    if isinstance(value, datetime):
        return value.isoformat()
    raise TypeError(f"not JSON: {type(value).__name__}")
