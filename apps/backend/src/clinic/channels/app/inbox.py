"""The staff inbox: handoffs waiting for a person, their transcripts, and claim, reply and release
(E10-S07-T02, T03; E03-S05-T03; backend LLD 7.3).

- `items`: open and claimed handoff tickets, oldest first, with channel, the person's name, reason, SLA due
  time and whether it is breached; filters by channel, status, assignee and branch. The page carries the
  server's time, so the screen's timers never trust the device clock (E10-S07-T04).
- `signature`: a short fingerprint of the waiting tickets the caller can see, which the event stream polls
  (`GET /events?topics=inbox`) to tell the screen to read the inbox again.
- `transcript`: the last 20 messages of a conversation, decrypted for this request only.
- `claim`: first claim wins (409 CONVERSATION_CLAIMED otherwise); the assistant stops replying in the chat
  (`ai_active = false`) until release (E03-S05-AC3).
- `reply`: only the staff member who claimed the chat, through the chat's own channel, prefixed with their
  first name (CTL-37: the reply goes to the conversation's own sender and nobody else).
- `release`: the assistant takes over again, and a trusted code note in the thread tells it that staff
  handled the previous part.
- `open_handoff`: a handoff with its SLA timer (default 15 minutes, Proposed in E10-S07), emitted as
  `handoff.requested`; `HandoffSla` is the timer's work, which the worker runs (clinic.entrypoints.jobs).

Every read and write is filtered to the branches the permission reaches (CTL-16); another tenant's or branch's
conversation is 404 with `security.cross_tenant_denied` logged. Claims, replies and releases are audited with
ids only, never the text (CTL-57).
"""

import json
import uuid
from collections.abc import Callable
from dataclasses import dataclass, field
from datetime import datetime, timedelta
from typing import Any, Final, Literal

import structlog
from opentelemetry import metrics
from sqlalchemy import func, select, update
from sqlalchemy.dialects.postgresql import insert

from clinic.assistant.app.drafts import settle_draft
from clinic.channels.app.branch_routing import central_queue_id
from clinic.channels.app.conversations import BODY
from clinic.channels.app.outbound import Outbound
from clinic.channels.domain.errors import ConversationClaimed, ConversationNotClaimed
from clinic.channels.infra.models import Conversation, Message
from clinic.db.models import HandoffTicket, Patient, StaffUser
from clinic.identity.app.access import Place, StaffPrincipal
from clinic.identity.domain.permissions import Permission
from clinic.identity.infra.scoping import within
from clinic.patients.infra.models import AccountHolder
from clinic.services.availability import utc_now
from clinic.shared.api.idempotency import claim, complete
from clinic.shared.api.pagination import CursorPage, Cursors
from clinic.shared.crypto import Crypto
from clinic.shared.db.unit_of_work import SessionSource, UnitOfWork
from clinic.shared.errors import NotFound
from clinic.shared.events import HANDOFF_REQUESTED
from clinic.shared.origin import Origin
from clinic.shared.outbox import DomainEvent
from clinic.shared.ports import AuditEntry, AuditWriter
from clinic.shared.tenancy import current_tenant
from clinic.shared.timers import Timer, cancel_timer, set_timer

log = structlog.get_logger(__name__)

TRANSCRIPT_SIZE: Final = 20
DEFAULT_SLA: Final = timedelta(minutes=15)  # Proposed (E10-S07)
STAFF_HANDLED_NOTE: Final = "staff_handled_previous_part"
OPEN: Final = ("open", "claimed")

type StatusFilter = Literal["open", "claimed", "waiting"]


@dataclass(frozen=True, slots=True)
class InboxFilters:
    channel: str | None = None
    status: StatusFilter = "waiting"
    mine: bool = False
    branch_id: uuid.UUID | None = None


@dataclass(frozen=True, slots=True)
class InboxItem:
    ticket_id: uuid.UUID
    conversation_id: uuid.UUID | None
    channel: str | None
    person_name: str | None = field(repr=False)
    account_holder_id: uuid.UUID | None
    branch_id: uuid.UUID | None
    reason: str
    status: str
    priority: str
    assigned_staff_user_id: uuid.UUID | None
    assigned_to_me: bool
    created_at: datetime
    sla_due_at: datetime | None
    breached: bool


