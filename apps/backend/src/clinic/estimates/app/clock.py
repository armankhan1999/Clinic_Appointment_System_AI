"""The IRDAI clocks' timers and alerts (E20-S06-T02, E20-S06-AC2, AC3; backend LLD 8.5 timers).

`irdai_preauth_1h` falls due an hour after the latest live pre-authorisation request; `irdai_discharge_3h`
three hours after Final authorisation requested. Each step re-arms them in its own transaction from the live
steps: a running clock has exactly one scheduled timer, a stopped or voided one none. A timer key names the
clock's starting step and the step that armed it, so a clock that runs again after a corrected decision gets
a fresh timer rather than finding its cancelled one.

When a timer fires, the handler reads the case again: a clock that stopped, or restarted at another time, is
left alone. Otherwise it audits `insurance.irdai_alert` and mails the branch's TPA desk (`insurance.manage`);
the 3-hour alert also goes to the finance managers (`payers.manage`) with the para 16(b) note. The mail
carries the case number and branch only, never the patient or the insurer's amounts. The case screen shows
Over 1 hour from the clock itself, so it does not wait for the mail.
"""

import asyncio
import uuid
from collections.abc import Sequence
from dataclasses import dataclass, field
from typing import Final

import structlog
from sqlalchemy import ColumnElement, or_, select, update

from clinic.db.models import ScheduledJob, StaffUser
from clinic.estimates.domain.insurance import (
    DISCHARGE_TIMER,
    PREAUTH_TIMER,
    ClockState,
    StepRecord,
    discharge_clock,
    preauth_clock,
)
from clinic.estimates.infra.models import InsuranceCase, InsuranceCaseEvent
from clinic.identity.domain.permissions import Permission
from clinic.identity.infra.models import Membership, RolePermission
from clinic.identity.infra.staff_accounts import live_membership
from clinic.org.infra.models import Branch
from clinic.shared.db.unit_of_work import UnitOfWork
from clinic.shared.mail import Mail, MailSender, MailUnavailableError
from clinic.shared.ports import AuditEntry, AuditWriter
from clinic.shared.timers import Timer, set_timer

log = structlog.get_logger(__name__)

SUBJECT: Final = "insurance_case"
MAX_RECIPIENTS: Final = 50
SEND_DEADLINE_S: Final = 30.0


async def rearm_timers(
    uow: UnitOfWork, case_id: uuid.UUID, branch_id: uuid.UUID, records: Sequence[StepRecord]
) -> None:
    """Make the case's scheduled timers match its running clocks, after the step being recorded."""
    armed_by = max(records, key=lambda r: (r.recorded_at, r.id)).id if records else case_id
    for kind, state in ((PREAUTH_TIMER, preauth_clock(records)), (DISCHARGE_TIMER, discharge_clock(records))):
        running = state is not None and state.stopped_at is None
        prefix = f"{kind}:{case_id}:{state.started_by}:" if state is not None else None
        live = await uow.session.scalars(
            select(ScheduledJob.idempotency_key).where(
                ScheduledJob.subject_type == SUBJECT,
                ScheduledJob.subject_id == case_id,
                ScheduledJob.job_kind == kind,
                ScheduledJob.status.in_(("scheduled", "claimed")),
            )
        )
        keep = {key for key in live if running and prefix is not None and key.startswith(prefix)}
        stale = update(ScheduledJob).where(
            ScheduledJob.subject_type == SUBJECT,
            ScheduledJob.subject_id == case_id,
            ScheduledJob.job_kind == kind,
            ScheduledJob.status == "scheduled",
        )
        if keep:
            stale = stale.where(ScheduledJob.idempotency_key.not_in(keep))
        await uow.session.execute(stale.values(status="cancelled"))
        if running and state is not None and not keep:
            await set_timer(
                uow,
                kind=kind,
                subject_type=SUBJECT,
                subject_id=case_id,
                due_at=state.started_at + state.limit,
                key=f"{prefix}{armed_by}",
                branch_id=branch_id,
            )


@dataclass(frozen=True, slots=True)
class PendingAlert:
    recipients: tuple[str, ...] = field(repr=False)
    subject: str
    text: str


