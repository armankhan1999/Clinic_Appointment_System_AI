"""Retention: batched, hold-skipping functions per data category with the log floor (E02-S05-T01; E02-S05-AC1
to AC4, AC6; data LLD 5.2).

Expand revision, run as clinic_migrator with search_path set to the tenant schema (env.py).

1. legal_holds.release_reason text, NULL until a hold is released (backend LLD 7.3: "release a hold with a
   reason"). Adding a column without a default rewrites no row; its length check is added NOT VALID, then
   validated (rule M-5).
2. retention_cutoff(category, period_days): the instant before which a category's records are past their
   period, from the database clock. The period is raised to the category's floor whatever the caller passes:
   365 days for audit and security logs (E02-S05-AC4, NFR-PRIV-2), 365 for clinical records, 30 for
   communications (platform.retention_classes, p012). An unknown category or a period outside 1 to 36,500
   days is refused.
3. retention_holds(): what the tenant's active legal holds cover. A patient hold covers the patient; an
   insurance-case or complaint hold covers the case's or complaint's patient and account holder, and a
   complaint's conversation; each covered patient's account holders through family links are covered too.
   Covering more than the hold names is the safe side: a held record is never deleted.
4. retention_preview(category, period_days): the dry run (E02-S05-AC1). Counts the records past the period
   that are not held, the oldest of them, and per hold id the held records it covers (AC3). Deletes nothing.
5. retention_batch(category, period_days, after_at, after_key, batch): one batch of at most 5,000 records in
   key order after the cursor (AC2, AC5): message bodies and call transcripts are purged in place (the
   rows stay, content set to NULL), redaction counts (the tenant's security log) are deleted. Held records
   are never selected; rows locked by a writer are skipped for the next run; the batch first takes the
   tenant's hold lock shared, so a hold placed while it runs either is seen or waits for it to commit.
   Audit rows, call recordings, prescriptions and reports are counted by the dry run but refused here with
   SQLSTATE 0A000: audit rows go only after their chain is anchored (data LLD 5.7, E02-S09-T03), recordings
   and clinical records only together with every version of their S3 objects (data LLD 5.2 Objects).

Every function runs under the caller's tenant context: current_tenant_id() refuses a call without one, and
the owner is bound by FORCE ROW LEVEL SECURITY (template T1), so only the context's tenant is seen (AC6).
They are SECURITY DEFINER with search_path pinned to pg_catalog, pg_temp and every name schema-qualified.
retention_batch may be executed by the maintenance role only; retention_preview also by the app role, which
serves the DPO's dry run; retention_cutoff and retention_holds by neither (the functions call them as owner).

Downgrade refuses, with counts only, while a released hold keeps its reason (rule M-12; -x
allow_data_loss=0055 overrides it), then drops the functions and the column.

Revision ID: 0055
Revises: 0054
Create Date: 2026-12-24
"""

from collections.abc import Sequence

from alembic import op
from sqlalchemy import text

from clinic.db.unfinished import step_by_step
from newtables import Target, refuse_data_loss, target
from steps import Steps

revision: str = "0055"
down_revision: str | None = "0054"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None
PHASE = "expand"

ADD_COLUMN = "ALTER TABLE legal_holds ADD COLUMN IF NOT EXISTS release_reason text"
CHECKS = {
    "ck_legal_holds_release_reason": (
        "legal_holds",
        "CHECK (char_length(release_reason) BETWEEN 1 AND 500)",
    )
}
INTERNAL = ("retention_cutoff(text, integer)", "retention_holds()")
PREVIEW = "retention_preview(text, integer)"
BATCH = "retention_batch(text, integer, timestamptz, text, integer)"
# Dropped in this order: each function only calls those after it.
SIGNATURES = (BATCH, PREVIEW, *reversed(INTERNAL))

# The batch's count and its last key, the cursor of the next batch (CTEs `picked` and `done`).
RESULT = (
    "SELECT (SELECT count(*)::integer FROM done), l.k_at, l.k_key FROM (SELECT) z LEFT JOIN LATERAL "
    "(SELECT picked.k_at, picked.k_key FROM picked ORDER BY picked.k_at DESC, picked.k_key DESC LIMIT 1) l "
    "ON true;"
)
FLOORS = {
    "audit_log": 365,
    "security_log": 365,
    "chat_messages": 30,
    "transcripts": 30,
    "call_recordings": 30,
    "prescriptions": 365,
    "reports": 365,
}


