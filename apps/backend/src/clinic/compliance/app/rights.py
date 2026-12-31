"""Data rights requests: intake, the 90-day clock and its reminders (E02-S04-T02; E02-S04-AC1 to AC3 and AC7;
backend LLD 7.3 compliance, data LLD 3.15).

A request is logged with its kind, channel and received time; the clock runs from the received time: the
answer is due in 90 days (DPDP Rules) and the hospital's own target is 30 days (Proposed). Whoever logs it
gets the reference number to give the person: the patient app and the chat show it to them directly.

A request stays `awaiting_verification`, and nothing is shared or changed, until the requester has passed an
OTP check (P8-S03). A request made in the patient app comes from a session that signed in with an OTP, so it
starts `verified`; desk, email and chat requests are verified later (E02-S04-T03). A chat request is logged in
the turn's own transaction (`log_in_chat`), its first event naming the conversation it came from.

Only the person may ask for their data's erasure or a copy of it (D-99, chosen by the user 1 Jan 2027): a
holder names a person for those kinds only through that person's own account (the `self` link), or through a
guardian link while the person is a child, under 18 by date of birth (DPDP Act s.2(f)); an unknown date of
birth refuses. Anyone else gets 409 `not_the_data_principal`. Correction, grievance, nomination and withdrawal
keep the linked-family rule. Nominees and court orders go to the DPO outside the app.

A request logged by staff or from the patient app carries an Idempotency-Key: a retried POST gets the request
the first one made, never a second request with a second clock.

Three timers are set with the request, in its transaction: at 20 days the DPO is reminded, at 60 and 80 days
the DPO and the chain admins are alerted. A timer finds a closed request and does nothing. The mail goes out
from the timer's transaction, so a retried timer can mail twice; a reminder twice beats a deadline missed.
"""

import secrets
from collections.abc import Callable, Mapping
from dataclasses import dataclass, replace
from datetime import datetime, timedelta
from typing import Final, Literal
from uuid import UUID, uuid7
from zoneinfo import ZoneInfo

import structlog
from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from clinic.compliance.app.privacy_mail import PrivacyMail
from clinic.compliance.infra.models import RightsRequest, RightsRequestEvent
from clinic.db.models import ClinicSettings, Patient
from clinic.identity.app.access import HOSPITAL, StaffPrincipal
from clinic.identity.domain.permissions import Permission
from clinic.patients.app.chain_record import DEFAULT_TIMEZONE, reaches_group
from clinic.patients.contracts import linked
from clinic.patients.infra.models import AccountHolder, FamilyLink
from clinic.services.availability import utc_now
from clinic.shared.api.idempotency import claim, complete
from clinic.shared.db.unit_of_work import SessionSource, UnitOfWork
from clinic.shared.errors import Conflict, NotFound
from clinic.shared.origin import Origin
from clinic.shared.ports import AuditEntry, AuditWriter
from clinic.shared.tenancy import current_tenant
from clinic.shared.timers import Timer, set_timer

log = structlog.get_logger(__name__)

type RightsKind = Literal["access", "correction", "erasure", "grievance", "nomination", "withdrawal"]
type StaffChannel = Literal["desk", "email", "phone", "post"]
type PatientChannel = Literal["web", "whatsapp", "telegram"]
type ChatChannel = Literal["whatsapp", "telegram"]

DUE: Final = timedelta(days=90)
PRINCIPAL_KINDS: Final = frozenset({"erasure", "access"})  # D-99
ADULT_AGE: Final = 18  # DPDP Act s.2(f): a child is under 18
NOT_THE_PRINCIPAL: Final = (
    "Only the person themselves, or a parent or guardian of a child under 18, can ask for this person's data "
    "to be erased or copied. Please ask them to make the request from their own account, or contact the "
    "hospital's Data Protection Officer."
)
TARGET: Final = timedelta(days=30)  # the hospital's internal target (E02-S04-AC3, Proposed)
TIMER_KIND: Final = "rights_request_deadline"  # revision 0004
CLOSED: Final = frozenset({"completed", "closed", "rejected"})
LOGGED: Final = "rights_request.logged"
REMINDED: Final = "rights_request.reminded"
REFERENCE_ALPHABET: Final = "0123456789ABCDEFGHJKMNPQRSTVWXYZ"  # Crockford base 32: no I, L, O or U
REFERENCE_LENGTH: Final = 10
MAX_EVENTS: Final = 200
HOLDER_LIST_MAX: Final = 50
SCOPE: Final = "POST /rights-requests"  # with the actor in front, so two people's keys never meet


@dataclass(frozen=True, slots=True)
class Reminder:
    day: int
    level: int
    chain_admins: bool


