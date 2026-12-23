"""When an AI bio draft was last issued for a doctor (E09-S05-AC3; data LLD 3.4 doctors; security review).

Expand revision, run as clinic_migrator with search_path set to the tenant schema (env.py).

1. doctors.bio_draft_issued_at timestamptz NULL: set when the guarded AI task hands an admin a bio draft. The
   draft itself changes nothing a patient sees: the AI-assisted mark is set only when a changed bio is saved
   afterwards, through the versioned edit and its second-person publish, and comes back with every later
   non-empty bio until someone removes the mark, which clears this column too. Nullable with no default, so
   adding it rewrites nothing.

Downgrade refuses, with counts only, while a doctor has a draft recorded (rule M-12; -x allow_data_loss=0045
overrides it: the older code then sets the mark when the draft is issued).

Revision ID: 0045
Revises: 0044
Create Date: 2026-12-24
"""

from collections.abc import Sequence

from alembic import op

from clinic.db.unfinished import step_by_step
from newtables import refuse_data_loss, target
from steps import Steps

revision: str = "0045"
down_revision: str | None = "0044"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None
PHASE = "expand"


def upgrade() -> None:
    where = target()
    with step_by_step(op.get_context(), where.schema, "upgrade", "0044", revision):
        steps = Steps(revision, "upgrade", where)
        steps.run(
            "added doctors.bio_draft_issued_at",
            "ALTER TABLE doctors ADD COLUMN IF NOT EXISTS bio_draft_issued_at timestamptz",
        )
    steps.report()


def downgrade() -> None:
    where = target()
    refuse_data_loss(revision, {"doctors": "bio_draft_issued_at IS NOT NULL"})
    with step_by_step(op.get_context(), where.schema, "downgrade", revision, "0044"):
        steps = Steps(revision, "downgrade", where)
        steps.run(
            "dropped doctors.bio_draft_issued_at",
            "ALTER TABLE doctors DROP COLUMN IF EXISTS bio_draft_issued_at",
        )
    steps.report()
