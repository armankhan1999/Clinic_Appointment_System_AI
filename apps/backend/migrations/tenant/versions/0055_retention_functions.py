"""Retention: batched, hold-skipping deletion functions with the log floor (E02-S05-T01; data LLD 5.2).

Expand revision, run as clinic_migrator with search_path set to the tenant schema (env.py). Reserved first so
the other builders chain after it; the functions follow in the next commit.

Revision ID: 0055
Revises: 0054
Create Date: 2026-12-24
"""

from collections.abc import Sequence

from alembic import op

from clinic.db.unfinished import step_by_step
from newtables import target
from steps import Steps

revision: str = "0055"
down_revision: str | None = "0054"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None
PHASE = "expand"


def upgrade() -> None:
    where = target()
    with step_by_step(op.get_context(), where.schema, "upgrade", "0054", revision):
        steps = Steps(revision, "upgrade", where)
    steps.report()


def downgrade() -> None:
    where = target()
    with step_by_step(op.get_context(), where.schema, "downgrade", revision, "0054"):
        steps = Steps(revision, "downgrade", where)
    steps.report()
