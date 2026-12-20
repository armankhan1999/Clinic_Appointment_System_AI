"""Record groups per branch and the per-patient list across branches (E01-S07-T01; data LLD 3.5).

Expand revision, run as clinic_migrator with search_path set to the tenant schema (env.py). No table changes.

A chain keeps one patient record per phone within a record group (`ux_account_holders_tenant_phone` on
tenant_id, record_group, phone_bidx; revision 0013). Until the chain's DPO confirms the legal basis, the
clinic_settings key `share_patient_record_across_branches` is off and each legal entity is its own group.

1. record_group_for(branch_id): the branch's legal_entity_code while sharing is off (the default), 'default'
   when it is on. SECURITY INVOKER, so row-level security limits both reads to the caller's tenant; NULL for a
   branch the caller cannot see. Executable by the app and maintenance roles only.
2. ix_appointments_tenant_id_patient_id_start_time, built CONCURRENTLY: the patient's appointments at every
   branch, newest first, for the staff patient view (E01-S07-AC3).

Downgrade drops both. No data is lost.

Revision ID: 0034
Revises: 0033
Create Date: 2026-12-21
"""

from collections.abc import Sequence

from alembic import op

from clinic.db.unfinished import step_by_step
from newtables import target
from steps import Steps

revision: str = "0034"
down_revision: str | None = "0033"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None
PHASE = "expand"

PATIENT_LIST = "ix_appointments_tenant_id_patient_id_start_time"
PATIENT_LIST_KEY = "(tenant_id, patient_id, start_time)"
SIGNATURE = "record_group_for(uuid)"
FUNCTION = """
CREATE OR REPLACE FUNCTION {s}.record_group_for(p_branch_id uuid) RETURNS text
LANGUAGE sql STABLE SECURITY INVOKER PARALLEL SAFE SET search_path = '' AS $fn$
    SELECT CASE
        WHEN coalesce(
            (SELECT (c.settings_doc ->> 'share_patient_record_across_branches')::boolean
             FROM {s}.clinic_settings c WHERE c.tenant_id = {s}.current_tenant_id()),
            false
        ) THEN 'default'
        ELSE (SELECT b.legal_entity_code FROM {s}.branches b
              WHERE b.tenant_id = {s}.current_tenant_id() AND b.id = p_branch_id)
    END
$fn$
"""


def upgrade() -> None:
    where = target()
    s = where.schema
    with step_by_step(op.get_context(), s, "upgrade", "0033", revision):
        steps = Steps(revision, "upgrade", where)
        steps.run(
            "record_group_for",
            FUNCTION.format(s=s),
            f"REVOKE ALL ON FUNCTION {s}.{SIGNATURE} FROM PUBLIC",
            f"GRANT EXECUTE ON FUNCTION {s}.{SIGNATURE} TO {where.writers}",
        )
        steps.build_index(PATIENT_LIST, "appointments", PATIENT_LIST_KEY)
    steps.report()


def downgrade() -> None:
    where = target()
    with step_by_step(op.get_context(), where.schema, "downgrade", revision, "0033"):
        steps = Steps(revision, "downgrade", where)
        steps.drop_index(PATIENT_LIST)
        steps.run("record_group_for", f"DROP FUNCTION IF EXISTS {where.schema}.{SIGNATURE}")
    steps.report()
