"""Which tenant a channel message belongs to, from the receiving channel identity alone (P2-S03-T02:
P2-S03-AC1, AC2 and the 60 s of AC6; backend LLD 6.3, 7.6; CTL-17, CTL-30).

`external_key` is the identity of our own account that received the message: the WhatsApp phone number ID, the
Telegram bot, the SMS sender ID. Take it only from a request whose signature or secret has been verified
(`clinic.shared.webhooks.verify`), never from the text of a message or a field a sender can fill in.

What each state of a route or tenant means here:

- pending approval, disabled or unknown: no route. The message is recorded without anything about its sender
  and answered 200; it is never guessed into a tenant.
- replaced: the new tenant, at the latest 60 s after the approval.
- tenant onboarding, active, suspended or offboarding: routed, with the status. A suspended hospital's
  patients still get emergency replies and its phone number (E05-S05-AC4), so whoever processes the message
  decides, not the gateway.
- tenant closed: no route. Offboarding disables its routes and deletes its data (data LLD 5.9), so nothing new
  may be stored for it, even if a route was left active.
- the lookup fails: `ChannelRoutingUnavailableError`, which the gateway answers with 503, so the provider
  sends the message again (P4-S04-AC5).

One `ChannelRoutes` and one `UnroutedWebhooks` per process, used from its event loop.
"""

import asyncio
import re
import time
from collections import OrderedDict, deque
from collections.abc import AsyncIterator, Callable
from contextlib import asynccontextmanager
from dataclasses import dataclass
from typing import Final, Literal, Protocol
from uuid import UUID

import structlog
from opentelemetry import metrics

from clinic.shared.db.unit_of_work import SessionSource, UnitOfWork
from clinic.shared.observability import new_request_id, request_id_var, safe_exception_fields
from clinic.shared.tenancy import Actor, TenantContext, tenant_scope

log = structlog.get_logger(__name__)

# Values of platform.channel_routes.channel that a webhook resolves: messages, and a hospital's payment
# gateway account (E19-S03).
type ChannelKind = Literal["whatsapp", "telegram", "sms", "razorpay"]
type TenantStatus = Literal["onboarding", "active", "suspended", "offboarding", "closed"]

# How long an answer is reused, counted from the start of its query: an approved route change takes effect
# within 60 s (P2-S03-AC6).
CACHE_SECONDS: Final = 60.0
# One lookup or insert. Razorpay gives a webhook 5 s, the shortest limit of any provider (backend LLD 7.6).
QUERY_TIMEOUT_SECONDS: Final = 3.0
# Identities without a route that are looked up, and then remembered, per CACHE_SECONDS. It bounds the
# queries, the rows and the memory that messages with random identities can cost.
MAX_UNKNOWN_IDENTITIES: Final = 300
# Five channel identities for each of the 1,000 facilities the pooled database is sized for (NFR-SCAL-1).
MAX_KNOWN_ROUTES: Final = 5000
ALERT_ABOVE: Final = 10
ALERT_WINDOW_SECONDS: Final = 300

# platform.channel_routes.external_key holds 1 to 200 characters. What no row can hold gets no query.
MAX_KEY_LENGTH: Final = 200
# The CHECKs of platform.unrouted_webhooks (p004): identifiers without spaces, so no text of a message fits.
_RECORDABLE_KEY: Final = re.compile(r"[A-Za-z0-9+][A-Za-z0-9_.:+@-]{0,199}")
_RECORDABLE_EVENT_TYPE: Final = re.compile(r"[A-Za-z0-9_.:-]{1,100}")

GATEWAY_ACTOR: Final = Actor(kind="system", audit_id="webhook-gateway")

type _Identity = tuple[ChannelKind, str]


class ChannelRoutingUnavailableError(Exception):
    """It is not known whether the message has a tenant, or a miss could not be recorded. Never acknowledge
    such a message: the provider has to send it again."""


@dataclass(frozen=True, slots=True)
class ChannelRoute:
    """The columns of platform.resolve_channel_route: ids and the tenant's status only."""

    tenant_id: UUID
    branch_id: UUID | None
    db_cluster_id: UUID
    tenant_status: TenantStatus


class ChannelRouteStore(Protocol):
    async def find_route(self, kind: ChannelKind, external_key: str) -> ChannelRoute | None:
        """The active route of one channel identity."""
        ...

    async def add_unrouted(self, kind: ChannelKind, external_key: str | None, event_type: str | None) -> None:
        """One committed row of platform.unrouted_webhooks."""
        ...


@dataclass(frozen=True, slots=True)
class _Known:
    route: ChannelRoute
    looked_up_at: float


