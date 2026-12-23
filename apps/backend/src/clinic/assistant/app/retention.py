"""The daily checkpoint prune (E10-S08-T05; HLD RET-AI: checkpoints are kept 30 days for handoff context).

Runs per tenant as the maintenance role, in the tenant's unit of work, through revision 0037's
`prune_checkpoints`: batches of at most BATCH threads, a busy thread skipped rather than waited on. A failed
run is recorded in `platform.job_runs` and retried by the queue; the rows deleted are the run's count.
"""

from datetime import UTC, datetime, timedelta
from typing import Final

from opentelemetry import metrics
from sqlalchemy import text

from clinic.shared.db import UnitOfWork

CHECKPOINTS_KEPT: Final = timedelta(days=30)
BATCH: Final = 500
MAX_BATCHES: Final = 20  # at most 10,000 threads a night; the rest wait for the next run

_pruned = metrics.get_meter(__name__).create_counter(
    "assistant_checkpoint_threads_pruned_total", description="Conversation threads whose checkpoints aged out"
)


async def prune_checkpoints(uow: UnitOfWork, now: datetime) -> int:
    # LangGraph writes each checkpoint's 'ts' with datetime.isoformat() in UTC, so text order is time order.
    idle_before = (now - CHECKPOINTS_KEPT).astimezone(UTC).isoformat()
    total = 0
    for _ in range(MAX_BATCHES):
        pruned = (
            await uow.session.execute(
                text("SELECT prune_checkpoints(:idle_before, :batch)"),
                {"idle_before": idle_before, "batch": BATCH},
            )
        ).scalar_one()
        total += pruned
        if pruned < BATCH:
            break
    _pruned.add(total)
    return total
