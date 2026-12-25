"""Erasure of append-only rows: one definer function with a fixed allow-list (E02-S06-T01; E02-S06-AC1;
data LLD 5.3, "The cascade per table").

Expand revision, run as clinic_migrator with search_path set to the tenant schema (env.py).

1. reject_append_only_change(), template T5's trigger function, lets a change through only when all three
   hold: the table is on the erasure allow-list below, app.append_only_override is set in the transaction,
   and the current user owns the table (only a definer function owned by clinic_migrator runs as the
   owner). Every other change is refused as before, audit_log, audit_chain and consent_records included.
   Runtime roles have no UPDATE or DELETE privilege on these tables (template T5), so setting the override
   themselves gains them nothing.
2. erase_append_only(table, ids, erasure_job_id): the erasure job's only way into those tables.
   survey_responses and complaint_events lose their free text; no_show_scores, answer_feedback and
   teleconsult_events rows are deleted. The override is set for the one statement and cleared again before
   the function returns, so nothing later in the transaction inherits it. Any other table name is refused
   with SQLSTATE 42501. It runs under the caller's tenant context: FORCE ROW LEVEL SECURITY binds the owner,
   so ids of another tenant match no row. Executable by the maintenance role only.

Downgrade drops the function and restores the trigger function's earlier body; no data changes.

Revision ID: 0058
Revises: 0057
Create Date: 2026-12-26
"""

from collections.abc import Sequence

from alembic import op

from clinic.db.unfinished import step_by_step
from newtables import APPEND_ONLY_FUNCTION, target
from steps import Steps

revision: str = "0058"
down_revision: str | None = "0057"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

PHASE = "expand"

ERASE = "erase_append_only(text, uuid[], uuid)"
# The body revision 0010 created (newtables.create_append_only_function), restored by the downgrade.
EARLIER = (
    "LANGUAGE plpgsql SET search_path = '' AS $$ BEGIN "
    "RAISE EXCEPTION USING ERRCODE = '42501', MESSAGE = TG_TABLE_NAME || ' is append-only'; "
    "END $$"
)
OVERRIDE = (
    "LANGUAGE plpgsql SET search_path = '' AS $$ BEGIN "
    "IF TG_TABLE_NAME IN ('survey_responses', 'complaint_events', 'no_show_scores', 'answer_feedback', "
    "'teleconsult_events') "
    "AND coalesce(current_setting('app.append_only_override', true), '') <> '' "
    "AND current_user = (SELECT pg_catalog.pg_get_userbyid(c.relowner) FROM pg_catalog.pg_class c "
    "WHERE c.oid = TG_RELID) THEN "
    "IF TG_OP = 'DELETE' THEN RETURN OLD; END IF; RETURN NEW; "
    "END IF; "
    "RAISE EXCEPTION USING ERRCODE = '42501', MESSAGE = TG_TABLE_NAME || ' is append-only'; "
    "END $$"
)


# Formatted with s=the checked schema only (target()).
ERASE_BODY = """CREATE FUNCTION {s}.erase_append_only(p_table text, p_ids uuid[], p_erasure_job_id uuid)
RETURNS integer
LANGUAGE plpgsql VOLATILE SECURITY DEFINER SET search_path = pg_catalog, pg_temp AS $$
DECLARE
    n integer;
BEGIN
    PERFORM {s}.current_tenant_id();
    IF p_ids IS NULL OR p_erasure_job_id IS NULL THEN
        RAISE EXCEPTION USING ERRCODE = '22004', MESSAGE = 'erase_append_only: ids and job are required';
    END IF;
    PERFORM set_config('app.append_only_override', p_erasure_job_id::text, true);
    CASE p_table
        WHEN 'survey_responses' THEN
            UPDATE {s}.survey_responses SET comment_ct = NULL
            WHERE id = ANY(p_ids) AND comment_ct IS NOT NULL;
        WHEN 'complaint_events' THEN
            UPDATE {s}.complaint_events SET note_ct = NULL
            WHERE id = ANY(p_ids) AND note_ct IS NOT NULL;
        WHEN 'no_show_scores' THEN DELETE FROM {s}.no_show_scores WHERE id = ANY(p_ids);
        WHEN 'answer_feedback' THEN DELETE FROM {s}.answer_feedback WHERE id = ANY(p_ids);
        WHEN 'teleconsult_events' THEN DELETE FROM {s}.teleconsult_events WHERE id = ANY(p_ids);
        ELSE
            PERFORM set_config('app.append_only_override', '', true);
            RAISE EXCEPTION USING ERRCODE = '42501', MESSAGE = 'erase_append_only: table is not erasable';
    END CASE;
    GET DIAGNOSTICS n = ROW_COUNT;
    PERFORM set_config('app.append_only_override', '', true);
    RETURN n;
END $$"""


def upgrade() -> None:
    where = target()
    with step_by_step(op.get_context(), where.schema, "upgrade", "0057", revision):
        steps = Steps(revision, "upgrade", where)
        steps.run(
            "let the erasure job through template T5's trigger",
            f"CREATE OR REPLACE FUNCTION {where.schema}.{APPEND_ONLY_FUNCTION}() RETURNS trigger {OVERRIDE}",
        )
        steps.run(
            "created erase_append_only",
            ERASE_BODY.format(s=where.schema),
            f"REVOKE ALL ON FUNCTION {where.schema}.{ERASE} FROM PUBLIC",
            f"GRANT EXECUTE ON FUNCTION {where.schema}.{ERASE} TO {where.roles.maintenance_role}",
        )
    steps.report()


def downgrade() -> None:
    where = target()
    with step_by_step(op.get_context(), where.schema, "downgrade", revision, "0057"):
        steps = Steps(revision, "downgrade", where)
        steps.run("dropped erase_append_only", f"DROP FUNCTION IF EXISTS {where.schema}.{ERASE}")
        steps.run(
            "restored template T5's trigger",
            f"CREATE OR REPLACE FUNCTION {where.schema}.{APPEND_ONLY_FUNCTION}() RETURNS trigger {EARLIER}",
        )
    steps.report()