def _past(s: str) -> dict[str, tuple[str, str, str, str]]:
    """Per category: the rows, their key time, which are past the period and which a hold covers (alias h)."""
    calls = (
        f"{s}.calls k LEFT JOIN {s}.conversations c ON c.tenant_id = k.tenant_id AND c.id = k.conversation_id"
    )
    call_held = (
        "h.account_holder_id = k.account_holder_id OR h.conversation_id = k.conversation_id "
        "OR h.patient_id = c.patient_id OR h.account_holder_id = c.account_holder_id"
    )
    return {
        "chat_messages": (
            f"{s}.messages m JOIN {s}.conversations c "
            "ON c.tenant_id = m.tenant_id AND c.id = m.conversation_id",
            "m.created_at",
            # "365 days after the conversation's last message" (data LLD 5.1 RC-COMM): no message of the
            # conversation at or after the cutoff, which also bounds the message itself for partition pruning.
            "m.tenant_id = v_tenant AND m.created_at < v_cutoff AND m.body_ct IS NOT NULL "
            "AND m.body_purged_at IS NULL AND NOT EXISTS (SELECT FROM "
            f"{s}.messages n WHERE n.tenant_id = m.tenant_id AND n.conversation_id = m.conversation_id "
            "AND n.created_at >= v_cutoff)",
            "h.patient_id = c.patient_id OR h.account_holder_id = c.account_holder_id "
            "OR h.conversation_id = c.id",
        ),
        "transcripts": (
            calls,
            "k.started_at",
            "k.tenant_id = v_tenant AND k.started_at < v_cutoff AND k.transcript_ct IS NOT NULL",
            call_held,
        ),
        "call_recordings": (
            calls,
            "k.started_at",
            "k.tenant_id = v_tenant AND k.started_at < v_cutoff AND k.recording_object_key IS NOT NULL",
            call_held,
        ),
        "security_log": (
            f"{s}.redaction_counts r",
            "(r.count_date::timestamp AT TIME ZONE 'UTC')",
            "r.tenant_id = v_tenant AND r.count_date < (v_cutoff AT TIME ZONE 'UTC')::date",
            "false",
        ),
        "audit_log": (
            f"{s}.audit_log a",
            "a.ts",
            "a.tenant_id = v_tenant AND a.ts < v_cutoff",
            "h.patient_id = a.patient_id",
        ),
        "prescriptions": (
            f"{s}.prescriptions p",
            "p.created_at",
            "p.tenant_id = v_tenant AND p.created_at < v_cutoff",
            "h.patient_id = p.patient_id",
        ),
        "reports": (
            f"{s}.reports p",
            "p.created_at",
            "p.tenant_id = v_tenant AND p.created_at < v_cutoff",
            "h.patient_id = p.patient_id",
        ),
    }


def _preview_branches(s: str) -> str:
    branches = []
    for category, (rows, at, past, covered) in _past(s).items():
        branches.append(
            f"""    IF p_category = '{category}' THEN
        RETURN QUERY
        WITH cover AS MATERIALIZED (SELECT * FROM {s}.retention_holds()),
        past AS (
            SELECT {at} AS r_at, ARRAY(SELECT DISTINCT h.hold_id FROM cover h WHERE {covered}) AS r_holds
            FROM {rows} WHERE {past}
        ),
        per_hold AS (
            SELECT x.hold_id, count(*) AS n FROM past, unnest(past.r_holds) AS x(hold_id) GROUP BY x.hold_id
        )
        SELECT count(*) FILTER (WHERE cardinality(past.r_holds) = 0),
            min(past.r_at) FILTER (WHERE cardinality(past.r_holds) = 0),
            coalesce((SELECT jsonb_object_agg(per_hold.hold_id::text, per_hold.n) FROM per_hold),
                '{{}}'::jsonb)
        FROM past;
        RETURN;
    END IF;"""  # noqa: S608  # names checked in target(); the values are parameters
        )
    return "\n".join(branches)


def _picked(s: str, category: str, alias: str, ref: str) -> str:
    """The next batch after the cursor: not held, not locked by a writer, in key order."""
    rows, at, past, covered = _past(s)[category]
    return f"""picked AS (
            SELECT {at} AS k_at, {ref}
            FROM {rows}
            WHERE {past}
                AND (p_after_at IS NULL OR ({at}, {alias}.id::text) > (p_after_at, p_after_key))
                AND NOT EXISTS (SELECT FROM cover h WHERE {covered})
            ORDER BY {at}, {alias}.id::text
            LIMIT p_batch
            FOR UPDATE OF {alias} SKIP LOCKED
        )"""  # noqa: S608  # names checked in target(); the values are parameters


