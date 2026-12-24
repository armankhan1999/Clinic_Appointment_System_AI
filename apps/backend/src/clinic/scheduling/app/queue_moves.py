"""The front desk moves a token (E13-S03-AC1, AC2, AC4, AC5; backend LLD 7.3 priority and transfer rows).

A priority override takes one of the listed reasons and makes the waiting token a priority token: it is called
next, after any token moved up before it (the call-order rule of E13-S01). The audit entry
`queue.priority_override` keeps the reason, the token's kind and its place in the call order before.

A transfer moves a waiting token to another doctor active at the same branch with a session there today, in
a room the desk names (decision D-95). The token keeps its label, its original `arrived_opd_at` and its
booking, so it joins the new doctor's queue by the same rule, with the next sequence number there. The token's
own row moves: `ux_queue_tokens_label` and `ux_queue_tokens_appointment` keep one row per label and per
booking, and `transferred_from_id` and the status `transferred` stay unused. A `transferred` queue event and
the audit entry `queue.transfer` keep the move. The patient gets one message naming the new room, through the
outbound service, in the same transaction; a retry with the same Idempotency-Key sends nothing again.

Only the front desk and branch admins act (`queue.prioritise`); a token, or a doctor, outside the caller's
branches or another tenant's is 404. The same priority reason again changes nothing.
"""

from collections.abc import Callable
from datetime import date, datetime
from typing import Final, Literal
from uuid import UUID

import structlog
from sqlalchemy import func, or_, select
from sqlalchemy.ext.asyncio import AsyncSession

from clinic.channels.app.outbound import Notice, Outbound
from clinic.channels.domain.errors import TemplateRenderFailed
from clinic.db.models import Appointment, Doctor, DoctorLeave, DoctorSchedule
from clinic.identity.app.access import Place, Reach, StaffPrincipal
from clinic.identity.app.staff_auth import Client
from clinic.identity.domain.permissions import Permission
from clinic.identity.infra.scoping import within
from clinic.org.infra.models import Branch, DoctorBranch, DoctorDepartment
from clinic.patients.contracts import reminder_recipients
from clinic.platform.app.entitlements import Entitlements
from clinic.platform.domain.settings import QUEUE
from clinic.scheduling.app.queue import KINDS, TokenView, token_view
from clinic.scheduling.domain.queue import Waiting, call_order
from clinic.scheduling.infra.models import QueueEvent, QueueToken
from clinic.services.clinic_settings import ClinicSettingsService
from clinic.shared.api.idempotency import claim, complete
from clinic.shared.db.unit_of_work import SessionSource, UnitOfWork
from clinic.shared.errors import Conflict, NotFound
from clinic.shared.ports import AuditEntry, AuditWriter
from clinic.shared.tenancy import current_tenant

log = structlog.get_logger(__name__)

type PriorityReason = Literal["elderly", "disability", "pregnancy", "emergency_referral"]

PRIORITY_OVERRIDE: Final = "queue.priority_override"
TRANSFER: Final = "queue.transfer"
TRANSFER_SCOPE: Final = TRANSFER  # the Idempotency-Key scope of a transfer


class TransferNotices:
    """The one `queue_update` notice of a transfer, naming the new doctor and room, in the caller's
    transaction (the outbox and the consent rules of the outbound service). It goes to the first holder who
    gets the patient's reminders: the patient's own number when they have one. A hospital without an approved
    template still transfers: the skip is logged."""

    def __init__(self, outbound: Outbound | None) -> None:
        self._outbound = outbound

    async def tell(self, uow: UnitOfWork, token: QueueToken, doctor_name: str, room: str) -> str:
        """The notice's outcome: queued, held, skipped, or `none` when nobody gets the patient's messages."""
        if self._outbound is None:
            return "none"
        recipients = (await reminder_recipients(uow.session, [token.patient_id])).of(token.patient_id)
        if not recipients:
            return "none"
        holder = recipients[0].account_holder_id
        try:
            async with uow.session.begin_nested():
                sent = await self._outbound.notify(
                    uow,
                    Notice(
                        purpose="queue_update",
                        account_holder_id=holder,
                        values={"update": "transferred", "token": token.token_label, "doctor": doctor_name,
                                "room": room},
                        patient_id=token.patient_id,
                        branch_id=token.branch_id,
                        appointment_id=token.appointment_id,
                        urgent=True,  # the patient is in the hospital now
                        idempotency_key=f"queue_transfer:{token.id}:{token.version}",
                    ),
                )  # fmt: skip
        except TemplateRenderFailed:
            log.warning("queue_transfer_not_rendered", token_id=str(token.id))
            return "skipped"
        log.info("queue_transfer_notice", outcome=sent.outcome, skip_reason=sent.skip_reason)
        return sent.outcome


