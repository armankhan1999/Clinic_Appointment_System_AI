"""Who entered a doctor's name and registration, and who edited the profile (E09-S01-AC1, AC3; data LLD 3.4).

Expand revision, run as clinic_migrator with search_path set to the tenant schema (env.py). Changed in place
before any database had it (dev at 0006), after the security review.

Nobody may approve what they entered or edited:

1. name_entered_by, registration_council_entered_by, registration_number_entered_by, hpr_id_entered_by: who
   last entered the name (the check vouches for it together with the number) and each registration value.
   Each is replaced only when its own value changes and is never cleared by a check, so X who typed the
   number cannot check it after Y checked it once and Z later changed only the council. Nullable, with keys
   to staff_users added NOT VALID and then validated (rule M-5). A registration value with no enterer (rows
   from before this revision) cannot be checked until someone enters it again. name_entered_by is backfilled
   per tenant in keyset batches (rules M-9, M-13): the staff actor of the doctor's latest doctor.create or
   doctor.update audit row that set the name, else created_by. Where neither is known the check refuses
   everyone in those audit rows instead (DoctorProfiles.check_registration).
2. profile_editors uuid[] NOT NULL DEFAULT '{}': everyone who edited the profile since it was last published.
   None of them may publish; a publish empties it, since it approves the whole current profile. A constant
   default, so adding it rewrites nothing.
3. ck_doctors_registration_checker: the checker is none of the four enterers, also for a write that does
   not go through the service (0011's ck_doctors_registration_check already keeps the last editor out).
   ck_doctors_publisher_not_editor: a published profile's publisher is not in profile_editors. Every
   existing row passes: the new columns are NULL or empty.

Downgrade refuses, with counts only, while a row names a registration enterer or an editor (overridden with
-x allow_data_loss=0036; the older code then compares with the last editor only). name_entered_by does not
count: every name entry writes one of those audit rows, so the next upgrade rebuilds it.

Revision ID: 0036
Revises: 0035
Create Date: 2026-12-23
"""

from collections.abc import Sequence

from alembic import op

from batching import Backfill, run_backfill
from clinic.db.unfinished import step_by_step
from newtables import refuse_data_loss, target, tenant_ids
from steps import Steps, tenant_key

revision: str = "0036"
down_revision: str | None = "0035"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None
PHASE = "expand"

ENTERERS = (
    "name_entered_by",
    "registration_council_entered_by",
    "registration_number_entered_by",
    "hpr_id_entered_by",
)
REGISTRATION_ENTERERS = ENTERERS[1:]
# The staff user who last entered the name: the actor of the latest audit row that created the doctor or
# sent its name in the doctor's details (Phase 1 AdminService), else created_by. Joined to staff_users so the
# key holds. The same expression in both statements.
NAME_ENTERERS = Backfill(
    name="doctors_name_entered_by",
    table="doctors",
    key="id",
    statement="""
WITH known AS (
    SELECT d.id, COALESCE(
        (SELECT s.id FROM audit_log a
           JOIN staff_users s ON s.tenant_id = a.tenant_id AND CAST(s.id AS text) = a.actor_id
          WHERE a.tenant_id = d.tenant_id AND a.actor_type = 'staff'
            AND a.args_json ->> 'doctor_id' = CAST(d.id AS text)
            AND (a.action = 'doctor.create'
                 OR (a.action = 'doctor.update' AND a.args_json -> 'fields' @> CAST('["name"]' AS jsonb)))
          ORDER BY a.ts DESC, a.id DESC LIMIT 1),
        (SELECT s.id FROM staff_users s
          WHERE s.tenant_id = d.tenant_id AND s.id = d.created_by)) AS entered_by
      FROM doctors d
     WHERE d.id = ANY(:keys) AND d.tenant_id = CAST(:tenant_id AS uuid) AND d.name_entered_by IS NULL
)
UPDATE doctors SET name_entered_by = known.entered_by
  FROM known
 WHERE doctors.id = known.id AND known.entered_by IS NOT NULL""",
    remaining="""
SELECT count(*) FROM doctors d
 WHERE d.tenant_id = CAST(:tenant_id AS uuid) AND d.name_entered_by IS NULL
   AND COALESCE(
        (SELECT s.id FROM audit_log a
           JOIN staff_users s ON s.tenant_id = a.tenant_id AND CAST(s.id AS text) = a.actor_id
          WHERE a.tenant_id = d.tenant_id AND a.actor_type = 'staff'
            AND a.args_json ->> 'doctor_id' = CAST(d.id AS text)
            AND (a.action = 'doctor.create'
                 OR (a.action = 'doctor.update' AND a.args_json -> 'fields' @> CAST('["name"]' AS jsonb)))
          ORDER BY a.ts DESC, a.id DESC LIMIT 1),
        (SELECT s.id FROM staff_users s
          WHERE s.tenant_id = d.tenant_id AND s.id = d.created_by)) IS NOT NULL""",
)
CHECKS = {
    "ck_doctors_registration_checker": (
        "doctors",
        "CHECK (registration_checked_by IS NULL OR ("
        + " AND ".join(f"registration_checked_by IS DISTINCT FROM {column}" for column in ENTERERS)
        + "))",
    ),
    "ck_doctors_publisher_not_editor": (
        "doctors",
        "CHECK (profile_published_by IS NULL OR NOT (profile_published_by = ANY (profile_editors)))",
    ),
}


def upgrade() -> None:
    where = target()
    with step_by_step(op.get_context(), where.schema, "upgrade", "0035", revision):
        steps = Steps(revision, "upgrade", where)
        steps.run(
            "added doctors enterers and profile_editors",
            *(f"ALTER TABLE doctors ADD COLUMN IF NOT EXISTS {column} uuid" for column in ENTERERS),
            "ALTER TABLE doctors ADD COLUMN IF NOT EXISTS profile_editors uuid[] NOT NULL "
            "DEFAULT '{}'::uuid[]",
        )
        steps.add_foreign_keys([tenant_key("doctors", column, "staff_users") for column in ENTERERS])
        steps.add_checks(CHECKS)
        for tenant_id in tenant_ids(op.get_bind()):
            run_backfill(
                op.get_bind(), NAME_ENTERERS, tenant_id=tenant_id, parameters={"tenant_id": tenant_id}
            )
    steps.report()


def downgrade() -> None:
    where = target()
    refuse_data_loss(
        revision,
        {
            "doctors": " OR ".join(
                [
                    *(f"{column} IS NOT NULL" for column in REGISTRATION_ENTERERS),
                    "cardinality(profile_editors) > 0",
                ]
            )
        },
    )
    with step_by_step(op.get_context(), where.schema, "downgrade", revision, "0035"):
        steps = Steps(revision, "downgrade", where)
        for name in CHECKS:
            steps.drop_constraint("doctors", name)
        for column in ENTERERS:
            steps.drop_constraint("doctors", f"fk_doctors_{column}")
        steps.run(
            "dropped doctors enterers and profile_editors",
            *(
                f"ALTER TABLE doctors DROP COLUMN IF EXISTS {column}"
                for column in (*ENTERERS, "profile_editors")
            ),
        )
    steps.report()
