"""Feature follow-ups: the index of a branch's active appointments, and four eyes on an approved answer
(data LLD 4.1 rules M-3 to M-5; E01-S02-T01, E10-S12-T01).

Expand revision for release R1, run as clinic_migrator with search_path set to the tenant schema (env.py).
Both changes touch tables that hold rows, so they run step by step under the mark of clinic.db.unfinished:

1. ix_appointments_tenant_id_branch_id_start_time, built CONCURRENTLY: the appointments that still hold a
   slot, by branch and start, for the count of a branch's future bookings before it is deactivated
   (E01-S02-AC4). It is partial, so it stays small while finished and cancelled visits pile up beside it.
2. ck_translation_strings_answer_approver, added NOT VALID and then validated: an approved answer
   (E10-S12) is approved by someone other than its author. A row that breaks it stops the upgrade at the
   validation, with the step and SQLSTATE only.

Downgrade: drops both; no data is lost.

Revision ID: 0027
Revises: 0026
Create Date: 2026-12-20
"""

from collections.abc import Sequence

from alembic import op

from clinic.db.unfinished import step_by_step
from newtables import target
from steps import Steps

revision: str = "0027"
down_revision: str | None = "0026"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None
PHASE = "expand"

BRANCH_INDEX = "ix_appointments_tenant_id_branch_id_start_time"
BRANCH_KEY = (
    "(tenant_id, branch_id, start_time) "
    "WHERE status IN ('pending_payment', 'pending_his', 'booked', 'booked_pay_at_counter')"
)
APPROVER_CHECK = {
    "ck_translation_strings_answer_approver": (
        "translation_strings",
        "CHECK (kind <> 'answer' OR status <> 'approved' OR approved_by IS DISTINCT FROM created_by)",
    )
}


def upgrade() -> None:
    where = target()
    with step_by_step(op.get_context(), where.schema, "upgrade", "0026", revision):
        steps = Steps(revision, "upgrade", where)
        steps.build_index(BRANCH_INDEX, "appointments", BRANCH_KEY)
        steps.add_checks(APPROVER_CHECK)
    steps.report()


def downgrade() -> None:
    where = target()
    with step_by_step(op.get_context(), where.schema, "downgrade", revision, "0026"):
        steps = Steps(revision, "downgrade", where)
        for name, (table, _) in APPROVER_CHECK.items():
            steps.drop_constraint(table, name)
        steps.drop_index(BRANCH_INDEX)
    steps.report()