class QueueMoves:
    def __init__(
        self,
        sessions: SessionSource,
        settings: ClinicSettingsService,
        audit: AuditWriter,
        *,
        entitlements: Entitlements,
        clock: Callable[[], datetime],
        notices: TransferNotices,
    ) -> None:
        self._sessions = sessions
        self._settings = settings
        self._audit = audit
        self._entitlements = entitlements
        self._clock = clock
        self._notices = notices

    async def prioritise(
        self, principal: StaffPrincipal, token_id: UUID, reason: PriorityReason, client: Client
    ) -> TokenView:
        reach = principal.access.authorize(Permission.QUEUE_PRIORITISE)
        await self._entitlements.require(QUEUE)
        async with UnitOfWork(self._sessions, current_tenant()) as uow:
            session = uow.session
            token = await _token(session, token_id, reach)
            if token.kind == "priority" and token.priority_reason == reason:
                return token_view(token)
            if token.status != "waiting":
                raise Conflict("Only a waiting patient can be moved up.", reason="not_waiting")
            branch = await self._settings.get(token.branch_id)
            order = await _order(session, token, branch.interleave_ratio)
            before = next((i + 1 for i, each in enumerate(order) if each.token_id == token.id), None)
            kind_before, reason_before = token.kind, token.priority_reason
            if token.kind != "priority":
                token.prioritised_at = self._clock()  # a change of reason keeps its place
            token.kind, token.priority_reason = "priority", reason
            token.version += 1
            token.updated_by = principal.user_id
            await session.flush()
            self._write(
                session,
                PRIORITY_OVERRIDE,
                token,
                client,
                {
                    "reason": reason,
                    "previous_position": before,
                    "previous_kind": kind_before,
                    "previous_reason": reason_before,
                },
            )
            return token_view(token)

    async def transfer(
        self,
        principal: StaffPrincipal,
        token_id: UUID,
        doctor_id: UUID,
        room: str,
        client: Client,
        *,
        key: str,
    ) -> TokenView:
        """One transfer per Idempotency-Key: a retry answers the token as the first request left it and sends
        nothing again."""
        reach = principal.access.authorize(Permission.QUEUE_PRIORITISE)
        await self._entitlements.require(QUEUE)
        async with UnitOfWork(self._sessions, current_tenant()) as uow:
            session = uow.session
            token = await _token(session, token_id, reach)
            body = {"token_id": token_id, "doctor_id": doctor_id, "room": room}
            replay = await claim(
                session, scope=TRANSFER_SCOPE, key=key, actor=str(principal.user_id), body=body
            )
            if replay is not None:
                return token_view(token)
            if token.status != "waiting":
                raise Conflict("Only a waiting patient can be transferred.", reason="not_waiting")
            if token.doctor_id == doctor_id:
                raise Conflict("The patient is already in this doctor's queue.", reason="same_doctor")
            branch = await self._settings.get(token.branch_id)
            today = self._clock().astimezone(branch.tz).date()
            if token.service_date != today:
                raise Conflict("Only today's tokens can be transferred.", reason="not_today")
            department_id = await session.scalar(
                select(DoctorDepartment.department_id).where(
                    DoctorDepartment.doctor_id == doctor_id, DoctorDepartment.is_primary
                )
            )
            doctor = await session.scalar(
                select(Doctor)
                .join(DoctorBranch, DoctorBranch.doctor_id == Doctor.id)
                .where(
                    Doctor.id == doctor_id,
                    DoctorBranch.branch_id == token.branch_id,
                    DoctorBranch.status == "active",
                )
            )
            if doctor is None or not principal.access.reaches(
                Permission.QUEUE_PRIORITISE, Place(token.branch_id, department_id)
            ):
                raise NotFound("Doctor not found.")
            if not await _open_on(session, doctor_id, token.branch_id, today):
                raise Conflict("This doctor has no session at this branch today.", reason="doctor_not_in")
            # Taken in turn with new tokens (issue_token locks the branch too), so two desks never hand out
            # one sequence number twice.
            await session.scalar(select(Branch.id).where(Branch.id == token.branch_id).with_for_update())
            from_doctor = token.doctor_id
            token.sequence_no = await _next_sequence(session, doctor_id, token.service_date)
            token.doctor_id, token.department_id, token.room = doctor_id, department_id, room
            token.version += 1
            token.updated_by = principal.user_id
            session.add(
                QueueEvent(
                    queue_token_id=token.id, event="transferred", actor=str(principal.user_id),
                    reason=f"from doctor {from_doctor}",
                )
            )  # fmt: skip
            await session.flush()
            told = await self._notices.tell(uow, token, doctor.name, room)
            self._write(
                session,
                TRANSFER,
                token,
                client,
                {
                    "from_doctor_id": None if from_doctor is None else str(from_doctor),
                    "to_doctor_id": str(doctor_id),
                    "room": room,
                    "notice": told,
                },
            )
            await complete(
                session, scope=TRANSFER_SCOPE, key=key, status=200, resource_type="queue_token",
                resource_id=token.id,
            )  # fmt: skip
            return token_view(token)

    def _write(
        self, session: AsyncSession, action: str, token: QueueToken, client: Client, args: dict[str, object]
    ) -> None:
        self._audit.write(
            session,
            AuditEntry(
                action=action,
                entity_type="queue_token",
                entity_id=str(token.id),
                patient_id=token.patient_id,
                branch_id=token.branch_id,
                after={"status": token.status, "kind": token.kind, "doctor_id": str(token.doctor_id)},
                args={"token_id": str(token.id), **args},
                ip=client.ip,
                user_agent=client.user_agent,
            ),
        )
        log.info(action, kind=token.kind)


