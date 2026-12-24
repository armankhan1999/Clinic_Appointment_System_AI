"""A cashless case keeps the payer's document checklist as it was when the case opened (E20-S09-AC1), and
every hospital has its estimate and insurance case numbers (data LLD 3.4 tenant_counters, 3.13).

Expand revision, run as clinic_migrator with search_path set to the tenant schema (env.py).

1. insurance_cases.checklist_doc jsonb NOT NULL DEFAULT '{"schema_version": 1}': the copy taken at creation,
   so a later change to the payer's checklist applies to later cases only. A constant default is stored in
   the catalog, so adding it rewrites no row; its size check is added NOT VALID, then validated.
2. tenant_counters rows `estimate` (EST) and `insurance_case` (INS) for every tenant that lacks them. The app
   role takes the next number but may not insert a counter (revision 0007), so they are made here, one tenant
   at a time (rule M-13).

Downgrade refuses, with counts only, while a case holds a checklist copy or a number was taken from either
counter (rule M-12; -x allow_data_loss=0054 overrides it), then removes the unused counters and the column.

Revision ID: 0054
Revises: 0053
Create Date: 2026-12-24
"""

from collections.abc import Sequence

from alembic import op
from sqlalchemy import text

from clinic.db.unfinished import step_by_step
from newtables import as_tenant, refuse_data_loss, target, tenant_ids
from steps import Steps

revision: str = "0054"
down_revision: str | None = "0053"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None
PHASE = "expand"

DEFAULT_DOC = """'{"schema_version": 1}'::jsonb"""
COUNTERS = (("estimate", "EST"), ("insurance_case", "INS"))
CHECKS = {
    "ck_insurance_cases_checklist_doc": (
        "insurance_cases",
        "CHECK (octet_length(checklist_doc::text) <= 65536)",
    )
}


def upgrade() -> None:
    where = target()
    with step_by_step(op.get_context(), where.schema, "upgrade", "0053", revision):
        steps = Steps(revision, "upgrade", where)
        steps.run(
            "added insurance_cases.checklist_doc",
            "ALTER TABLE insurance_cases ADD COLUMN IF NOT EXISTS checklist_doc jsonb NOT NULL "
            f"DEFAULT {DEFAULT_DOC}",
        )
        steps.add_checks(CHECKS)
    bind = op.get_bind()
    for tenant_id in tenant_ids(bind):
        with as_tenant(bind, tenant_id):
            for counter, prefix in COUNTERS:
                bind.execute(
                    text(
                        "INSERT INTO tenant_counters (tenant_id, counter, prefix) "
                        "VALUES (CAST(:tenant_id AS uuid), :counter, :prefix) "
                        "ON CONFLICT (tenant_id, counter) DO NOTHING"
                    ),
                    {"tenant_id": tenant_id, "counter": counter, "prefix": prefix},
                )
    steps.report()


def downgrade() -> None:
    where = target()
    names = ", ".join(f"'{counter}'" for counter, _ in COUNTERS)
    refuse_data_loss(
        revision,
        {
            "insurance_cases": f"checklist_doc <> {DEFAULT_DOC}",
            "tenant_counters": f"counter IN ({names}) AND next_value > 1",
        },
    )
    bind = op.get_bind()
    for tenant_id in tenant_ids(bind):
        with as_tenant(bind, tenant_id):
            bind.execute(text(f"DELETE FROM tenant_counters WHERE counter IN ({names}) AND next_value = 1"))  # noqa: S608  # constant names
    with step_by_step(op.get_context(), where.schema, "downgrade", revision, "0053"):
        steps = Steps(revision, "downgrade", where)
        steps.run(
            "dropped insurance_cases.checklist_doc",
            "ALTER TABLE insurance_cases DROP COLUMN IF EXISTS checklist_doc",
        )
    steps.report()