class ChannelRoutes:
    """`resolve_channel` behind a cache of at most 60 s for identities with and without a route.

    The two are kept apart, so a flood of unknown identities cannot push a hospital's route out. A route that
    was found once is looked up again whatever the flood does; only an identity this process has not seen with
    a route can be refused, and it is then `ChannelRoutingUnavailableError`, not "no route".
    """

    def __init__(self, store: ChannelRouteStore, *, clock: Callable[[], float] = time.monotonic) -> None:
        self._store = store
        self._clock = clock
        self._known: OrderedDict[_Identity, _Known] = OrderedDict()  # least recently used first
        self._unknown: OrderedDict[_Identity, float] = OrderedDict()  # when looked up, oldest first
        self._lookups: dict[_Identity, asyncio.Task[ChannelRoute | Exception | None]] = {}
        self._refusal_logged_at: float | None = None

    async def resolve_channel(self, kind: ChannelKind, external_key: str) -> ChannelRoute | None:
        """The route of one of our channel identities, or None when no tenant may receive its messages.

        Raises `ChannelRoutingUnavailableError` when the database did not answer.
        """
        # isprintable() also refuses NUL and lone surrogates, which PostgreSQL text cannot hold.
        if not (0 < len(external_key) <= MAX_KEY_LENGTH and external_key.isprintable()):
            return None
        identity, now = (kind, external_key), self._clock()
        known = self._known.get(identity)
        if known is not None and now - known.looked_up_at < CACHE_SECONDS:
            self._known.move_to_end(identity)
            return known.route
        missed_at = self._unknown.get(identity)
        if missed_at is not None and now - missed_at < CACHE_SECONDS:
            return None
        lookup = self._lookups.get(identity)
        if lookup is None:
            if known is None:
                self._admit_unknown(now)
            lookup = asyncio.create_task(self._look_up(identity), name="channel-route-lookup")
            self._lookups[identity] = lookup
        found = await asyncio.shield(lookup)  # a message given up on leaves the query to the others
        if isinstance(found, Exception):
            raise ChannelRoutingUnavailableError("the channel route could not be looked up")
        return found

    def _admit_unknown(self, now: float) -> None:
        while self._unknown and now - next(iter(self._unknown.values())) >= CACHE_SECONDS:
            self._unknown.popitem(last=False)
        if len(self._unknown) + len(self._lookups) < MAX_UNKNOWN_IDENTITIES:
            return
        if self._refusal_logged_at is None or now - self._refusal_logged_at >= CACHE_SECONDS:
            self._refusal_logged_at = now
            log.error("channel_lookups_refused", limit=MAX_UNKNOWN_IDENTITIES, per_seconds=CACHE_SECONDS)
        raise ChannelRoutingUnavailableError("too many unknown channel identities")

    async def _look_up(self, identity: _Identity) -> ChannelRoute | Exception | None:
        """Fill the cache. An error is returned for every waiting message to raise, not raised here: asyncio
        prints the text of a task's error when nobody is left waiting for it."""
        started = self._clock()
        try:
            async with asyncio.timeout(QUERY_TIMEOUT_SECONDS):
                route = await self._store.find_route(*identity)
        except Exception as exc:
            log.error("channel_lookup_failed", channel=identity[0], **safe_exception_fields(exc))
            return exc
        finally:
            del self._lookups[identity]
        self._known.pop(identity, None)
        self._unknown.pop(identity, None)
        if route is None or route.tenant_status == "closed":
            self._unknown[identity] = started
            return None
        self._known[identity] = _Known(route, started)
        if len(self._known) > MAX_KNOWN_ROUTES:
            self._known.popitem(last=False)
        return route