REMINDERS: Final = (Reminder(20, 1, False), Reminder(60, 2, True), Reminder(80, 3, True))


@dataclass(frozen=True, slots=True)
class RightsEventView:
    event: str
    actor: str
    note: str | None
    created_at: datetime


@dataclass(frozen=True, slots=True)
class LinkedHolder:
    """A family account linked to the request's person, for the DPO to name the requester among several."""

    account_holder_id: UUID
    name: str | None
    relationship: str


@dataclass(frozen=True, slots=True)
class RightsView:
    id: UUID
    reference: str
    kind: str
    channel: str
    status: str
    patient_id: UUID | None
    account_holder_id: UUID | None
    received_at: datetime
    due_at: datetime
    target_at: datetime
    escalation_level: int
    version: int
    events: tuple[RightsEventView, ...] = ()
    replayed: bool = False
    linked_holders: tuple[LinkedHolder, ...] = ()


@dataclass(frozen=True, slots=True)
class RightsPage:
    items: tuple[RightsView, ...]
    page: int
    page_size: int
    total: int
    server_time: datetime


def new_reference() -> str:
    return "RR-" + "".join(secrets.choice(REFERENCE_ALPHABET) for _ in range(REFERENCE_LENGTH))


def _view(
    row: RightsRequest, events: tuple[RightsEventView, ...] = (), *, replayed: bool = False
) -> RightsView:
    return RightsView(
        row.id, row.reference, row.kind, row.channel, row.status, row.patient_id, row.account_holder_id,
        row.received_at, row.due_at, row.target_at, row.escalation_level, row.version, events, replayed,
    )  # fmt: skip


