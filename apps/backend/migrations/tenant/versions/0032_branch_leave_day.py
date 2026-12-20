"""Leave per branch: one whole-day leave per doctor, day and branch (E01-S04-T03; data LLD 3.3 doctor_leaves).

Expand revision, run as clinic_migrator with search_path set to the tenant schema (env.py). No table changes.

A leave names one branch or, with branch_id NULL, every branch. ux_doctor_leaves_full_day allowed one
whole-day leave per doctor and day, so a doctor could not be on leave at two branches separately on the same
day. The new key adds the branch, with NULLS NOT DISTINCT so two all-branch leaves on one day still collide.
That an all-branch leave and a branch leave may not share a day cannot be a unique key; the leave service
refuses it under the doctor row lock that every leave change takes.

1. ux_doctor_leaves_branch_day, built CONCURRENTLY: (tenant_id, doctor_id, leave_date, branch_id)
   NULLS NOT DISTINCT WHERE from_time IS NULL.
2. ux_doctor_leaves_full_day dropped CONCURRENTLY once the new key holds.

Downgrade rebuilds ux_doctor_leaves_full_day and drops the new key; it stops, and changes nothing, while a
doctor has leave at two branches on one day (remove one of them first). No data is lost.

Revision ID: 0032
Revises: 0031
Create Date: 2026-12-21
"""

from collections.abc import Sequence

from alembic import op

from clinic.db.unfinished import step_by_step
from newtables import target
from steps import Steps

revision: str = "0032"
down_revision: str | None = "0031"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None
PHASE = "expand"

BRANCH_DAY = "ux_doctor_leaves_branch_day"
BRANCH_DAY_KEY = "(tenant_id, doctor_id, leave_date, branch_id) NULLS NOT DISTINCT WHERE from_time IS NULL"
FULL_DAY = "ux_doctor_leaves_full_day"
FULL_DAY_KEY = "(tenant_id, doctor_id, leave_date) WHERE from_time IS NULL"


def upgrade() -> None:
    where = target()
    with step_by_step(op.get_context(), where.schema, "upgrade", "0031", revision):
        steps = Steps(revision, "upgrade", where)
        steps.build_index(BRANCH_DAY, "doctor_leaves", BRANCH_DAY_KEY, unique=True)
        steps.drop_index(FULL_DAY)
    steps.report()


def downgrade() -> None:
    where = target()
    with step_by_step(op.get_context(), where.schema, "downgrade", revision, "0031"):
        steps = Steps(revision, "downgrade", where)
        steps.build_index(FULL_DAY, "doctor_leaves", FULL_DAY_KEY, unique=True)
        steps.drop_index(BRANCH_DAY)
    steps.report()
