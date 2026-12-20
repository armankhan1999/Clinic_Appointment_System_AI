"""A family member's full name may be 2 to 100 characters (E06-S02-AC2; data LLD 3.5).

Phase 1 capped `patients.full_name` at 60 (ck_patients_full_name, 0001). The check gets its wider definition
step by step: the new rule is added under a stand-in name NOT VALID, validated, and then takes the old name in
the transaction that drops the old rule, so the table is never without one. Digits stay refused. The bot and
the desk still cut names at 60 in the service (`domain/patients.normalise_name`).

Downgrade: refuses, with a count only, while any name is longer than 60 characters, and never shortens one. No
flag overrides this: a shortened name would be a wrong record.

Revision ID: 0030
Revises: 0028
Create Date: 2026-12-20
"""

from collections.abc import Sequence

from alembic import op

from clinic.db.unfinished import step_by_step
from newtables import count_rows, target
from steps import Steps

revision: str = "0030"
down_revision: str | None = "0028"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

WIDER = {
    "ck_patients_full_name": (
        "patients",
        "CHECK (full_name IS NULL OR (char_length(full_name) BETWEEN 2 AND 100 AND full_name !~ '[0-9]'))",
    )
}
PHASE1 = {
    "ck_patients_full_name": (
        "patients",
        "CHECK (full_name IS NULL OR (char_length(full_name) BETWEEN 2 AND 60 AND full_name !~ '[0-9]'))",
    )
}


def upgrade() -> None:
    where = target()
    with step_by_step(op.get_context(), where.schema, "upgrade", "0023", revision):
        steps = Steps(revision, "upgrade", where)
        steps.replace_checks(WIDER)
    steps.report()


def downgrade() -> None:
    where = target()
    longer = count_rows(op.get_bind(), {"patients": "char_length(full_name) > 60"})
    if longer:
        raise RuntimeError(
            f"0030 downgrade refused: {longer['patients']} patient name(s) are longer than 60 characters, "
            "which Phase 1 does not allow. Names are never shortened; no flag overrides this."
        )
    with step_by_step(op.get_context(), where.schema, "downgrade", revision, "0023"):
        steps = Steps(revision, "downgrade", where)
        steps.replace_checks(PHASE1)
    steps.report()
