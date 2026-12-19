"""Deletes the messaging bookkeeping that no delivery needs any more (backend LLD 8.5; data LLD 3.17).

The jobs `outbox.purge` and `consumed_events.purge` run as clinic_maintenance, once a day for each tenant.
"""

from datetime import datetime, timedelta
from typing import Final

from clinic.db.models import ConsumedEvent, OutboxEvent
from clinic.shared.db import UnitOfWork
from clinic.shared.db.purge import delete_old

PUBLISHED_KEPT: Final = timedelta(days=7)
# A day after the last moment at which a second copy of a handled event can still arrive. One copy may be
# handled while another fails, so the other can spend 4 days in its queue, 14 in the dead-letter queue and,
# sent back by an operator, 4 more in its queue (LLD 8.4, 8.7). Without its row it would be handled twice.
CONSUMED_KEPT: Final = timedelta(days=4 + 14 + 4 + 1)


async def purge_outbox(uow: UnitOfWork, now: datetime) -> int:
    """An event that is not published yet is never old."""
    return await delete_old(uow.session, OutboxEvent, OutboxEvent.published_at < now - PUBLISHED_KEPT)


async def purge_consumed(uow: UnitOfWork, now: datetime) -> int:
    return await delete_old(uow.session, ConsumedEvent, ConsumedEvent.consumed_at < now - CONSUMED_KEPT)