def _batch_branches(s: str) -> str:
    cover = f"cover AS MATERIALIZED (SELECT * FROM {s}.retention_holds())"  # noqa: S608  # names checked in target(); the values are parameters
    messages = _picked(
        s, "chat_messages", "m", "m.id::text AS k_key, m.id AS r_id, m.created_at AS r_created"
    )
    calls = _picked(s, "transcripts", "k", "k.id::text AS k_key, k.id AS r_id")
    rows, at, past, _ = _past(s)["security_log"]
    return f"""    IF p_category = 'chat_messages' THEN
        RETURN QUERY
        WITH {cover},
        {messages},
        done AS (
            UPDATE {s}.messages t
            SET body_ct = NULL, body_purged_at = now(), updated_at = now(), version = t.version + 1
            FROM picked
            WHERE t.tenant_id = v_tenant AND t.id = picked.r_id AND t.created_at = picked.r_created
            RETURNING 1
        )
        {RESULT}
        RETURN;
    END IF;
    IF p_category = 'transcripts' THEN
        RETURN QUERY
        WITH {cover},
        {calls},
        done AS (
            UPDATE {s}.calls t SET transcript_ct = NULL, updated_at = now(), version = t.version + 1
            FROM picked WHERE t.tenant_id = v_tenant AND t.id = picked.r_id
            RETURNING 1
        )
        {RESULT}
        RETURN;
    END IF;
    IF p_category = 'security_log' THEN
        -- Counts only, no person, so no hold applies; every row selected is deleted, so the next batch needs
        -- no cursor and the order is the primary key's.
        RETURN QUERY
        WITH picked AS (
            SELECT {at} AS k_at, r.entity_type || '/' || r.surface AS k_key, r.ctid AS r_ref
            FROM {rows} WHERE {past}
            ORDER BY r.count_date, r.entity_type, r.surface
            LIMIT p_batch
            FOR UPDATE OF r SKIP LOCKED
        ),
        done AS (
            DELETE FROM {s}.redaction_counts t USING picked WHERE t.ctid = picked.r_ref RETURNING 1
        )
        {RESULT}
        RETURN;
    END IF;"""  # noqa: S608  # names checked in target(); the values are parameters