class UnroutedWebhooks:
    """Records and counts messages for a channel identity without a route (P2-S03-AC2).

    `unrouted_messages` counts every message. The table gets one row per identity and 60 s, which is enough to
    find the misconfigured route. The alert counts the messages of this process.
    """

    def __init__(
        self,
        store: ChannelRouteStore,
        *,
        clock: Callable[[], float] = time.monotonic,
        counter: metrics.Counter | None = None,
    ) -> None:
        self._store = store
        self._clock = clock
        # Exported once an OpenTelemetry SDK is configured (P5-S01-T02); until then adding does nothing.
        self._counter = counter or metrics.get_meter(__name__).create_counter(
            "unrouted_messages",
            unit="{message}",
            description="Messages for a channel identity without a route",
        )
        self._recorded: OrderedDict[tuple[ChannelKind, str | None], float] = OrderedDict()  # oldest first
        self._inserts: dict[tuple[ChannelKind, str | None], asyncio.Task[bool]] = {}
        self._recent: deque[float] = deque(maxlen=ALERT_ABOVE + 1)
        self._alerted_at: float | None = None

    async def record(self, kind: ChannelKind, external_key: str, event_type: str | None) -> None:
        """Count the message and record its channel, our account's key and the event type: nothing else.

        Raises `ChannelRoutingUnavailableError` when the row could not be stored.
        """
        key = external_key if _RECORDABLE_KEY.fullmatch(external_key) else None
        if event_type is not None and not _RECORDABLE_EVENT_TYPE.fullmatch(event_type):
            event_type = None
        identity, now = (kind, key), self._clock()
        while self._recorded and now - next(iter(self._recorded.values())) >= CACHE_SECONDS:
            self._recorded.popitem(last=False)
        if identity not in self._recorded:
            insert = self._inserts.get(identity)
            if insert is None:
                insert = asyncio.create_task(
                    self._add_row(*identity, event_type), name="unrouted-webhook-insert"
                )
                self._inserts[identity] = insert
            if not await asyncio.shield(insert):  # messages that arrive meanwhile wait for the same row
                raise ChannelRoutingUnavailableError("the unrouted message could not be recorded")
        self._counter.add(1, {"channel": kind})
        self._alert_if_many(kind)

    async def _add_row(self, kind: ChannelKind, key: str | None, event_type: str | None) -> bool:
        """Whether the row is stored. A failure is logged and not raised, as in `ChannelRoutes._look_up`."""
        try:
            async with asyncio.timeout(QUERY_TIMEOUT_SECONDS):
                await self._store.add_unrouted(kind, key, event_type)
        except Exception as exc:
            log.error("unrouted_webhook_not_recorded", channel=kind, **safe_exception_fields(exc))
            return False
        finally:
            del self._inserts[(kind, key)]
        self._recorded[(kind, key)] = self._clock()
        return True

    def _alert_if_many(self, kind: ChannelKind) -> None:
        now = self._clock()
        self._recent.append(now)
        if len(self._recent) <= ALERT_ABOVE or now - self._recent[0] >= ALERT_WINDOW_SECONDS:
            return
        if self._alerted_at is not None and now - self._alerted_at < ALERT_WINDOW_SECONDS:
            return
        self._alerted_at = now
        # The line operators alert on. The account key is in platform.unrouted_webhooks, not here: it can be a
        # phone number.
        log.critical(
            "unrouted_messages_high",
            channel=kind,
            more_than=ALERT_ABOVE,
            window_seconds=ALERT_WINDOW_SECONDS,
        )


def routed_context(route: ChannelRoute) -> TenantContext:
    """The context an event for `route` is stored in: its tenant and branch, acting as the gateway."""
    # db_route keeps its default: every tenant is on the pooled cluster until P2-S11 adds others and maps
    # route.db_cluster_id to theirs.
    return TenantContext(
        tenant_id=route.tenant_id,
        branch_id=route.branch_id,
        actor=GATEWAY_ACTOR,
        source="webhook",
        request_id=request_id_var.get() or new_request_id(),
    )


class InboundChannels:
    """Opens the unit of work of one received event with the tenant of the channel that received it."""

    def __init__(self, routes: ChannelRoutes, unrouted: UnroutedWebhooks, sessions: SessionSource) -> None:
        self._routes = routes
        self._unrouted = unrouted
        self._sessions = sessions

    @asynccontextmanager
    async def unit_of_work(
        self, kind: ChannelKind, external_key: str, *, event_type: str | None
    ) -> AsyncIterator[UnitOfWork | None]:
        """The routed tenant's unit of work, or None when there is no route: the message is then recorded, the
        caller stores nothing and answers 200.

        Call it once per event, after the signature of the request has been verified. Everything the block
        raises, `ChannelRoutingUnavailableError` included, must end in an answer that is not 2xx.
        """
        ctx = await self.context(kind, external_key, event_type=event_type)
        if ctx is None:
            yield None
            return
        async with self.open(ctx) as uow:
            yield uow

    async def context(
        self, kind: ChannelKind, external_key: str, *, event_type: str | None
    ) -> TenantContext | None:
        """The routed tenant's context, or None when there is no route (recorded). For a caller that needs the
        tenant before its unit of work opens, such as for its encryption keys; then `open` it."""
        route = await self._routes.resolve_channel(kind, external_key)
        if route is None:
            await self._unrouted.record(kind, external_key, event_type)
            return None
        return routed_context(route)

    @asynccontextmanager
    async def open(self, ctx: TenantContext) -> AsyncIterator[UnitOfWork]:
        """The unit of work of a context from `context`, in its tenant scope."""
        with tenant_scope(ctx):
            async with UnitOfWork(self._sessions, ctx) as uow:
                yield uow
