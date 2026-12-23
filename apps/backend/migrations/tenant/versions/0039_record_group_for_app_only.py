"""record_group_for() is executable by the app role only (least privilege; data LLD 2.3).

Expand revision, run as clinic_migrator with search_path set to the tenant schema (env.py). Revision 0034
granted EXECUTE on record_group_for(uuid) to the app and maintenance roles. Only the app role calls it: the
registry, the person record and the staff booking read a branch's record group (patients/app/chain_record.py),
and every maintenance job purges or prunes rows without it (entrypoints/jobs.py). The maintenance role's
grant is revoked. No table changes.

Downgrade grants it back, as 0034 left it.

Revision ID: 0039
Revises: 0038
Create Date: 2026-12-23
"""

from collections.abc import Sequence

from alembic import op

from clinic.db.unfinished import step_by_step
from newtables import target
from steps import Steps

revision: str = "0039"
down_revision: str | None = "0038"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None
PHASE = "expand"

SIGNATURE = "record_group_for(uuid)"


def upgrade() -> None:
    where = target()
    s = where.schema
    with step_by_step(op.get_context(), s, "upgrade", "0038", revision):
        steps = Steps(revision, "upgrade", where)
        steps.run(
            "record_group_for for the app role only",
            f"REVOKE EXECUTE ON FUNCTION {s}.{SIGNATURE} FROM {where.roles.maintenance_role}",
        )
    steps.report()


def downgrade() -> None:
    where = target()
    s = where.schema
    with step_by_step(op.get_context(), s, "downgrade", revision, "0038"):
        steps = Steps(revision, "downgrade", where)
        steps.run(
            "record_group_for for the maintenance role again",
            f"GRANT EXECUTE ON FUNCTION {s}.{SIGNATURE} TO {where.roles.maintenance_role}",
        )
    steps.report()
