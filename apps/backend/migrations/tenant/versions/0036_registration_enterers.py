"""Who entered a doctor's registration values (E09-S01-AC3 segregation of duties; data LLD 3.4 doctors).

Expand revision, run as clinic_migrator with search_path set to the tenant schema (env.py).

The person who checks a registration on the public register must not be anyone who entered one of its
stored values. Neither the last profile editor nor the last person to touch a registration field is enough:
X may type the number and Y then change only the council. So the doctor row keeps everyone who changed a
registration field since the last check, and a recorded check empties the list.

1. doctors.registration_enterers uuid[] NOT NULL DEFAULT '{}': a constant default, so adding it rewrites
   nothing. Rows from before this revision have an empty list: nobody is known to have entered their values,
   and the service refuses to record a check until someone enters them again.
2. ck_doctors_registration_checker: the checker is never in the list, also for a write that does not go
   through the service. Every existing row passes, as every list is empty.

Downgrade refuses, with counts only, while a row's list names anyone (overridden with
-x allow_data_loss=0036; the older code then checks against the last editor only).

Revision ID: 0036
Revises: 0035
Create Date: 2026-12-23
"""

from collections.abc import Sequence

from alembic import op

from clinic.db.unfinished import step_by_step
from newtables import refuse_data_loss, target
from steps import Steps

revision: str = "0036"
down_revision: str | None = "0035"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None
PHASE = "expand"

CHECKER = {
    "ck_doctors_registration_checker": (
        "doctors",
        "CHECK (registration_checked_by IS NULL "
        "OR NOT (registration_checked_by = ANY (registration_enterers)))",
    )
}


def upgrade() -> None:
    where = target()
    with step_by_step(op.get_context(), where.schema, "upgrade", "0035", revision):
        steps = Steps(revision, "upgrade", where)
        steps.run(
            "added doctors.registration_enterers",
            "ALTER TABLE doctors ADD COLUMN IF NOT EXISTS registration_enterers uuid[] NOT NULL "
            "DEFAULT '{}'::uuid[]",
        )
        steps.add_checks(CHECKER)
    steps.report()


def downgrade() -> None:
    where = target()
    refuse_data_loss(revision, {"doctors": "cardinality(registration_enterers) > 0"})
    with step_by_step(op.get_context(), where.schema, "downgrade", revision, "0035"):
        steps = Steps(revision, "downgrade", where)
        steps.drop_constraint("doctors", "ck_doctors_registration_checker")
        steps.run(
            "dropped doctors.registration_enterers",
            "ALTER TABLE doctors DROP COLUMN IF EXISTS registration_enterers",
        )
    steps.report()