async def _token(session: AsyncSession, token_id: UUID, reach: Reach) -> QueueToken:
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


async def _order(session: AsyncSession, token: QueueToken, ratio: int) -> list[Waiting]:
    """The doctor's waiting tokens of the day in call order, as Call next would take them."""
    rows = (
        await session.execute(
            select(QueueToken, Appointment.start_time)
            .outerjoin(Appointment, Appointment.id == QueueToken.appointment_id)
            .where(
                QueueToken.doctor_id == token.doctor_id,
                QueueToken.branch_id == token.branch_id,
                QueueToken.service_date == token.service_date,
                QueueToken.status == "waiting",
            )
        )
    ).all()
    called = (
        await session.scalars(
            select(QueueToken.kind)
            .where(
                QueueToken.doctor_id == token.doctor_id,
                QueueToken.service_date == token.service_date,
                QueueToken.called_at.is_not(None),
            )
            .order_by(QueueToken.called_at.desc())
            .limit(ratio + 1)
        )
    ).all()
    since = next((i for i, kind in enumerate(called) if kind == "walk_in"), len(called))
    waiting = [
        Waiting(each.id, KINDS[each.kind], each.sequence_no, each.arrived_opd_at, booked, each.prioritised_at)
        for each, booked in rows
    ]
    return call_order(waiting, ratio=ratio, booked_since_walk_in=since)


async def _open_on(session: AsyncSession, doctor_id: UUID, branch_id: UUID, day: date) -> bool:
    """Whether the doctor's roster has a session at the branch on `day` and no whole-day leave there."""
    session_row = await session.scalar(
        select(DoctorSchedule.id)
        .where(
            DoctorSchedule.doctor_id == doctor_id,
            DoctorSchedule.branch_id == branch_id,
            DoctorSchedule.weekday == day.weekday(),
            or_(DoctorSchedule.valid_from.is_(None), DoctorSchedule.valid_from <= day),
            or_(DoctorSchedule.valid_to.is_(None), DoctorSchedule.valid_to >= day),
        )
        .limit(1)
    )
    if session_row is None:
        return False
    away = await session.scalar(
        select(DoctorLeave.id)
        .where(
            DoctorLeave.doctor_id == doctor_id,
            DoctorLeave.leave_date == day,
            or_(DoctorLeave.branch_id.is_(None), DoctorLeave.branch_id == branch_id),
            DoctorLeave.from_time.is_(None),
        )
        .limit(1)
    )
    return away is None


async def _next_sequence(session: AsyncSession, doctor_id: UUID, day: date) -> int:
    last = await session.scalar(
        select(func.coalesce(func.max(QueueToken.sequence_no), 0)).where(
            QueueToken.doctor_id == doctor_id, QueueToken.service_date == day
        )
    )
    return int(last or 0) + 1
