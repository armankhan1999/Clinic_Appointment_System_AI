"""The staff emergency alert of a chat (E10-S02-T02; backend LLD 9.4 step 1, 8.2 evt-emergency_detected).

One `emergency_alerts` row per conversation and branch per 10 minutes, as Phase 1 (`services/alerts.py`),
carrying the phrase id and never the message. The alert, its `emergency.detected` event and the audit row
`assistant.emergency_detected` are written in the caller's unit of work, so all three exist or none does.
"""

import uuid
from datetime import datetime, timedelta
from typing import Final

import structlog
from sqlalchemy import select

from clinic.channels.app.escalation import schedule_escalation
from clinic.channels.infra.models import Conversation
from clinic.db.models import EmergencyAlert
from clinic.shared.db.unit_of_work import UnitOfWork
from clinic.shared.events import EMERGENCY_DETECTED
from clinic.shared.outbox import DomainEvent
from clinic.shared.ports import AuditEntry, AuditWriter

log = structlog.get_logger(__name__)

DEDUPLICATION_WINDOW: Final = timedelta(minutes=10)


async def raise_emergency(
    uow: UnitOfWork,
    audit: AuditWriter,
    conversation: Conversation,
    phrase_code: str,
    *,
    now: datetime,
) -> uuid.UUID | None:
    """The new alert's id, or None when this chat raised one in this branch within the last 10 minutes."""
    session = uow.session
    recent = await session.scalar(
        select(EmergencyAlert.id)
        .where(
            EmergencyAlert.conversation_id == conversation.id,
            EmergencyAlert.branch_id.is_not_distinct_from(conversation.branch_id),
            EmergencyAlert.created_at > now - DEDUPLICATION_WINDOW,
        )
        .limit(1)
    )
    if recent is not None:
        log.info("emergency_alert_deduplicated", conversation_id=str(conversation.id))
        return None
    alert_id = uuid.uuid7()
    session.add(
        EmergencyAlert(
            id=alert_id,
            conversation_id=conversation.id,
            branch_id=conversation.branch_id,
            patient_id=conversation.patient_id,
            account_holder_id=conversation.account_holder_id,
            trigger="phrase_match",
            matched_phrase_code=phrase_code,
            created_at=now,
        )
    )
    await schedule_escalation(uow, alert_id, conversation.branch_id, now)  # E01-S06-AC3
    uow.outbox.add(
        DomainEvent.of(
            EMERGENCY_DETECTED, alert_id, {"alert_id": alert_id, "conversation_id": conversation.id}
        )
    )
    audit.write(
        session,
        AuditEntry(
            action="assistant.emergency_detected",
            entity_type="emergency_alert",
            entity_id=str(alert_id),
            patient_id=conversation.patient_id,
            branch_id=conversation.branch_id,
            args={"conversation_id": str(conversation.id), "phrase_id": phrase_code},
        ),
    )
    log.warning("emergency_alert_raised", alert_id=str(alert_id), phrase_id=phrase_code)
    return alert_id
