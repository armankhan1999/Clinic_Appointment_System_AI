"""The doctor's desk (E13-S02; backend LLD 7.3 call-next, start and status rows).

Call next takes the first waiting token in the branch's call order and marks it Called. Start records when the
visit begins, and the signed-in doctor's roster role decides what it means: a consultant's first Start sets
`consultant_started_at`, which stops the KPI 22 clock; a resident's or junior doctor's sets
`pre_assessment_at` only. A start already received from the HIS is kept, and a later tap never overwrites it
(AC4). A first skip puts the token on the recall list; a second skip, or Left, marks it left without being
seen, a KPI 22 exclusion (AC3). Every write locks the token rows it changes. Repeating an action on a token
already in its result state changes nothing. Tokens outside the caller's branch or department are 404 (AC6).
Audit rows hold ids only.
"""

import uuid
from collections.abc import Callable
from dataclasses import dataclass
from datetime import date, datetime, timedelta
from typing import Final, Literal
from uuid import UUID

import structlog
from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from clinic.db.models import Appointment, Doctor, StaffUser
from clinic.identity.app.access import Place, Reach, StaffPrincipal
from clinic.identity.app.staff_auth import Client
from clinic.identity.domain.permissions import Permission
from clinic.identity.infra.scoping import within
from clinic.org.infra.models import DoctorBranch, DoctorDepartment
from clinic.platform.app.entitlements import Entitlements
from clinic.platform.domain.settings import QUEUE
from clinic.scheduling.app.queue import KINDS, TokenView, paused_until, token_view
from clinic.scheduling.domain.queue import Waiting, next_up
from clinic.scheduling.infra.models import DoctorDelay, QueueEvent, QueueToken
from clinic.services.clinic_settings import ClinicSettingsService
from clinic.shared.api.idempotency import claim, complete
from clinic.shared.db.unit_of_work import SessionSource, UnitOfWork
from clinic.shared.errors import Conflict, Forbidden, NotFound, ProblemError
from clinic.shared.ports import AuditEntry, AuditWriter
from clinic.shared.tenancy import current_tenant

log = structlog.get_logger(__name__)

type DeskAction = Literal["skip", "recall", "done", "left"]

CALL_NEXT: Final = "queue.call_next"
CALL_NEXT_SCOPE: Final = CALL_NEXT  # the Idempotency-Key scope of a call-next tap
START: Final = "queue.start"
PAUSE: Final = "queue.pause"
RESUME: Final = "queue.resume"
PAUSE_SCOPE: Final = PAUSE  # the Idempotency-Key scope of a pause
ALREADY_PAUSED: Final = "already_paused"
STATUS: Final = "queue.status"
LEFT: Final = "left_without_being_seen"


class QueuePaused(ProblemError):  # noqa: N818  # name fixed by backend LLD 11.1
    """The doctor's queue is paused for a break, so nobody is called until it resumes."""

    code = "QUEUE_PAUSED"
    status = 409
    title = "Queue paused"


async def his_consult_started(session: AsyncSession, appointment_id: UUID, started_at: datetime) -> bool:
    """The HIS says the consultant started this visit (E13-S02-AC4), in the caller's transaction. Stored only
    when no consultant start exists; whether it was stored."""
    token = await session.scalar(
        select(QueueToken).where(QueueToken.appointment_id == appointment_id).with_for_update()
    )
    if token is None or token.consultant_started_at is not None:
        return False
    token.consultant_started_at = started_at
    token.consultant_started_source = "his"
    token.started_by_role = "consultant"
    if token.status in ("waiting", "called"):
        token.status = "in_consultation"
    session.add(QueueEvent(queue_token_id=token.id, event="started", actor="his", new_value=started_at))
    return True


@dataclass(frozen=True, slots=True)
class PauseView:
    """A doctor's queue at a branch: paused until a time, or running (None)."""

    doctor_id: UUID
    branch_id: UUID
    pause_id: UUID | None
    paused_until: datetime | None


