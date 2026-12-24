"""When a doctor's AI-assisted bio label was removed since the profile was last published (E09-S05-AC3; data
LLD 3.4 doctors; security review of the AI disclosure, 24 Dec 2026).

Expand revision, run as clinic_migrator with search_path set to the tenant schema (env.py).

1. doctors.bio_ai_unmarked_at timestamptz NULL: set when an edit removes the AI-assisted label, cleared when
   someone else publishes the profile. The publisher sees it, so a label removed to hide an AI draft is a
   decision of two people. Nullable with no default, so adding it rewrites nothing.

Downgrade refuses, with counts only, while a doctor has a removal waiting for publish (rule M-12; -x
allow_data_loss=0051 overrides it).

Revision ID: 0051
Revises: 0050
Create Date: 2026-12-24
"""

from collections.abc import Sequence

from alembic import op

from clinic.db.unfinished import step_by_step
from newtables import refuse_data_loss, target
from steps import Steps

revision: str = "0051"
down_revision: str | None = "0050"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None
PHASE = "expand"


def upgrade() -> None:
    where = target()
    with step_by_step(op.get_context(), where.schema, "upgrade", "0050", revision):
        steps = Steps(revision, "upgrade", where)
        steps.run(
            "added doctors.bio_ai_unmarked_at",
            "ALTER TABLE doctors ADD COLUMN IF NOT EXISTS bio_ai_unmarked_at timestamptz",
        )
    steps.report()


def downgrade() -> None:
    where = target()
    refuse_data_loss(revision, {"doctors": "bio_ai_unmarked_at IS NOT NULL"})
    with step_by_step(op.get_context(), where.schema, "downgrade", revision, "0050"):
        steps = Steps(revision, "downgrade", where)
        steps.run(
            "dropped doctors.bio_ai_unmarked_at",
            "ALTER TABLE doctors DROP COLUMN IF EXISTS bio_ai_unmarked_at",
        )
    steps.report()
