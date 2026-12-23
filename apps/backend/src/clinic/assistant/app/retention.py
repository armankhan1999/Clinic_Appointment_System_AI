"""The daily checkpoint prune (E10-S08-T05; HLD RET-AI: checkpoints are kept 30 days for handoff context).

Runs per tenant as the maintenance role, in the tenant's unit of work, through revision 0037's
`prune_checkpoints`: batches of at most BATCH threads, a busy thread skipped rather than waited on. A failed
run is recorded in `platform.job_runs` and retried by the queue; the rows deleted are the run's count.
"""

from datetime import UTC, datetime, timedelta
from typing import Final

from opentelemetry import metrics
from sqlalchemy import Integer, func, select
from sqlalchemy.ext.asyncio import AsyncSession

from clinic.shared.db import UnitOfWork

CHECKPOINTS_KEPT: Final = timedelta(days=30)
BATCH: Final = 500
MAX_BATCHES: Final = 20  # at most 10,000 threads a night; the rest wait for the next run

_pruned = metrics.get_meter(__name__).create_counter(
    "assistant_checkpoint_threads_pruned_total", description="Conversation threads whose checkpoints aged out"
)


def _schema(session: AsyncSession) -> str:
    """The tenant schema the session's engine maps tables to; a function call needs it spelled out."""
    return str(session.get_bind().get_execution_options()["schema_translate_map"][None])


async def delete_checkpoint_thread(session: AsyncSession, thread_id: str) -> None:
    """Erasure of one conversation's checkpoints (E10-S08-T01): maintenance role, this tenant only."""
    await session.execute(select(getattr(func, _schema(session)).delete_checkpoint_thread(thread_id)))


async def prune_checkpoints(uow: UnitOfWork, now: datetime) -> int:
    # LangGraph writes each checkpoint's 'ts' with datetime.isoformat() in UTC, so text order is time order.
    idle_before = (now - CHECKPOINTS_KEPT).astimezone(UTC).isoformat()
    total = 0
    for _ in range(MAX_BATCHES):
        call = getattr(func, _schema(uow.session)).prune_checkpoints(idle_before, BATCH, type_=Integer())
        pruned: int = (await uow.session.execute(select(call))).scalar_one()
        total += pruned
        if pruned < BATCH:
            break
    _pruned.add(total)
    return total
