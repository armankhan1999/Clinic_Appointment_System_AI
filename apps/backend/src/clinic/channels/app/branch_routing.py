"""The central queue for chats that have not chosen a branch (E01-S06-AC2; backend LLD 9.4).

A chain-wide number cannot tell which branch a patient means until they say so. A handoff from such a chat
goes to the work queue the tenant setting `handoff.central_queue_id` names: an active queue of no branch.
The ticket keeps no branch, which the console shows as 'Branch not chosen', and staff move it to a branch
once they know (POST /tickets/{id}/move). With no central queue set, the ticket is still shown to every
desk that may settle tickets (services/staff_ops.py).
"""

from uuid import UUID

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from clinic.channels.infra.models import WorkQueue
from clinic.db.models import ClinicSettings
from clinic.platform.domain.settings import CENTRAL_QUEUE, get_path


async def usable_central_queue(session: AsyncSession, queue_id: UUID) -> bool:
    """An active queue of this tenant that belongs to no branch."""
    found = await session.scalar(
        select(WorkQueue.id).where(
            WorkQueue.id == queue_id, WorkQueue.branch_id.is_(None), WorkQueue.status == "active"
        )
    )
    return found is not None


async def central_queue_id(session: AsyncSession) -> UUID | None:
    """The tenant's central queue, or None when none is set or it was switched off since."""
    stored = get_path(await session.scalar(select(ClinicSettings.settings_doc)) or {}, CENTRAL_QUEUE)
    if not isinstance(stored, str):
        return None
    try:
        queue_id = UUID(stored)
    except ValueError:
        return None
    return queue_id if await usable_central_queue(session, queue_id) else None
