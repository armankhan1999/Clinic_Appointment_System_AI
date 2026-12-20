"""Counts the patient messages waiting for one channel (E03-S10-AC3).

Telegram is the only channel this release queues messages for: appointment reminders and clinic notices
(Phase 1). WhatsApp, SMS and email messages are queued by the channel adapters of E03 when they land; until
then nothing waits for those channels, so their count is truly zero.
"""

from collections.abc import Sequence
from typing import Final
from uuid import UUID

from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from clinic.db.models import Appointment, Notification, Reminder

QUEUED_BY_CHANNEL: Final = frozenset({"telegram"})


class SqlQueuedMessages:
    async def count(self, session: AsyncSession, channel: str, branch_ids: Sequence[UUID] | None) -> int:
        if channel not in QUEUED_BY_CHANNEL:
            return 0
        total = 0
        for table in (Reminder, Notification):
            query = (
                select(func.count())
                .select_from(table)
                .join(Appointment, Appointment.id == table.appointment_id)
                .where(table.status == "pending")
            )
            if branch_ids is not None:
                query = query.where(Appointment.branch_id.in_(list(branch_ids)))
            total += int(await session.scalar(query) or 0)
        return total