@dataclass(frozen=True, slots=True)
class InboxPage:
    page: CursorPage[InboxItem]
    server_time: datetime


@dataclass(frozen=True, slots=True)
class TranscriptLine:
    id: uuid.UUID
    direction: str
    sender_kind: str
    kind: str
    text: str | None = field(repr=False)
    status: str
    created_at: datetime


@dataclass(frozen=True, slots=True)
class ConversationView:
    id: uuid.UUID
    channel: str
    status: str
    ai_active: bool
    branch_id: uuid.UUID | None
    person_name: str | None = field(repr=False)
    assigned_staff_user_id: uuid.UUID | None
    assigned_to_me: bool
    reply_window_ends_at: datetime | None
    messages: list[TranscriptLine]
    server_time: datetime


class Inbox:
    def __init__(
        self,
        sessions: SessionSource,
        crypto: Crypto,
        outbound: Outbound,
        audit: AuditWriter,
        cursor_secret: bytes,
        *,
        clock: Callable[[], datetime] = utc_now,
        security_log: Callable[..., Any] | None = None,
    ) -> None:
        self._sessions = sessions
        self._crypto = crypto
        self._outbound = outbound
        self._audit = audit
        self._cursors = Cursors(cursor_secret, "inbox")
        self._clock = clock
        self._security_log = security_log or log.warning

    # --- reads ---

    async def items(
        self, principal: StaffPrincipal, filters: InboxFilters, *, limit: int, cursor: str | None
    ) -> InboxPage:
        reach = principal.access.authorize(Permission.CONVERSATIONS_READ)
        now = self._clock()
        query = (
            select(HandoffTicket, Conversation.channel, Conversation.account_holder_id, Patient.full_name)
            .outerjoin(Conversation, Conversation.id == HandoffTicket.conversation_id)
            .outerjoin(Patient, Patient.id == HandoffTicket.patient_id)
            .where(within(reach, branch=HandoffTicket.branch_id, department=None))
        )
        statuses = OPEN if filters.status == "waiting" else (filters.status,)
        query = query.where(HandoffTicket.status.in_(statuses))
        if filters.channel is not None:
            query = query.where(Conversation.channel == filters.channel)
        if filters.mine:
            query = query.where(HandoffTicket.assigned_staff_user_id == principal.user_id)
        if filters.branch_id is not None:
            query = query.where(HandoffTicket.branch_id == filters.branch_id)
        if cursor is not None:
            query = query.where(HandoffTicket.id > self._cursors.decode(cursor))
        async with UnitOfWork(self._sessions, current_tenant()) as uow:
            rows = (await uow.session.execute(query.order_by(HandoffTicket.id).limit(limit + 1))).all()
            holders = {row.account_holder_id for row in rows if row.account_holder_id is not None}
            names = await _holder_names(uow, holders)
        items = [
            InboxItem(
                ticket_id=row.HandoffTicket.id,
                conversation_id=row.HandoffTicket.conversation_id,
                channel=row.channel,
                person_name=row.full_name or names.get(row.account_holder_id),
                account_holder_id=row.account_holder_id,
                branch_id=row.HandoffTicket.branch_id,
                reason=row.HandoffTicket.reason,
                status=row.HandoffTicket.status,
                priority=row.HandoffTicket.priority,
                assigned_staff_user_id=row.HandoffTicket.assigned_staff_user_id,
                assigned_to_me=row.HandoffTicket.assigned_staff_user_id == principal.user_id,
                created_at=row.HandoffTicket.created_at,
                sla_due_at=row.HandoffTicket.sla_due_at,
                breached=row.HandoffTicket.sla_breached_at is not None
                or (row.HandoffTicket.sla_due_at is not None and row.HandoffTicket.sla_due_at <= now),
            )
            for row in rows
        ]
        page = self._cursors.page(items, limit, [item.ticket_id for item in items])
        return InboxPage(page, now)

    async def signature(self, principal: StaffPrincipal) -> str:
        """Changes whenever a ticket the caller can see opens, is claimed, released, closed or breaches. One
        aggregate over the open tickets of the caller's branches (ix_handoff_tickets_branch)."""
        reach = principal.access.authorize(Permission.CONVERSATIONS_READ)
        async with UnitOfWork(self._sessions, current_tenant()) as uow:
            row = (
                await uow.session.execute(
                    select(
                        func.count(),
                        func.count(HandoffTicket.assigned_staff_user_id),
                        func.count(HandoffTicket.sla_breached_at),
                        func.max(HandoffTicket.created_at),
                        func.max(HandoffTicket.claimed_at),
                    ).where(
                        HandoffTicket.status.in_(OPEN),
                        within(reach, branch=HandoffTicket.branch_id, department=None),
                    )
                )
            ).one()
        return ":".join("-" if value is None else str(value) for value in row)

    async def conversation(
        self, principal: StaffPrincipal, conversation_id: uuid.UUID, origin: Origin
    ) -> ConversationView:
        ctx = current_tenant()
        keys = await self._crypto.keys(ctx)
        async with UnitOfWork(self._sessions, ctx) as uow:
            row = await self._find(uow, principal, conversation_id, origin, Permission.CONVERSATIONS_READ)
            messages = (
                await uow.session.scalars(
                    select(Message)
                    .where(Message.conversation_id == row.id)
                    .order_by(Message.created_at.desc(), Message.id.desc())
                    .limit(TRANSCRIPT_SIZE)
                )
            ).all()
            names = await _holder_names(uow, {row.account_holder_id} if row.account_holder_id else set())
        lines = [
            TranscriptLine(
                id=message.id,
                direction=message.direction,
                sender_kind=message.sender_kind,
                kind=message.kind,
                text=_text(keys.open_text(BODY, message.id, message.body_ct)) if message.body_ct else None,
                status=message.status,
                created_at=message.created_at,
            )
            for message in reversed(messages)
        ]
        return ConversationView(
            id=row.id,
            channel=row.channel,
            status=row.status,
            ai_active=row.ai_active,
            branch_id=row.branch_id,
            person_name=names.get(row.account_holder_id),
            assigned_staff_user_id=row.assigned_staff_user_id,
            assigned_to_me=row.assigned_staff_user_id == principal.user_id,
            reply_window_ends_at=row.service_window_ends_at if row.channel == "whatsapp" else None,
            messages=lines,
            server_time=self._clock(),
        )

    # --- writes ---

    async def claim(self, principal: StaffPrincipal, conversation_id: uuid.UUID, origin: Origin) -> None:
        async with UnitOfWork(self._sessions, current_tenant()) as uow:
            row = await self._find(
                uow, principal, conversation_id, origin, Permission.CONVERSATIONS_REPLY, lock=True
            )
            if row.assigned_staff_user_id == principal.user_id:
                return
            if row.assigned_staff_user_id is not None:
                raise ConversationClaimed("Another staff member is already handling this chat.")
            now = self._clock()
            row.assigned_staff_user_id, row.ai_active, row.status = principal.user_id, False, "handed_off"
            tickets = (
                await uow.session.scalars(
                    select(HandoffTicket)
                    .where(HandoffTicket.conversation_id == row.id, HandoffTicket.status.in_(OPEN))
                    .with_for_update()
                )
            ).all()
            for ticket in tickets:
                ticket.status, ticket.claimed_at = "claimed", now
                ticket.assigned_staff_user_id = principal.user_id
                await cancel_timer(uow, _sla_key(ticket.id))
            self._record(uow, origin, "handoff.claimed", row, tickets=len(tickets))

    async def reply(
        self,
        principal: StaffPrincipal,
        conversation_id: uuid.UUID,
        text: str,
        origin: Origin,
        *,
        idempotency_key: str,
        draft_id: uuid.UUID | None = None,
    ) -> uuid.UUID:
        """Queue a staff reply. With `draft_id` the reply was written from that AI draft (E10-S09-AC3): the
        draft becomes `sent` or `edited_and_sent`. The draft never sends itself: this is the only path."""
        actor = f"staff:{principal.user_id}"
        scope = f"{actor}:POST /conversations/messages"
        body = {"conversation_id": str(conversation_id), "text": text}  # stored as a hash only
        if draft_id is not None:
            body["draft_id"] = str(draft_id)
        async with UnitOfWork(self._sessions, current_tenant()) as uow:
            row = await self._find(
                uow, principal, conversation_id, origin, Permission.CONVERSATIONS_REPLY, lock=True
            )
            replay = await claim(uow.session, scope=scope, key=idempotency_key, actor=actor, body=body)
            if replay is not None and replay.resource_id is not None:
                return replay.resource_id
            if row.assigned_staff_user_id != principal.user_id:
                raise ConversationNotClaimed("Claim this chat before replying.")
            first_name = (principal.display_name or "Staff").split()[0]
            message_id = await self._outbound.reply(
                uow, row.id, f"{first_name}: {text}", sender_kind="staff", staff_user_id=principal.user_id
            )
            drafted: dict[str, str] = {}
            if draft_id is not None:
                drafted["draft"] = await settle_draft(
                    uow,
                    self._crypto,
                    draft_id=draft_id,
                    conversation_id=row.id,
                    sent_text=text,
                    message_id=message_id,
                    staff_user_id=principal.user_id,
                    now=self._clock(),
                )
            self._record(
                uow, origin, "conversation.staff_replied", row, message_id=str(message_id), **drafted
            )
            await complete(
                uow.session,
                scope=scope,
                key=idempotency_key,
                status=202,
                resource_type="message",
                resource_id=message_id,
            )
            return message_id

    async def release(self, principal: StaffPrincipal, conversation_id: uuid.UUID, origin: Origin) -> None:
        ctx = current_tenant()
        keys = await self._crypto.keys(ctx)
        async with UnitOfWork(self._sessions, ctx) as uow:
            row = await self._find(
                uow, principal, conversation_id, origin, Permission.CONVERSATIONS_REPLY, lock=True
            )
            supervisor = principal.access.reaches(Permission.CONVERSATIONS_ASSIGN, Place(row.branch_id))
            if row.assigned_staff_user_id != principal.user_id and not supervisor:
                raise ConversationNotClaimed("Only the staff member handling this chat can hand it back.")
            now = self._clock()
            row.assigned_staff_user_id, row.ai_active, row.status = None, True, "open"
            await uow.session.execute(
                update(HandoffTicket)
                .where(HandoffTicket.conversation_id == row.id, HandoffTicket.status.in_(OPEN))
                .values(status="resolved", resolved_by=principal.user_id, resolved_at=now)
            )
            note_id = uuid.uuid7()
            sealed = keys.seal(BODY, note_id, json.dumps({"note": STAFF_HANDLED_NOTE}))
            await uow.session.execute(
                insert(Message).values(
                    id=note_id,
                    conversation_id=row.id,
                    direction="inbound",
                    sender_kind="system",
                    kind="system_note",
                    body_ct=sealed.ciphertext,
                    enc_key_version=sealed.key_version,
                    status="received",
                    body_purge_after=now + timedelta(days=365),
                )
            )
            self._record(uow, origin, "handoff.closed", row)

    # --- handoffs ---

    async def open_handoff(
        self,
        uow: UnitOfWork,
        conversation_id: uuid.UUID,
        reason: str,
        *,
        patient_id: uuid.UUID | None = None,
        sla: timedelta = DEFAULT_SLA,
    ) -> uuid.UUID:
        """A ticket for staff and the AI paused in the chat (E03-S05-AC1), unless one is open already."""
        return await open_handoff(
            uow, self._audit, conversation_id, reason, now=self._clock(), patient_id=patient_id, sla=sla
        )

    # --- helpers ---

    async def _find(
        self,
        uow: UnitOfWork,
        principal: StaffPrincipal,
        conversation_id: uuid.UUID,
        origin: Origin,
        permission: Permission,
        *,
        lock: bool = False,
    ) -> Conversation:
        reach = principal.access.authorize(permission)
        query = select(Conversation).where(
            Conversation.id == conversation_id, within(reach, branch=Conversation.branch_id, department=None)
        )
        row = await uow.session.scalar(query.with_for_update() if lock else query)
        if row is None:
            self._security_log(
                "security.cross_tenant_denied",
                entity="conversation",
                actor=str(principal.user_id),
                client_ip=origin.ip,
            )
            raise NotFound()
        return row

    def _record(
        self, uow: UnitOfWork, origin: Origin, action: str, row: Conversation, **args: object
    ) -> None:
        self._audit.write(
            uow.session,
            AuditEntry(
                action=action,
                entity_type="conversation",
                entity_id=str(row.id),
                branch_id=row.branch_id,
                args={"channel": row.channel, **args},
                ip=origin.ip,
                user_agent=origin.user_agent,
            ),
        )


