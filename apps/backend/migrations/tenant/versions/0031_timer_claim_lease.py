"""Timer claim lease: claimed timers whose run never finished are found again (backend LLD 8.5; data LLD 3.17;
P4-S08-T02).

Expand revision, run as clinic_migrator with search_path set to the tenant schema (env.py). No table changes.

`timers.fire_due` claims a due timer and sends the event that runs it. When that event is lost (the local
queue loses what it holds when its process ends) or its message ends in the dead-letter queue, the row stays
`claimed` and nothing would ever run it. fire_due now also claims again, oldest claim first, a timer claimed
more than TIMER_LEASE_SECONDS ago (default 900), and marks it `failed` instead once it has been tried three
times, for a person to look at.

1. ix_scheduled_jobs_claimed, built CONCURRENTLY: (claimed_at) WHERE status = 'claimed', which finds the
   expired claims without reading the timers that are done. It is partial, so it holds only the rows in
   flight.

Downgrade drops it; no data is lost.

Revision ID: 0031
Revises: 0030
Create Date: 2026-12-21
"""

from collections.abc import Sequence

from alembic import op

from clinic.db.unfinished import step_by_step
from newtables import target
from steps import Steps

revision: str = "0031"
down_revision: str | None = "0030"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None
PHASE = "expand"

CLAIMED_INDEX = "ix_scheduled_jobs_claimed"
CLAIMED_KEY = "(claimed_at) WHERE status = 'claimed'"


def upgrade() -> None:
    where = target()
    with step_by_step(op.get_context(), where.schema, "upgrade", "0030", revision):
        steps = Steps(revision, "upgrade", where)
        steps.build_index(CLAIMED_INDEX, "scheduled_jobs", CLAIMED_KEY)
    steps.report()


def downgrade() -> None:
    where = target()
    with step_by_step(op.get_context(), where.schema, "downgrade", revision, "0030"):
        steps = Steps(revision, "downgrade", where)
        steps.drop_index(CLAIMED_INDEX)
    steps.report()
