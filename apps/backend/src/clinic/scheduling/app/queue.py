"""OPD check-in (E13-S01; backend LLD 7.3 POST /appointments/{id}/arrive, POST /queue/tokens, GET /queue).

A booked patient is checked in only after the desk confirms two identifiers (full name and date of birth);
without that the call is 409 IDENTIFIERS_REQUIRED and nothing is written (AC4). A check-in issues one token
in the doctor's sequence for the day and stores the OPD arrival time, which starts the KPI 22 clock; doing it
again, or a Scan & Share arrival for the same visit (E08 through `issue_token`), returns the same token (AC3).
Token labels are unique per branch and day; issuing takes the branch row's lock, so two desks never hand out
one number. The appointment and the patient are found only through the caller's reach: anything else is 404.
Each check-in writes `queue.check_in` with ids and hashes only, never a name or a number (AC6).
"""

from collections.abc import Callable
from dataclasses import dataclass
from datetime import date, datetime, timedelta
from typing import Final
from uuid import UUID

import structlog
from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from clinic.db.models import Appointment, Patient
from clinic.identity.app.access import Place, StaffPrincipal
from clinic.identity.app.staff_auth import Client
from clinic.identity.domain.permissions import Permission
from clinic.identity.infra.scoping import within
from clinic.org.infra.models import Branch, DoctorBranch, DoctorDepartment
from clinic.patients.app.chain_record import reaches_group, record_group_for, records_shared
from clinic.platform.app.entitlements import Entitlements
from clinic.platform.domain.settings import QUEUE
from clinic.scheduling.domain.queue import TokenKind, Waiting, call_order
from clinic.scheduling.infra.models import DoctorDelay, QueueEvent, QueueToken
from clinic.services.clinic_settings import ClinicSettingsService, ClinicSettingsView
from clinic.shared.db.unit_of_work import SessionSource, UnitOfWork
from clinic.shared.errors import Conflict, NotFound, ProblemError
from clinic.shared.ports import AuditEntry, AuditWriter
from clinic.shared.tenancy import current_tenant

log = structlog.get_logger(__name__)

CHECK_IN: Final = "queue.check_in"
OPEN: Final = ("waiting", "called", "in_consultation")
KINDS: Final[dict[str, TokenKind]] = {
    "appointment": "appointment",
    "walk_in": "walk_in",
    "priority": "priority",
}


class IdentifiersRequired(ProblemError):  # noqa: N818  # name fixed by backend LLD 11.1
    """The desk has not confirmed two identifiers of the person, so nothing was written (E13-S01-AC4)."""

    code = "IDENTIFIERS_REQUIRED"
    status = 409
    title = "Confirm two identifiers"


@dataclass(frozen=True, slots=True)
class TokenView:
    token_id: UUID
    label: str
    kind: str
    status: str
    doctor_id: UUID | None
    branch_id: UUID
    appointment_id: UUID | None
    service_date: date
    arrived_opd_at: datetime
    version: int
    priority_reason: str | None = None  # set by the desk's priority override (E13-S03)
    room: str | None = None  # named by a transfer


@dataclass(frozen=True, slots=True)
class QueueEntry:
    position: int
    token: TokenView
    patient_name: str | None
    booked_at: datetime | None


@dataclass(frozen=True, slots=True)
class QueueBoard:
    """One doctor's day at one branch: who waits in call order, who is with the doctor (called or in
    consultation) and who was skipped once and may be recalled, the last two by call time."""

    waiting: list[QueueEntry]
    with_doctor: list[QueueEntry]
    recall: list[QueueEntry]
    paused_until: datetime | None = None  # the doctor's break: no Call next until then (E13-S03-AC3)


BOARD_STATES: Final = ("waiting", "called", "in_consultation", "skipped")