class HandoffSla:
    """The `handoff_sla` timer: nobody claimed the handoff in time (E10-S07-AC3). The ticket is marked
    breached, which the inbox shows, and counted for the alarm."""

    def __init__(self, *, clock: Callable[[], datetime] = utc_now) -> None:
        self._clock = clock
        self._breaches = metrics.get_meter(__name__).create_counter(
            "handoff_sla_breaches", description="Handoffs nobody claimed within their SLA"
        )

    async def __call__(self, timer: Timer, uow: UnitOfWork) -> None:
        ticket = await uow.session.get(HandoffTicket, timer.subject_id, with_for_update=True)
        if ticket is None or ticket.status != "open" or ticket.sla_breached_at is not None:
            return
        ticket.sla_breached_at = self._clock()
        self._breaches.add(1)
        log.warning("handoff_sla_breached", ticket_id=str(ticket.id), reason=ticket.reason)


def _sla_key(ticket_id: uuid.UUID) -> str:
    return f"handoff_sla:{ticket_id}"


def _text(body: str) -> str | None:
    content = json.loads(body)
    if not isinstance(content, dict):
        return None
    value = content.get("text") or content.get("action")
    if value is None and content.get("note") == STAFF_HANDLED_NOTE:
        return "Staff handled this part of the chat."
    return str(value) if value is not None else None