class RightsRequests:
    def __init__(
        self, sessions: SessionSource, audit: AuditWriter, *, clock: Callable[[], datetime] = utc_now
    ) -> None:
        self._sessions = sessions
        self._audit = audit
        self._clock = clock

    async def log_by_staff(
        self,
        principal: StaffPrincipal,
        kind: RightsKind,
        channel: StaffChannel,
        person_id: UUID | None,
        origin: Origin,
        *,
        received_at: datetime | None = None,
        idempotency_key: str | None = None,
    ) -> RightsView:
        """A request received at the desk, by email, phone or post. `received_at` is when it arrived, never
        later than now: the clock runs from then."""
        reach = principal.access.authorize(Permission.RIGHTS_REQUESTS_CREATE)
        now = self._clock()
        actor = f"staff:{principal.user_id}"
        body = {"kind": kind, "channel": channel, "person_id": person_id, "received_at": received_at}
        async with UnitOfWork(self._sessions, current_tenant()) as uow:
            if (replayed := await _replay(uow, actor, idempotency_key, body)) is not None:
                return replayed
            if person_id is not None:
                person = await _person(uow.session, person_id)
                if not await reaches_group(
                    uow.session, reach, person.record_group, Permission.RIGHTS_REQUESTS_CREATE
                ):
                    raise NotFound()
            row = await self._open(
                uow, kind, channel, person_id, None, min(received_at or now, now), principal.user_id
            )
            await _completed(uow, actor, idempotency_key, row)
            self._audit_logged(uow.session, row, origin)
            return _view(row)

    async def log_by_holder(
        self,
        holder_id: UUID,
        kind: RightsKind,
        channel: PatientChannel,
        person_id: UUID | None,
        origin: Origin,
        *,
        signed_in_with_otp: bool,
        idempotency_key: str | None = None,
    ) -> RightsView:
        """A request from the account holder, about themselves or a person they are linked to."""
        actor = f"holder:{holder_id}"
        body = {"kind": kind, "channel": channel, "person_id": person_id}
        async with UnitOfWork(self._sessions, current_tenant()) as uow:
            if (replayed := await _replay(uow, actor, idempotency_key, body)) is not None:
                return replayed
            if person_id is not None and not await linked(uow.session, holder_id, person_id):
                raise NotFound()
            if kind in PRINCIPAL_KINDS and person_id is not None:
                await require_principal(uow.session, holder_id, person_id, self._clock())
            row = await self._open(uow, kind, channel, person_id, holder_id, self._clock(), None)
            if signed_in_with_otp:
                row.status, row.verified_at = "verified", row.received_at
                uow.session.add(_event(row.id, "verified", "patient_otp_session"))
            await _completed(uow, actor, idempotency_key, row)
            self._audit_logged(uow.session, row, origin)
            return _view(row)

    async def log_in_chat(
        self,
        uow: UnitOfWork,
        kind: RightsKind,
        channel: ChatChannel,
        holder_id: UUID | None,
        conversation_id: UUID,
    ) -> RightsView:
        """A request typed or tapped in a chat, in the turn's transaction (E02-S04-AC1). A chat proves no
        identity, so it waits for the OTP check (AC2); its first event names the conversation, so the DPO can
        find who asked even when no account holder is known for the contact."""
        row = await self._open(
            uow, kind, channel, None, holder_id, self._clock(), None, note=f"conversation:{conversation_id}"
        )
        self._audit_logged(uow.session, row, Origin(None, None))
        return _view(row)

    async def list(
        self, principal: StaffPrincipal, *, page: int, page_size: int, open_only: bool = False
    ) -> RightsPage:
        principal.access.authorize(Permission.RIGHTS_REQUESTS_MANAGE, HOSPITAL)
        async with UnitOfWork(self._sessions, current_tenant()) as uow:
            where = [RightsRequest.status.not_in(CLOSED)] if open_only else []
            total = await uow.session.scalar(select(func.count()).select_from(RightsRequest).where(*where))
            rows = await uow.session.scalars(
                select(RightsRequest)
                .where(*where)
                .order_by(RightsRequest.due_at, RightsRequest.id)
                .offset((page - 1) * page_size)
                .limit(page_size)
            )
            items = tuple(_view(row) for row in rows)
            return RightsPage(items, page, page_size, total or 0, self._clock())

    async def list_for_holder(self, holder_id: UUID) -> tuple[RightsView, ...]:
        """The holder's own requests, newest first, for the patient app's status page (E02-S04-AC1)."""
        async with UnitOfWork(self._sessions, current_tenant()) as uow:
            rows = await uow.session.scalars(
                select(RightsRequest)
                .where(RightsRequest.account_holder_id == holder_id)
                .order_by(RightsRequest.received_at.desc(), RightsRequest.id)
                .limit(HOLDER_LIST_MAX)
            )
            return tuple(_view(row) for row in rows)

    async def get(self, principal: StaffPrincipal, request_id: UUID) -> RightsView:
        principal.access.authorize(Permission.RIGHTS_REQUESTS_MANAGE, HOSPITAL)
        async with UnitOfWork(self._sessions, current_tenant()) as uow:
            row = await uow.session.get(RightsRequest, request_id)
            if row is None:  # another tenant's id is hidden by row-level security
                raise NotFound()
            events = await uow.session.scalars(
                select(RightsRequestEvent)
                .where(RightsRequestEvent.rights_request_id == request_id)
                .order_by(RightsRequestEvent.created_at, RightsRequestEvent.id)
                .limit(MAX_EVENTS)
            )
            history = tuple(RightsEventView(e.event, e.actor, e.note, e.created_at) for e in events)
            holders = await _linked_holders(uow.session, row) if row.account_holder_id is None else ()
            return replace(_view(row, history), linked_holders=holders)

    async def _open(
        self,
        uow: UnitOfWork,
        kind: RightsKind,
        channel: str,
        person_id: UUID | None,
        holder_id: UUID | None,
        received_at: datetime,
        staff_id: UUID | None,
        *,
        note: str | None = None,
    ) -> RightsRequest:
        row = RightsRequest(
            id=uuid7(),
            reference=new_reference(),
            kind=kind,
            patient_id=person_id,
            account_holder_id=holder_id,
            channel=channel,
            received_at=received_at,
            due_at=received_at + DUE,
            target_at=received_at + TARGET,
            status="awaiting_verification",
            created_by=staff_id,
        )
        uow.session.add(row)
        uow.session.add(_event(row.id, "logged", "staff" if staff_id else "account_holder", note))
        await uow.session.flush()
        for reminder in REMINDERS:
            await set_timer(
                uow,
                kind=TIMER_KIND,
                subject_type="rights_request",
                subject_id=row.id,
                due_at=received_at + timedelta(days=reminder.day),
                key=f"rights_request:{row.id}:{reminder.day}",
            )
        log.info(LOGGED, kind=kind, channel=channel)
        return row

    def _audit_logged(self, session: AsyncSession, row: RightsRequest, origin: Origin) -> None:
        self._audit.write(
            session,
            AuditEntry(
                LOGGED,
                "rights_requests",
                str(row.id),
                patient_id=row.patient_id,
                args={"kind": row.kind, "channel": row.channel, "status": row.status},
                ip=origin.ip,
                user_agent=origin.user_agent,
            ),
        )