async def paused_until(
    session: AsyncSession, doctor_id: UUID, branch_id: UUID, day: date, now: datetime
) -> datetime | None:
    """When the doctor's running break at the branch ends, or None when the queue is not paused."""
    breaks = (
        await session.execute(
            select(DoctorDelay.announced_at, DoctorDelay.delay_minutes).where(
                DoctorDelay.doctor_id == doctor_id,
                DoctorDelay.branch_id == branch_id,
                DoctorDelay.service_date == day,
                DoctorDelay.reason_code == "break",
                DoctorDelay.cleared_at.is_(None),
            )
        )
    ).all()
    ends = [at + timedelta(minutes=minutes) for at, minutes in breaks]
    return max((end for end in ends if end > now), default=None)


def token_view(token: QueueToken) -> TokenView:
    return TokenView(
        token.id,
        token.token_label,
        token.kind,
        token.status,
        token.doctor_id,
        token.branch_id,
        token.appointment_id,
        token.service_date,
        token.arrived_opd_at,
        token.version,
        token.priority_reason,
        token.room,
    )


async def issue_token(
    session: AsyncSession,
    *,
    branch_id: UUID,
    doctor_id: UUID,
    department_id: UUID | None,
    patient_id: UUID,
    appointment_id: UUID | None,
    actor: UUID | None,
    now: datetime,
    branch: ClinicSettingsView,
) -> tuple[QueueToken, bool]:
    """The visit's token, and whether it is new. For a booked visit the existing token wins, so a second
    check-in or a Scan & Share arrival changes nothing; a walk-in reuses an open token of the same patient
    and doctor that day. Runs in the caller's transaction."""
    day = now.astimezone(branch.tz).date()
    await session.scalar(select(Branch.id).where(Branch.id == branch_id).with_for_update())
    same = QueueToken.appointment_id == appointment_id
    if appointment_id is None:
        same = (
            (QueueToken.patient_id == patient_id)
            & (QueueToken.doctor_id == doctor_id)
            & (QueueToken.branch_id == branch_id)
            & (QueueToken.service_date == day)
            & QueueToken.appointment_id.is_(None)  # a walk-in the desk moved up is still that walk-in
            & QueueToken.status.in_(OPEN)
        )
    existing = await session.scalar(select(QueueToken).where(same))
    if existing is not None:
        return existing, False
    in_branch = await session.scalar(
        select(func.count())
        .select_from(QueueToken)
        .where(QueueToken.branch_id == branch_id, QueueToken.service_date == day)
    )
    in_queue = await session.scalar(
        select(func.coalesce(func.max(QueueToken.sequence_no), 0)).where(
            QueueToken.doctor_id == doctor_id, QueueToken.service_date == day
        )
    )
    if department_id is None:  # the waiting-hall screens leave out a token whose department is unknown
        department_id = await session.scalar(
            select(DoctorDepartment.department_id).where(
                DoctorDepartment.doctor_id == doctor_id, DoctorDepartment.is_primary
            )
        )
    token = QueueToken(
        branch_id=branch_id,
        department_id=department_id,
        doctor_id=doctor_id,
        appointment_id=appointment_id,
        patient_id=patient_id,
        service_date=day,
        token_label=f"{branch.token_prefix}-{(in_branch or 0) + 1:03d}",
        sequence_no=(in_queue or 0) + 1,
        kind="walk_in" if appointment_id is None else "appointment",
        arrived_opd_at=now,
        created_by=actor,
        updated_by=actor,
    )
    session.add(token)
    await session.flush()
    session.add(QueueEvent(queue_token_id=token.id, event="arrived", actor=str(actor or "system")))
    return token, True


async def check_in_booked(
    session: AsyncSession,
    appointment_id: UUID,
    *,
    settings: ClinicSettingsService,
    entitlements: Entitlements,
    now: datetime,
    actor: UUID | None = None,
) -> tuple[TokenView, bool]:
    """Check a booked visit in, in the caller's transaction (E13-S01-T04): the token, and whether it is new.

    For a context that has already proved who the person is, such as a Scan & Share arrival (E08). Checking
    in a visit that has a token returns that token and writes nothing. The caller audits a new token. Only a
    hospital whose plan has the OPD queue (F13) gets tokens; the check is from the entitlement cache, so it
    rarely waits, but a caller that can should run `entitlements.require(QUEUE)` before its unit of work."""
    await entitlements.require(QUEUE)
    appointment = await session.scalar(
        select(Appointment).where(Appointment.id == appointment_id).with_for_update()
    )
    if appointment is None:
        raise NotFound("Appointment not found.")
    return await _check_in(session, appointment, settings, now, actor)