async def _holder_names(uow: UnitOfWork, ids: set[uuid.UUID]) -> dict[uuid.UUID | None, str | None]:
    if not ids:
        return {}
    rows = await uow.session.execute(
        select(AccountHolder.id, AccountHolder.display_name).where(AccountHolder.id.in_(ids))
    )
    return {row.id: row.display_name for row in rows}


async def staff_first_names(uow: UnitOfWork, ids: set[uuid.UUID]) -> dict[uuid.UUID, str]:
    if not ids:
        return {}
    rows = await uow.session.execute(
        select(StaffUser.id, StaffUser.display_name).where(StaffUser.id.in_(ids))
    )
    return {row.id: (row.display_name or "Staff").split()[0] for row in rows}


async def open_handoff(
    uow: UnitOfWork,
    audit: AuditWriter,
    conversation_id: uuid.UUID,
    reason: str,
    *,
    now: datetime,
    patient_id: uuid.UUID | None = None,
    sla: timedelta = DEFAULT_SLA,
) -> uuid.UUID:
    """A ticket for staff and the AI paused in the chat (E03-S05-AC1), unless one is open already. The staff
    inbox and the assistant's handoff (E10-S02, E10-S07) both open tickets here."""
    session = uow.session
    found = await session.scalar(
        select(HandoffTicket.id).where(
            HandoffTicket.conversation_id == conversation_id, HandoffTicket.status.in_(OPEN)
        )
    )
    if found is not None:
        return found
    conversation = await session.get(Conversation, conversation_id, with_for_update=True)
    if conversation is None:
        raise LookupError("no such conversation")
    ticket_id = uuid.uuid7()
    session.add(
        HandoffTicket(
            id=ticket_id,
            patient_id=patient_id or conversation.patient_id,
            conversation_id=conversation_id,
            branch_id=conversation.branch_id,
            # No branch chosen yet: the tenant's central queue (E01-S06-AC2).
            work_queue_id=None if conversation.branch_id else await central_queue_id(session),
            reason=reason,
            sla_due_at=now + sla,
        )
    )
    conversation.ai_active = False
    await session.flush()
    await set_timer(
        uow,
        kind="handoff_sla",
        subject_type="handoff_ticket",
        subject_id=ticket_id,
        due_at=now + sla,
        key=_sla_key(ticket_id),
        branch_id=conversation.branch_id,
    )
    uow.outbox.add(
        DomainEvent.of(
            HANDOFF_REQUESTED,
            ticket_id,
            {"conversation_id": conversation_id, "reason": reason, "priority": "normal"},
        )
    )
    audit.write(
        session,
        AuditEntry(
            action="handoff.opened",
            entity_type="handoff_ticket",
            entity_id=str(ticket_id),
            branch_id=conversation.branch_id,
            args={"conversation_id": str(conversation_id), "reason": reason},
        ),
    )
    log.info("handoff_opened", ticket_id=str(ticket_id), reason=reason)
    return ticket_id