class IrdaiAlerts:
    """The work of both IRDAI timers."""

    def __init__(self, mail: MailSender, audit: AuditWriter) -> None:
        self._mail = mail
        self._audit = audit

    async def __call__(self, timer: Timer, uow: UnitOfWork) -> None:
        session = uow.session
        case = await session.get(InsuranceCase, timer.subject_id, with_for_update=True)
        if case is None:
            return
        events = (
            await session.scalars(
                select(InsuranceCaseEvent).where(InsuranceCaseEvent.insurance_case_id == case.id)
            )
        ).all()
        records = [StepRecord(e.id, e.event, e.recorded_at, e.corrects_event_id) for e in events]
        state = preauth_clock(records) if timer.kind == PREAUTH_TIMER else discharge_clock(records)
        if not _still_due(state, timer):
            log.info("irdai_alert_not_due", kind=timer.kind)
            return
        branch = await session.scalar(select(Branch.name).where(Branch.id == case.branch_id)) or "a branch"
        permissions = [Permission.INSURANCE_MANAGE]
        if timer.kind == DISCHARGE_TIMER:
            permissions.append(Permission.PAYERS_MANAGE)
        recipients = await _recipients(uow, case.branch_id, permissions)
        alert = _alert(timer.kind, case.reference, branch, recipients)
        self._audit.write(
            session,
            AuditEntry(
                "insurance.irdai_alert",
                "insurance_cases",
                str(case.id),
                patient_id=case.patient_id,
                branch_id=case.branch_id,
                args={"clock": timer.kind, "recipients": len(recipients)},
            ),
        )
        await self._send(alert)
        log.warning("irdai_alert", kind=timer.kind, recipients=len(recipients))

    async def _send(self, alert: PendingAlert) -> None:
        """Logged, never raised: the case and its audit row are the record."""
        sent = 0
        try:
            async with asyncio.timeout(SEND_DEADLINE_S):
                for to in alert.recipients:
                    try:
                        await self._mail.send(Mail(to=to, subject=alert.subject, text=alert.text))
                        sent += 1
                    except MailUnavailableError:
                        log.warning("irdai_alert_mail_failed")
        except TimeoutError:
            log.warning("irdai_alert_mail_failed", reason="deadline")
        log.info("irdai_alert_mailed", sent=sent, recipients=len(alert.recipients))


class IrdaiTimer:
    """Listed in the release's timer work; only the worker's copy is connected to the mail."""

    def __init__(self) -> None:
        self._work: IrdaiAlerts | None = None

    def connect(self, work: IrdaiAlerts) -> None:
        self._work = work

    async def __call__(self, timer: Timer, uow: UnitOfWork) -> None:
        if self._work is None:  # the queue retries it, and the lease brings it back to a connected worker
            raise RuntimeError("the IRDAI timer was not connected to its mail")
        await self._work(timer, uow)


def _still_due(state: ClockState | None, timer: Timer) -> bool:
    return state is not None and state.stopped_at is None and state.started_at + state.limit == timer.due_at


def _alert(kind: str, reference: str, branch: str, recipients: tuple[str, ...]) -> PendingAlert:
    if kind == PREAUTH_TIMER:
        return PendingAlert(
            recipients,
            f"Pre-authorisation over 1 hour: {reference}",
            f"Insurance case {reference} at {branch} has had no pre-authorisation decision for over 1 hour "
            "(IRDAI para 15(b)).\n\nOpen the case in SlotSense AI to follow up with the insurer or TPA.",
        )
    return PendingAlert(
        recipients,
        f"Final approval over 3 hours: {reference}",
        f"Insurance case {reference} at {branch} has waited over 3 hours for Final approved since Final "
        "authorisation was requested. Under IRDAI para 16(b), extra charges after 3 hours are borne by the "
        "insurer.\n\nOpen the case in SlotSense AI to see the timeline and export it.",
    )


async def _recipients(
    uow: UnitOfWork, branch_id: uuid.UUID, permissions: Sequence[Permission]
) -> tuple[str, ...]:
    """Active staff with a work email holding one of `permissions` for the whole hospital or this branch."""
    scope: ColumnElement[bool] = or_(Membership.branch_id.is_(None), Membership.branch_id == branch_id)
    emails = await uow.session.scalars(
        select(StaffUser.email)
        .join(Membership, Membership.staff_user_id == StaffUser.id)
        .join(RolePermission, RolePermission.role_id == Membership.role_id)
        .where(
            StaffUser.active.is_(True),
            StaffUser.email.is_not(None),
            live_membership(),
            RolePermission.permission_code.in_([p.value for p in permissions]),
            Membership.department_id.is_(None),
            scope,
        )
        .distinct()
        .limit(MAX_RECIPIENTS)
    )
    return tuple(dict.fromkeys(email.lower() for email in emails if email))
