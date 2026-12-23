"""Clinic answers wait for a second person before they are served (E10-S12-AC4; E10-S04-AC4; CTL-52).

Expand revision, run as clinic_migrator with search_path set to the tenant schema (env.py).

1. clinic_info.status text NOT NULL DEFAULT 'approved': a constant default, so adding it rewrites nothing and
   every answer that exists today, all of them served by Phase 1, is approved. A new entry is 'pending' and
   is not served until another staff member approves it.
2. clinic_info.pending_change jsonb: a change to an approved answer's topic or aliases, or its deletion,
   waiting for a second person; the approved values are served meanwhile. A text change waits as a draft
   in translation_strings (revision 0027).
3. clinic_info.proposed_by uuid, the staff member who proposed the new entry or the pending change, with its
   key to staff_users; the approver must be someone else.

Checks (rule M-5, added NOT VALID, then validated): the status values, a proposer exactly when something
waits, and pending_change an object.

Downgrade refuses, with counts only, while anything waits (overridden with -x allow_data_loss=0038), then
drops the checks, the key and the columns.

Revision ID: 0038
Revises: 0037
Create Date: 2026-12-23
"""

from collections.abc import Sequence

from alembic import op

from clinic.db.unfinished import step_by_step
from newtables import refuse_data_loss, target
from steps import Steps, tenant_key

revision: str = "0038"
down_revision: str | None = "0037"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None
PHASE = "expand"

PROPOSER = tenant_key("clinic_info", "proposed_by", "staff_users")
CHECKS = {
    "ck_clinic_info_status": ("clinic_info", "CHECK (status IN ('approved', 'pending'))"),
    "ck_clinic_info_proposal": (
        "clinic_info",
        "CHECK ((status = 'pending' OR pending_change IS NOT NULL) = (proposed_by IS NOT NULL))",
    ),
    "ck_clinic_info_pending_change": (
        "clinic_info",
        "CHECK (pending_change IS NULL OR jsonb_typeof(pending_change) = 'object')",
    ),
}


def upgrade() -> None:
    where = target()
    with step_by_step(op.get_context(), where.schema, "upgrade", "0037", revision):
        steps = Steps(revision, "upgrade", where)
        steps.run(
            "added clinic_info approval columns",
            "ALTER TABLE clinic_info ADD COLUMN IF NOT EXISTS status text NOT NULL DEFAULT 'approved'",
            "ALTER TABLE clinic_info ADD COLUMN IF NOT EXISTS pending_change jsonb",
            "ALTER TABLE clinic_info ADD COLUMN IF NOT EXISTS proposed_by uuid",
        )
        steps.add_foreign_keys([PROPOSER])
        steps.add_checks(CHECKS)
    steps.report()


def downgrade() -> None:
    where = target()
    refuse_data_loss(revision, {"clinic_info": "status = 'pending' OR pending_change IS NOT NULL"})
    with step_by_step(op.get_context(), where.schema, "downgrade", revision, "0037"):
        steps = Steps(revision, "downgrade", where)
        for name in reversed(CHECKS):
            steps.drop_constraint("clinic_info", name)
        steps.drop_constraint("clinic_info", PROPOSER.name)
        steps.run(
            "dropped clinic_info approval columns",
            "ALTER TABLE clinic_info DROP COLUMN IF EXISTS proposed_by",
            "ALTER TABLE clinic_info DROP COLUMN IF EXISTS pending_change",
            "ALTER TABLE clinic_info DROP COLUMN IF EXISTS status",
        )
    steps.report()