class DoctorDesk:
    def __init__(
        self,
        sessions: SessionSource,
        settings: ClinicSettingsService,
        audit: AuditWriter,
        *,
        entitlements: Entitlements,
        clock: Callable[[], datetime],
    ) -> None:
        self._sessions = sessions
        self._settings = settings
        self._audit = audit
        self._entitlements = entitlements
        self._clock = clock

    async def call_next(
        self, principal: StaffPrincipal, doctor_id: UUID, branch_id: UUID, client: Client, *, key: str
    ) -> TokenView:
        """One call per Idempotency-Key: a retried tap answers the token the first one called."""
        principal.access.authorize(Permission.QUEUE_OPERATE)  # the branch is checked below
        await self._entitlements.require(QUEUE)
        async with UnitOfWork(self._sessions, current_tenant()) as uow:
            session = uow.session
            department_id = await session.scalar(
                select(DoctorDepartment.department_id).where(
                    DoctorDepartment.doctor_id == doctor_id, DoctorDepartment.is_primary
                )
            )
            reach = principal.access.authorize(Permission.QUEUE_OPERATE, Place(branch_id, department_id))
            works_here = (
                await session.execute(
                    select(DoctorBranch.doctor_id, DoctorBranch.room).where(
                        DoctorBranch.doctor_id == doctor_id,
                        DoctorBranch.branch_id == branch_id,
                        DoctorBranch.status == "active",
                    )
                )
            ).first()
            if works_here is None:
                raise NotFound("Doctor not found.")
            body = {"doctor_id": doctor_id, "branch_id": branch_id}
            actor = str(principal.user_id)
            replay = await claim(session, scope=CALL_NEXT_SCOPE, key=key, actor=actor, body=body)
            if replay is not None and replay.resource_id is not None:
                return token_view(await self._token(session, replay.resource_id, reach))
            branch = await self._settings.get(branch_id)
            now = self._clock()
            day = now.astimezone(branch.tz).date()
            if await self._paused(session, doctor_id, branch_id, day, now):
                raise QueuePaused("The doctor's queue is paused. Resume it to call the next patient.")
            rows = (
                await session.execute(
                    select(QueueToken, Appointment.start_time)
                    .outerjoin(Appointment, Appointment.id == QueueToken.appointment_id)
                    .where(
                        QueueToken.doctor_id == doctor_id,
                        QueueToken.branch_id == branch_id,
                        QueueToken.service_date == day,
                        QueueToken.status == "waiting",
                        within(reach, branch=QueueToken.branch_id, department=QueueToken.department_id),
                    )
                    .with_for_update(of=QueueToken)
                )
            ).all()
            called = (
                await session.scalars(
                    select(QueueToken.kind)
                    .where(
                        QueueToken.doctor_id == doctor_id,
                        QueueToken.service_date == day,
                        QueueToken.called_at.is_not(None),
                    )
                    .order_by(QueueToken.called_at.desc())
                    .limit(branch.interleave_ratio + 1)
                )
            ).all()
            since = next((i for i, kind in enumerate(called) if kind == "walk_in"), len(called))
            chosen = next_up(
                [
                    Waiting(
                        token.id,
                        KINDS[token.kind],
                        token.sequence_no,
                        token.arrived_opd_at,
                        booked,
                        token.prioritised_at,
                    )
                    for token, booked in rows
                ],
                ratio=branch.interleave_ratio,
                booked_since_walk_in=since,
            )
            if chosen is None:
                raise Conflict("Nobody is waiting for this doctor.", reason="queue_empty")
            token = next(token for token, _ in rows if token.id == chosen.token_id)
            token.status = "called"
            token.called_at = now
            token.updated_by = principal.user_id
            # The doctor's room here and department, for the waiting-hall screens (D-96); a transfer's
            # room wins, and a token without a department would be left off the screens.
            token.room = token.room or works_here.room
            token.department_id = token.department_id or department_id
            session.add(QueueEvent(queue_token_id=token.id, event="called", actor=str(principal.user_id)))
            await session.flush()
            await complete(
                session, scope=CALL_NEXT_SCOPE, key=key, status=200, resource_type="queue_token",
                resource_id=token.id,
            )  # fmt: skip
            view = token_view(token)
            self._write(session, CALL_NEXT, view, client, {})
            return view

    async def start(self, principal: StaffPrincipal, token_id: UUID, client: Client) -> TokenView:
        reach = principal.access.authorize(Permission.QUEUE_OPERATE)
        await self._entitlements.require(QUEUE)
        async with UnitOfWork(self._sessions, current_tenant()) as uow:
            session = uow.session
            token = await self._token(session, token_id, reach)
            if token.status not in ("called", "in_consultation"):
                raise Conflict("Call the patient before starting.", reason="not_called")
            role = await session.scalar(
                select(Doctor.roster_role)
                .join(StaffUser, StaffUser.doctor_id == Doctor.id)
                .where(StaffUser.id == principal.user_id)
            )
            if role is None:
                raise Forbidden("Only a doctor on the roster can start a consultation.")
            now = self._clock()
            actor = str(principal.user_id)
            if role == "consultant":
                if token.consultant_started_at is None:
                    token.consultant_started_at = now
                    token.consultant_started_source = "doctor_tap"
                    token.started_by_role = "consultant"
                    session.add(
                        QueueEvent(queue_token_id=token.id, event="started", actor=actor, new_value=now)
                    )
            elif token.pre_assessment_at is None:
                token.pre_assessment_at = now
                session.add(
                    QueueEvent(queue_token_id=token.id, event="pre_assessment", actor=actor, new_value=now)
                )
            token.status = "in_consultation"
            token.updated_by = principal.user_id
            await session.flush()
            view = token_view(token)
            self._write(session, START, view, client, {"roster_role": role})
            return view

    async def set_status(
        self, principal: StaffPrincipal, token_id: UUID, action: DeskAction, client: Client
    ) -> TokenView:
        reach = principal.access.authorize(Permission.QUEUE_OPERATE)
        await self._entitlements.require(QUEUE)
        async with UnitOfWork(self._sessions, current_tenant()) as uow:
            session = uow.session
            token = await self._token(session, token_id, reach)
            now = self._clock()
            actor = str(principal.user_id)
            before = token.status
            if action == "skip" and token.status == "called":
                skipped_before = await session.scalar(
                    select(func.count())
                    .select_from(QueueEvent)
                    .where(QueueEvent.queue_token_id == token.id, QueueEvent.event == "skipped")
                )
                token.status = "no_show" if skipped_before else "skipped"
                reason = LEFT if skipped_before else None
                session.add(QueueEvent(queue_token_id=token.id, event="skipped", actor=actor, reason=reason))
            elif action == "recall" and token.status == "skipped":
                token.status = "called"
                token.called_at = now
                session.add(QueueEvent(queue_token_id=token.id, event="recalled", actor=actor))
            elif action == "done" and token.status == "in_consultation":
                token.status = "completed"
                token.completed_at = now
                session.add(
                    QueueEvent(queue_token_id=token.id, event="completed", actor=actor, new_value=now)
                )
            elif action == "left" and token.status in ("waiting", "called", "skipped"):
                token.status = "no_show"
                session.add(QueueEvent(queue_token_id=token.id, event="skipped", actor=actor, reason=LEFT))
            elif token.status != _RESULT[action] and not (action == "skip" and token.status == "no_show"):
                raise Conflict(
                    f"A {token.status.replace('_', ' ')} token cannot be marked {action}.", reason=action
                )
            if token.status != before:
                token.updated_by = principal.user_id
                await session.flush()
                self._write(session, STATUS, token_view(token), client, {"action": action, "from": before})
            return token_view(token)

    async def _token(self, session: AsyncSession, token_id: UUID, reach: Reach) -> QueueToken:
        token = await session.scalar(
            select(QueueToken)
            .where(
                QueueToken.id == token_id,
                within(reach, branch=QueueToken.branch_id, department=QueueToken.department_id),
            )
            .with_for_update()
        )
        if token is None:
            raise NotFound("Token not found.")
        return token

    async def _paused(
        self, session: AsyncSession, doctor_id: UUID, branch_id: UUID, day: date, now: datetime
    ) -> bool:
        return await paused_until(session, doctor_id, branch_id, day, now) is not None

    async def pause(
        self,
        principal: StaffPrincipal,
        doctor_id: UUID,
        branch_id: UUID,
        minutes: int,
        client: Client,
        *,
        key: str,
    ) -> PauseView:
        """A break of `minutes` (E13-S03-AC3): Call next is 409 QUEUE_PAUSED until it ends or is resumed. One
        open break per doctor and branch; a retry with the same key answers the first pause."""
        principal.access.authorize(Permission.QUEUE_OPERATE)  # the branch is checked below
        await self._entitlements.require(QUEUE)
        async with UnitOfWork(self._sessions, current_tenant()) as uow:
            session = uow.session
            await self._desk_of(session, principal, doctor_id, branch_id)
            body = {"doctor_id": doctor_id, "branch_id": branch_id, "minutes": minutes}
            actor = str(principal.user_id)
            replay = await claim(session, scope=PAUSE_SCOPE, key=key, actor=actor, body=body)
            if replay is not None and replay.resource_id is not None:
                kept = await session.get_one(DoctorDelay, replay.resource_id)
                return _pause_view(kept)
            branch = await self._settings.get(branch_id)
            now = self._clock()
            day = now.astimezone(branch.tz).date()
            if await self._paused(session, doctor_id, branch_id, day, now):
                raise Conflict("The queue is already paused. Resume it first.", reason=ALREADY_PAUSED)
            row = DoctorDelay(
                id=uuid.uuid7(), doctor_id=doctor_id, branch_id=branch_id, service_date=day,
                delay_minutes=minutes, reason_code="break", announced_by=principal.user_id, announced_at=now,
            )  # fmt: skip
            session.add(row)
            await session.flush()
            await complete(
                session, scope=PAUSE_SCOPE, key=key, status=200, resource_type="doctor_delay",
                resource_id=row.id,
            )  # fmt: skip
            view = _pause_view(row)
            self._write_pause(session, PAUSE, view, client, {"minutes": minutes})
            return view

    async def resume(
        self, principal: StaffPrincipal, doctor_id: UUID, branch_id: UUID, client: Client
    ) -> PauseView:
        """End the doctor's break early; a queue that is not paused stays as it is and writes nothing."""
        principal.access.authorize(Permission.QUEUE_OPERATE)
        await self._entitlements.require(QUEUE)
        async with UnitOfWork(self._sessions, current_tenant()) as uow:
            session = uow.session
            await self._desk_of(session, principal, doctor_id, branch_id)
            branch = await self._settings.get(branch_id)
            now = self._clock()
            day = now.astimezone(branch.tz).date()
            open_breaks = (
                await session.scalars(
                    select(DoctorDelay).where(
                        DoctorDelay.doctor_id == doctor_id,
                        DoctorDelay.branch_id == branch_id,
                        DoctorDelay.service_date == day,
                        DoctorDelay.reason_code == "break",
                        DoctorDelay.cleared_at.is_(None),
                    )
                )
            ).all()
            running = [each for each in open_breaks if _ends(each) > now]
            for each in running:
                each.cleared_at = now
                each.updated_by = principal.user_id
            view = PauseView(doctor_id, branch_id, None, None)
            if running:
                await session.flush()
                self._write_pause(session, RESUME, view, client, {"pause_id": str(running[0].id)})
            return view

    async def _desk_of(
        self, session: AsyncSession, principal: StaffPrincipal, doctor_id: UUID, branch_id: UUID
    ) -> None:
        """404 for a doctor outside the caller's branches or not active at the branch; locks the doctor's row
        at the branch so that two pauses take turns."""
        department_id = await session.scalar(
            select(DoctorDepartment.department_id).where(
                DoctorDepartment.doctor_id == doctor_id, DoctorDepartment.is_primary
            )
        )
        principal.access.authorize(Permission.QUEUE_OPERATE, Place(branch_id, department_id))
        works_here = await session.scalar(
            select(DoctorBranch.doctor_id)
            .where(
                DoctorBranch.doctor_id == doctor_id,
                DoctorBranch.branch_id == branch_id,
                DoctorBranch.status == "active",
            )
            .with_for_update()
        )
        if works_here is None:
            raise NotFound("Doctor not found.")

    def _write_pause(
        self, session: AsyncSession, action: str, view: PauseView, client: Client, extra: dict[str, object]
    ) -> None:
        self._audit.write(
            session,
            AuditEntry(
                action=action,
                entity_type="doctor",
                entity_id=str(view.doctor_id),
                branch_id=view.branch_id,
                after={"paused_until": view.paused_until.isoformat() if view.paused_until else None},
                args={"doctor_id": str(view.doctor_id), **extra},
                ip=client.ip,
                user_agent=client.user_agent,
            ),
        )
        log.info(action)

    def _write(
        self, session: AsyncSession, action: str, token: TokenView, client: Client, extra: dict[str, object]
    ) -> None:
        self._audit.write(
            session,
            AuditEntry(
                action=action,
                entity_type="queue_token",
                entity_id=str(token.token_id),
                branch_id=token.branch_id,
                after={"status": token.status},
                args={"token_id": str(token.token_id), **extra},
                ip=client.ip,
                user_agent=client.user_agent,
            ),
        )
        log.info(action, status=token.status)


_RESULT: Final[dict[str, str]] = {
    "skip": "skipped",
    "recall": "called",
    "done": "completed",
    "left": "no_show",
}


def _ends(row: DoctorDelay) -> datetime:
    return row.announced_at + timedelta(minutes=row.delay_minutes)


def _pause_view(row: DoctorDelay) -> PauseView:
    return PauseView(row.doctor_id, row.branch_id, row.id, _ends(row) if row.cleared_at is None else None)