def _functions(where: Target) -> tuple[str, ...]:
    s = where.schema
    floors = "\n".join(f"        WHEN '{category}' THEN {days}" for category, days in FLOORS.items())
    definer = "SECURITY DEFINER SET search_path = pg_catalog, pg_temp"
    return (
        f"""CREATE OR REPLACE FUNCTION {s}.retention_cutoff(p_category text, p_period_days integer)
RETURNS timestamptz LANGUAGE plpgsql STABLE {definer} AS $$
DECLARE
    v_floor integer := CASE p_category
{floors}
    END;
BEGIN
    IF v_floor IS NULL THEN
        RAISE EXCEPTION USING ERRCODE = '22023', MESSAGE = 'retention: unknown data category';
    END IF;
    IF p_period_days IS NULL OR p_period_days NOT BETWEEN 1 AND 36500 THEN
        RAISE EXCEPTION USING ERRCODE = '22023', MESSAGE = 'retention: period out of range';
    END IF;
    -- The floor holds whatever the tenant's rule says (E02-S05-AC4).
    RETURN now() - make_interval(days => greatest(p_period_days, v_floor));
END $$""",
        f"""CREATE OR REPLACE FUNCTION {s}.retention_holds()
RETURNS TABLE (hold_id uuid, patient_id uuid, account_holder_id uuid, conversation_id uuid)
LANGUAGE sql STABLE {definer} AS $$
    WITH direct AS (
        SELECT h.id AS hold_id,
            coalesce(h.patient_id, ic.patient_id, k.patient_id) AS patient_id,
            coalesce(ic.account_holder_id, k.account_holder_id) AS account_holder_id,
            k.conversation_id
        FROM {s}.legal_holds h
        LEFT JOIN {s}.insurance_cases ic ON ic.tenant_id = h.tenant_id AND ic.id = h.insurance_case_id
        LEFT JOIN {s}.complaints k ON k.tenant_id = h.tenant_id AND k.id = h.complaint_id
        WHERE h.tenant_id = {s}.current_tenant_id() AND h.status = 'active'
    )
    SELECT d.hold_id, d.patient_id, d.account_holder_id, d.conversation_id FROM direct d
    UNION
    SELECT d.hold_id, NULL::uuid, f.account_holder_id, NULL::uuid FROM direct d
    JOIN {s}.family_links f ON f.tenant_id = {s}.current_tenant_id() AND f.patient_id = d.patient_id
$$""",  # noqa: S608  # names checked in target(); the values are parameters
        f"""CREATE OR REPLACE FUNCTION {s}.retention_preview(p_category text, p_period_days integer)
RETURNS TABLE (due bigint, oldest timestamptz, held jsonb)
LANGUAGE plpgsql STABLE {definer} SET lock_timeout = '2s' AS $$
DECLARE
    v_tenant uuid := {s}.current_tenant_id();
    v_cutoff timestamptz := {s}.retention_cutoff(p_category, p_period_days);
BEGIN
{_preview_branches(s)}
    RAISE EXCEPTION USING ERRCODE = '22023', MESSAGE = 'retention: unknown data category';
END $$""",
        f"""CREATE OR REPLACE FUNCTION {s}.retention_batch(
    p_category text, p_period_days integer, p_after_at timestamptz, p_after_key text, p_batch integer
)
RETURNS TABLE (affected integer, last_at timestamptz, last_key text)
LANGUAGE plpgsql VOLATILE {definer} SET lock_timeout = '2s' AS $$
DECLARE
    v_tenant uuid := {s}.current_tenant_id();
    v_cutoff timestamptz := {s}.retention_cutoff(p_category, p_period_days);
BEGIN
    IF p_batch IS NULL OR p_batch NOT BETWEEN 1 AND 5000 THEN
        RAISE EXCEPTION USING ERRCODE = '22023', MESSAGE = 'retention: batch out of range';
    END IF;
    IF p_category IN ('audit_log', 'call_recordings', 'prescriptions', 'reports') THEN
        RAISE EXCEPTION USING ERRCODE = '0A000',
            MESSAGE = 'retention: this category is counted but not applied';
    END IF;
    -- A hold placed now waits for this batch, or this batch for it, so none is missed (legal_holds.py).
    PERFORM pg_advisory_xact_lock_shared(hashtextextended('legal_holds:' || v_tenant::text, 0));
{_batch_branches(s)}
    RAISE EXCEPTION USING ERRCODE = '22023', MESSAGE = 'retention: unknown data category';
END $$""",
    )


def upgrade() -> None:
    where = target()
    roles = where.roles
    with step_by_step(op.get_context(), where.schema, "upgrade", "0054", revision):
        steps = Steps(revision, "upgrade", where)
        steps.run("added legal_holds.release_reason", ADD_COLUMN)
        steps.add_checks(CHECKS)
        steps.run(
            "created the retention functions",
            *_functions(where),
            *(f"REVOKE ALL ON FUNCTION {where.schema}.{each} FROM PUBLIC" for each in SIGNATURES),
            f"GRANT EXECUTE ON FUNCTION {where.schema}.{PREVIEW} TO {roles.app_role}, "
            f"{roles.maintenance_role}",
            f"GRANT EXECUTE ON FUNCTION {where.schema}.{BATCH} TO {roles.maintenance_role}",
        )
    steps.report()


def _has_release_reason(schema: str) -> bool:
    """A schema upgraded by an earlier draft of this revision has no column to count (builder C, set l)."""
    found = op.get_bind().execute(
        text(
            "SELECT 1 FROM information_schema.columns "
            "WHERE table_schema = :schema AND table_name = 'legal_holds' AND column_name = 'release_reason'"
        ),
        {"schema": schema},
    )
    return found.first() is not None


def downgrade() -> None:
    where = target()
    if _has_release_reason(where.schema):
        refuse_data_loss(revision, {"legal_holds": "release_reason IS NOT NULL"})
    with step_by_step(op.get_context(), where.schema, "downgrade", revision, "0054"):
        steps = Steps(revision, "downgrade", where)
        steps.run(
            "dropped the retention functions",
            *(f"DROP FUNCTION IF EXISTS {where.schema}.{each}" for each in SIGNATURES),
        )
        steps.run(
            "dropped legal_holds.release_reason",
            "ALTER TABLE legal_holds DROP COLUMN IF EXISTS release_reason",
        )
    steps.report()