class RightsDeadline:
    """The `rights_request_deadline` timer's work: remind the DPO at 20 days, alert the DPO and the chain
    admins at 60 and 80 (E02-S04-AC3)."""

    def __init__(self, mail: PrivacyMail, audit: AuditWriter) -> None:
        self._mail = mail
        self._audit = audit

    async def __call__(self, timer: Timer, uow: UnitOfWork) -> None:
        row = await uow.session.get(RightsRequest, timer.subject_id, with_for_update=True)
        if row is None or row.status in CLOSED:
            return
        day = round((timer.due_at - row.received_at) / timedelta(days=1))
        reminder = next((r for r in REMINDERS if r.day == day), None)
        if reminder is None or row.escalation_level >= reminder.level:
            return
        row.escalation_level = reminder.level
        uow.session.add(_event(row.id, f"reminded_day_{day}", "system"))
        self._audit.write(
            uow.session,
            AuditEntry(REMINDED, "rights_requests", str(row.id), args={"day": day, "level": reminder.level}),
        )
        notice = await self._mail.deadline(
            uow, row.reference, day, row.due_at, chain_admins=reminder.chain_admins
        )
        await self._mail.send(notice)
        log.warning(REMINDED, day=day, level=reminder.level, recipients=len(notice.recipients))


async def may_act_for(session: AsyncSession, holder_id: UUID, person_id: UUID, now: datetime) -> bool:
    """Whether the holder may ask for the person's erasure or a copy of their data (D-99): the person's own
    account, or a guardian while the person is under 18 on the hospital's calendar. Fails closed."""
    links = (
        await session.execute(
            select(FamilyLink.relationship, FamilyLink.is_guardian).where(
                FamilyLink.account_holder_id == holder_id,
                FamilyLink.patient_id == person_id,
                FamilyLink.status == "active",
            )
        )
    ).all()
    if any(relationship == "self" for relationship, _ in links):
        return True
    if not any(guardian for _, guardian in links):
        return False
    born = await session.scalar(select(Patient.date_of_birth).where(Patient.id == person_id))
    if born is None:
        return False
    zone = ZoneInfo(await session.scalar(select(ClinicSettings.timezone)) or DEFAULT_TIMEZONE)
    today = now.astimezone(zone).date()
    age = today.year - born.year - ((today.month, today.day) < (born.month, born.day))
    return age < ADULT_AGE


async def require_principal(session: AsyncSession, holder_id: UUID, person_id: UUID, now: datetime) -> None:
    if not await may_act_for(session, holder_id, person_id, now):
        log.info("rights_request_refused", reason="not_the_data_principal")
        raise Conflict(NOT_THE_PRINCIPAL, reason="not_the_data_principal")


async def _linked_holders(session: AsyncSession, row: RightsRequest) -> tuple[LinkedHolder, ...]:
    if row.patient_id is None:
        return ()
    found = await session.execute(
        select(FamilyLink.account_holder_id, AccountHolder.display_name, FamilyLink.relationship)
        .join(AccountHolder, AccountHolder.id == FamilyLink.account_holder_id)
        .where(
            FamilyLink.patient_id == row.patient_id,
            FamilyLink.status == "active",
            FamilyLink.created_at <= row.created_at,  # only who was family when the request was logged
        )
        .order_by(FamilyLink.created_at, FamilyLink.id)
        .limit(HOLDER_LIST_MAX)
    )
    return tuple(LinkedHolder(holder, name, relationship) for holder, name, relationship in found)


def _event(request_id: UUID, event: str, actor: str, note: str | None = None) -> RightsRequestEvent:
    return RightsRequestEvent(id=uuid7(), rights_request_id=request_id, event=event, actor=actor, note=note)


async def _replay(
    uow: UnitOfWork, actor: str, key: str | None, body: Mapping[str, object]
) -> RightsView | None:
    """The request a first POST with `key` made, or None when this is the first (backend LLD 6.6)."""
    if key is None:
        return None
    replay = await claim(uow.session, scope=f"{actor}:{SCOPE}", key=key, actor=actor, body=body)
    if replay is None or replay.resource_id is None:
        return None
    row = await uow.session.get(RightsRequest, replay.resource_id)
    if row is None:
        raise NotFound()
    return _view(row, replayed=True)


async def _completed(uow: UnitOfWork, actor: str, key: str | None, row: RightsRequest) -> None:
    if key is not None:
        await complete(
            uow.session,
            scope=f"{actor}:{SCOPE}",
            key=key,
            status=201,
            resource_type="rights_request",
            resource_id=row.id,
        )


async def _person(session: AsyncSession, person_id: UUID) -> Patient:
    person = await session.scalar(
        select(Patient).where(Patient.id == person_id, Patient.deleted_at.is_(None))
    )
    if person is None:
        raise NotFound()
    return person