async def _check_in(
    session: AsyncSession,
    appointment: Appointment,
    settings: ClinicSettingsService,
    now: datetime,
    actor: UUID | None,
) -> tuple[TokenView, bool]:
    if appointment.status != "booked":
        raise Conflict("Only a booked visit can be checked in.", reason="not_booked")
    branch = await settings.get(appointment.branch_id)
    if appointment.start_time.astimezone(branch.tz).date() != now.astimezone(branch.tz).date():
        raise Conflict("This visit is not today.", reason="not_today")
    token, new = await issue_token(
        session,
        branch_id=appointment.branch_id,
        doctor_id=appointment.doctor_id,
        department_id=appointment.department_id,
        patient_id=appointment.patient_id,
        appointment_id=appointment.id,
        actor=actor,
        now=now,
        branch=branch,
    )
    return token_view(token), new


class OpdQueue:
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

    async def arrive(
        self, principal: StaffPrincipal, appointment_id: UUID, *, identifiers_confirmed: bool, client: Client
    ) -> tuple[TokenView, bool]:
        reach = principal.access.authorize(Permission.APPOINTMENTS_ARRIVE)
        await self._entitlements.require(QUEUE)  # the plan's OPD queue (F13), before any data is read
        async with UnitOfWork(self._sessions, current_tenant()) as uow:
            session = uow.session
            appointment = await session.scalar(
                select(Appointment)
                .where(
                    Appointment.id == appointment_id,
                    within(reach, branch=Appointment.branch_id, department=Appointment.department_id),
                )
                .with_for_update()
            )
            if appointment is None:
                raise NotFound("Appointment not found.")
            if not identifiers_confirmed:
                raise IdentifiersRequired("Confirm the patient's full name and date of birth first.")
            view, new = await _check_in(
                session, appointment, self._settings, self._clock(), principal.user_id
            )
            if new:
                self._audit_check_in(session, view, client)
            return view, new

    async def walk_in(
        self,
        principal: StaffPrincipal,
        *,
        patient_id: UUID,
        doctor_id: UUID,
        branch_id: UUID,
        identifiers_confirmed: bool,
        client: Client,
    ) -> tuple[TokenView, bool]:
        """A walk-in joins the doctor's sequence for the day (AC2). The person must belong to the branch's
        record group unless the hospital keeps one record for all branches; else the same 404."""
        principal.access.authorize(Permission.APPOINTMENTS_ARRIVE)  # the branch is checked below
        await self._entitlements.require(QUEUE)
        async with UnitOfWork(self._sessions, current_tenant()) as uow:
            session = uow.session
            department_id = await session.scalar(
                select(DoctorDepartment.department_id).where(
                    DoctorDepartment.doctor_id == doctor_id, DoctorDepartment.is_primary
                )
            )
            reach = principal.access.authorize(
                Permission.APPOINTMENTS_ARRIVE, Place(branch_id, department_id)
            )
            works_here = await session.scalar(
                select(DoctorBranch.doctor_id).where(
                    DoctorBranch.doctor_id == doctor_id,
                    DoctorBranch.branch_id == branch_id,
                    DoctorBranch.status == "active",
                )
            )
            patient = await session.scalar(
                select(Patient).where(Patient.id == patient_id, Patient.deleted_at.is_(None))
            )
            if (
                works_here is None
                or patient is None
                or not await reaches_group(
                    session, reach, patient.record_group, Permission.APPOINTMENTS_ARRIVE
                )
                or (
                    not await records_shared(session)
                    and patient.record_group != await record_group_for(session, branch_id)
                )
            ):
                raise NotFound("Doctor or patient not found.")
            if not identifiers_confirmed:
                raise IdentifiersRequired("Confirm the patient's full name and date of birth first.")
            branch = await self._settings.get(branch_id)
            token, new = await issue_token(
                session,
                branch_id=branch_id,
                doctor_id=doctor_id,
                department_id=department_id,
                patient_id=patient_id,
                appointment_id=None,
                actor=principal.user_id,
                now=self._clock(),
                branch=branch,
            )
            view = token_view(token)
            if new:
                self._audit_check_in(session, view, client)
            return view, new

    async def board(self, principal: StaffPrincipal, branch_id: UUID, doctor_id: UUID) -> QueueBoard:
        """Today's open tokens of one doctor at one branch: waiting in call order, with the doctor, recall,
        and the doctor's running break. A doctor outside the caller's branches and departments is 404, so
        their break is not told either (security review)."""
        reach = principal.access.authorize(Permission.QUEUE_READ)
        await self._entitlements.require(QUEUE)
        branch = await self._settings.get(branch_id)
        now = self._clock()
        day = now.astimezone(branch.tz).date()
        async with UnitOfWork(self._sessions, current_tenant()) as uow:
            department_id = await uow.session.scalar(
                select(DoctorDepartment.department_id).where(
                    DoctorDepartment.doctor_id == doctor_id, DoctorDepartment.is_primary
                )
            )
            principal.access.authorize(Permission.QUEUE_READ, Place(branch_id, department_id))
            paused = await paused_until(uow.session, doctor_id, branch_id, day, now)
            rows = (
                await uow.session.execute(
                    select(QueueToken, Appointment.start_time, Patient.full_name)
                    .join(Patient, Patient.id == QueueToken.patient_id)
                    .outerjoin(Appointment, Appointment.id == QueueToken.appointment_id)
                    .where(
                        QueueToken.branch_id == branch_id,
                        QueueToken.doctor_id == doctor_id,
                        QueueToken.service_date == day,
                        QueueToken.status.in_(BOARD_STATES),
                        within(reach, branch=QueueToken.branch_id, department=QueueToken.department_id),
                    )
                    .order_by(QueueToken.called_at, QueueToken.sequence_no)
                )
            ).all()
            called = (
                await uow.session.scalars(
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
        by_id = {row[0].id: row for row in rows}
        order = call_order(
            [
                Waiting(
                    token.id,
                    KINDS[token.kind],
                    token.sequence_no,
                    token.arrived_opd_at,
                    booked,
                    token.prioritised_at,
                )
                for token, booked, _ in rows
                if token.status == "waiting"
            ],
            ratio=branch.interleave_ratio,
            booked_since_walk_in=since,
        )

        def entries(tokens: list[UUID]) -> list[QueueEntry]:
            return [
                QueueEntry(i + 1, token_view(by_id[each][0]), by_id[each][2], by_id[each][1])
                for i, each in enumerate(tokens)
            ]

        def having(*states: str) -> list[UUID]:
            return [token.id for token, _, _ in rows if token.status in states]

        return QueueBoard(
            waiting=entries([item.token_id for item in order]),
            with_doctor=entries(having("called", "in_consultation")),
            recall=entries(having("skipped")),
            paused_until=paused,
        )

    def _audit_check_in(self, session: AsyncSession, token: TokenView, client: Client) -> None:
        self._audit.write(
            session,
            AuditEntry(
                action=CHECK_IN,
                entity_type="queue_token",
                entity_id=str(token.token_id),
                branch_id=token.branch_id,
                before=None,
                after={"status": token.status, "kind": token.kind, "label": token.label},
                args={
                    "token_id": str(token.token_id),
                    "kind": token.kind,
                    "appointment_id": None if token.appointment_id is None else str(token.appointment_id),
                },
                ip=client.ip,
                user_agent=client.user_agent,
            ),
        )
        log.info(CHECK_IN, kind=token.kind)
