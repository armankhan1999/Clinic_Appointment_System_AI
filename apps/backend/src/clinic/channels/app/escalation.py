"""An emergency alert nobody acknowledges escalates (E01-S06-AC3; backend LLD 8.5 timers, 9.4 step 1).

Raising an alert sets an `emergency_escalation` timer (revision 0035) due after the setting
`emergency.escalation_minutes` of the alert's branch, else the hospital's (Proposed default 2). When it fires
for an alert still unacknowledged, the alert is marked escalated, which the console shows, and audited as
`emergency_alert.escalated`. Acknowledging the alert cancels the timer; a timer that fires after an
acknowledgement changes nothing.

Not connected yet: the SMS to the branch's escalation contacts needs a staff SMS sender and a registered
(DLT) template, which no provider account offers today.
"""

from collections.abc import Callable
from datetime import datetime, timedelta
from typing import Final
from uuid import UUID

import structlog
from sqlalchemy import select, update
from sqlalchemy.ext.asyncio import AsyncSession

from clinic.db.models import ClinicSettings, EmergencyAlert, ScheduledJob
from clinic.platform.domain.settings import DEFAULT_ESCALATION_MINUTES, get_path
from clinic.platform.infra.models import BranchSettings
from clinic.services.audit import AuditService
from clinic.services.availability import utc_now
from clinic.shared.db.unit_of_work import UnitOfWork
from clinic.shared.timers import Timer, set_timer

log = structlog.get_logger(__name__)

KIND: Final = "emergency_escalation"
SETTING: Final = "emergency.escalation_minutes"


def escalation_key(alert_id: UUID) -> str:
    return f"{KIND}:{alert_id}"


async def escalation_minutes(session: AsyncSession, branch_id: UUID | None) -> int:
    """The branch's own value, else the hospital's, else the default."""
    values: list[object] = []
    if branch_id is not None:
        overrides = await session.scalar(
            select(BranchSettings.overrides_doc).where(BranchSettings.branch_id == branch_id)
        )
        values.append(get_path(overrides or {}, SETTING))
    values.append(get_path(await session.scalar(select(ClinicSettings.settings_doc)) or {}, SETTING))
    for value in values:
        if isinstance(value, int) and not isinstance(value, bool):
            return value
    return DEFAULT_ESCALATION_MINUTES


async def schedule_escalation(uow: UnitOfWork, alert_id: UUID, branch_id: UUID | None, now: datetime) -> None:
    minutes = await escalation_minutes(uow.session, branch_id)
    await set_timer(
        uow,
        kind=KIND,
        subject_type="emergency_alert",
        subject_id=alert_id,
        due_at=now + timedelta(minutes=minutes),
        key=escalation_key(alert_id),
        branch_id=branch_id,
    )


async def cancel_escalation(session: AsyncSession, alert_id: UUID) -> None:
    """In the acknowledging transaction; the Phase 1 desk service has a session, not a unit of work."""
    await session.execute(
        update(ScheduledJob)
        .where(
            ScheduledJob.idempotency_key == escalation_key(alert_id),
            ScheduledJob.status.in_(("scheduled", "claimed")),
        )
        .values(status="cancelled")
    )


class EmergencyEscalation:
    """The `emergency_escalation` timer's work."""

    def __init__(self, *, clock: Callable[[], datetime] = utc_now) -> None:
        self._clock = clock

    async def __call__(self, timer: Timer, uow: UnitOfWork) -> None:
        alert = await uow.session.get(EmergencyAlert, timer.subject_id, with_for_update=True)
        if alert is None or alert.acknowledged_at is not None or alert.escalated_at is not None:
            return
        alert.escalated_at = self._clock()
        alert.escalation_level = alert.escalation_level + 1
        AuditService.record(
            uow.session,
            actor_type="system",
            actor_id=None,
            action="emergency_alert.escalated",
            args={
                "alert_id": str(alert.id),
                "branch_id": str(alert.branch_id) if alert.branch_id else None,
                "sms": "not_connected",
            },
            result="OK",
            patient_id=alert.patient_id,
            latency_ms=None,
        )
        log.warning("emergency_alert_escalated", alert_id=str(alert.id), level=alert.escalation_level)
