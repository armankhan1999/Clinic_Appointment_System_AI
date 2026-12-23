"""Audit and security log retention is never shorter than 365 days, even when the service is bypassed
(E02-S01-AC2, E02-S05-AC4, NFR-PRIV-2; data LLD 3.15 retention_policies, 5.1 RC-AUDIT and RC-SEC).

Expand revision, run as clinic_migrator with search_path set to the tenant schema (env.py).

1. ck_retention_policies_log_floor is added NOT VALID and then validated (Steps.add_checks, rule M-5), so no
   row is rewritten and writers wait at most for the short validation lock. The API refuses the same periods
   first with 422 RETENTION_BELOW_MINIMUM and names the floor; platform.retention_classes (p012) holds every
   class's floor for it.

Downgrade drops the check; no row changes.

Revision ID: 0044
Revises: 0043
Create Date: 2026-12-23
"""

from collections.abc import Sequence

from alembic import op

from clinic.db.unfinished import step_by_step
from newtables import target
from steps import Steps

revision: str = "0044"
down_revision: str | None = "0043"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None
PHASE = "expand"

FLOOR = {
    "ck_retention_policies_log_floor": (
        "retention_policies",
        "CHECK (period_days >= 365 OR (retention_class_code NOT IN ('RC-AUDIT', 'RC-SEC') "
        "AND data_category NOT IN ('audit_log', 'security_log')))",
    )
}


def upgrade() -> None:
    where = target()
    with step_by_step(op.get_context(), where.schema, "upgrade", "0043", revision):
        steps = Steps(revision, "upgrade", where)
        steps.add_checks(FLOOR)
    steps.report()


def downgrade() -> None:
    where = target()
    with step_by_step(op.get_context(), where.schema, "downgrade", revision, "0043"):
        steps = Steps(revision, "downgrade", where)
        steps.drop_constraint("retention_policies", "ck_retention_policies_log_floor")
    steps.report()
