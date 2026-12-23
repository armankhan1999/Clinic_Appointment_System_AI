"""Who entered a doctor's registration number (E09-S01-AC3 segregation of duties; data LLD 3.4 doctors).

Expand revision, run as clinic_migrator with search_path set to the tenant schema (env.py).

The person who checks a registration number on the public register must not be the person who typed it. The
last profile editor is not enough to know that: someone may change the number and another person then edit the
bio. So the doctor row records who last changed a registration field.

1. doctors.registration_entered_by: nullable, so adding it rewrites nothing. Rows from before this revision
   have NULL: nobody is known to have entered their number, and the service refuses to record a check of it
   until someone enters it again.
2. fk_doctors_registration_entered_by -> staff_users (tenant_id, id), added NOT VALID, then validated (M-5).
3. ck_doctors_registration_checker: the checker is never the person who entered the number, also for a write
   that does not go through the service. Every existing row passes, as none has an entered_by yet.

Downgrade refuses, with counts only, while a row records who entered its number (overridden with
-x allow_data_loss=0036; the column then goes, and the service of the older code checks against the last
editor again).

Revision ID: 0036
Revises: 0035
Create Date: 2026-12-23
"""

from collections.abc import Sequence

from alembic import op

from clinic.db.unfinished import step_by_step
from newtables import refuse_data_loss, target
from steps import Steps, tenant_key

revision: str = "0036"
down_revision: str | None = "0035"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None
PHASE = "expand"

CHECKER = {
    "ck_doctors_registration_checker": (
        "doctors",
        "CHECK (registration_checked_by IS NULL "
        "OR registration_checked_by IS DISTINCT FROM registration_entered_by)",
    )
}


def upgrade() -> None:
    where = target()
    with step_by_step(op.get_context(), where.schema, "upgrade", "0035", revision):
        steps = Steps(revision, "upgrade", where)
        steps.run(
            "added doctors.registration_entered_by",
            "ALTER TABLE doctors ADD COLUMN IF NOT EXISTS registration_entered_by uuid",
        )
        steps.add_foreign_keys([tenant_key("doctors", "registration_entered_by", "staff_users")])
        steps.add_checks(CHECKER)
    steps.report()


def downgrade() -> None:
    where = target()
    refuse_data_loss(revision, {"doctors": "registration_entered_by IS NOT NULL"})
    with step_by_step(op.get_context(), where.schema, "downgrade", revision, "0035"):
        steps = Steps(revision, "downgrade", where)
        steps.drop_constraint("doctors", "ck_doctors_registration_checker")
        steps.drop_constraint("doctors", "fk_doctors_registration_entered_by")
        steps.run(
            "dropped doctors.registration_entered_by",
            "ALTER TABLE doctors DROP COLUMN IF EXISTS registration_entered_by",
        )
    steps.report()
