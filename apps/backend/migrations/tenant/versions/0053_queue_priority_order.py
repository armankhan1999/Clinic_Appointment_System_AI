"""When a queue token was moved up for priority (E13-S03-AC1; data LLD 3.6 queue_tokens; backend LLD 7.3
priority override).

Expand revision, run as clinic_migrator with search_path set to the tenant schema (env.py).

1. queue_tokens.prioritised_at timestamptz NULL: set by the front desk's priority override. Priority tokens
   are called in the order they were moved up (the call-order rule of E13-S01), so a later override never
   jumps one made earlier. Nullable with no default, so adding it rewrites nothing.

Downgrade refuses, with counts only, while a token holds a priority override time (rule M-12; -x
allow_data_loss=0053 overrides it).

Revision ID: 0053
Revises: 0052
Create Date: 2026-12-24
"""

from collections.abc import Sequence

from alembic import op

from clinic.db.unfinished import step_by_step
from newtables import refuse_data_loss, target
from steps import Steps

revision: str = "0053"
down_revision: str | None = "0052"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None
PHASE = "expand"


def upgrade() -> None:
    where = target()
    with step_by_step(op.get_context(), where.schema, "upgrade", "0052", revision):
        steps = Steps(revision, "upgrade", where)
        steps.run(
            "added queue_tokens.prioritised_at",
            "ALTER TABLE queue_tokens ADD COLUMN IF NOT EXISTS prioritised_at timestamptz",
        )
    steps.report()


def downgrade() -> None:
    where = target()
    refuse_data_loss(revision, {"queue_tokens": "prioritised_at IS NOT NULL"})
    with step_by_step(op.get_context(), where.schema, "downgrade", revision, "0052"):
        steps = Steps(revision, "downgrade", where)
        steps.run(
            "dropped queue_tokens.prioritised_at",
            "ALTER TABLE queue_tokens DROP COLUMN IF EXISTS prioritised_at",
        )
    steps.report()
