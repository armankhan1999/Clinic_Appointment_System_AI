"""The prompt registry: prompt versions and their rollouts (P6-S05-T08; data LLD 2.5, 3.2, 4.9; backend LLD
9.9; ADR-216).

Platform history, shared cluster only. Both tables are new and born final (rule M-11); the existing tables
touched are operators and tenants, which new foreign keys reference, so lock_timeout bounds the wait
(rule M-3). The prompt text stays in the repository: a version holds its hash, its path and commit and the
reference of its evaluation report.

- prompt_versions follows template T3: forced, runtime_read for the app, gateway and maintenance roles,
  ops_all for the ops role and the owner. version is the prompt's own number, unique per key, so this table
  has no row version (profile P).
- prompt_rollouts departs from T3, because a row with a tenant_id is about one hospital: runtime_read is for
  the app role only, the one role that runs the assistant, and shows a tenant the rollouts for every tenant
  and its own. A read without a tenant context fails (platform.current_tenant_id(), p002).
- guard_prompt_version keeps a version's key, number, hash and source from the insert on, so a changed
  prompt is a new version. Its status moves forward only (draft, evaluated, approved, retired), its report is
  fixed once it is evaluated, and it is never deleted, nor retired while a rollout of it has not ended.
- approve_prompt_version is the only way to an approval (backend LLD 9.9, CTL-51): a SECURITY DEFINER
  function given the hash of the operator's session, which approves an evaluated version as that operator.
  The design asks for one approver; it names no requester and no second person.
- guard_prompt_rollout starts a rollout only for an approved version, locked FOR SHARE, so a retirement at
  the same time waits and then sees it. A rollout keeps its version and tenant; its percentage changes until
  it ends. Its status moves planned, active, paused and back, completed, and to rolled_back from any of them,
  completed included: then the last completed version is the previous one again (P6-S05-AC3). The database
  sets started_at and ended_at.
- Every insert and change of both tables is audited with before and after values (audit_row_change, p002;
  P6-S05-AC2). The ops role writes rollouts directly, so the audit row names the database role; the ops
  service adds prompt.rollout_promoted with its operator (P6-S05-T02).

Downgrade (rule M-12) refuses while a version or rollout exists, unless run with -x allow_data_loss=p005.

Revision ID: p005
Revises: p004
Create Date: 2026-12-15
"""

import re
from collections.abc import Sequence

from alembic import context, op
from sqlalchemy import text

from clinic.config import SchemaSet

revision: str = "p005"
down_revision: str | None = "p004"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None
PHASE = "expand"

# Dropped in this order: the child before the table it references.
TABLES = ("prompt_rollouts", "prompt_versions")
_IDENTIFIER = re.compile(r"[a-z_][a-z0-9_]{0,62}")

TABLE_DDL = (
    """
CREATE TABLE prompt_versions (
    id uuid NOT NULL DEFAULT gen_random_uuid(),
    prompt_key text NOT NULL,
    version integer NOT NULL,
    content_sha256 bytea NOT NULL,
    source_ref text NOT NULL,
    status text NOT NULL DEFAULT 'draft',
    eval_report_ref text,
    approved_by_operator_id uuid,
    approved_at timestamptz,
    created_at timestamptz NOT NULL DEFAULT now(),
    updated_at timestamptz NOT NULL DEFAULT now(),
    CONSTRAINT pk_prompt_versions PRIMARY KEY (id),
    CONSTRAINT uq_prompt_versions_prompt_key_version UNIQUE (prompt_key, version),
    CONSTRAINT ck_prompt_versions_prompt_key CHECK (
        char_length(prompt_key) <= 64 AND prompt_key ~ '^[a-z][a-z0-9_]*([.][a-z][a-z0-9_]*)*$'
    ),
    CONSTRAINT ck_prompt_versions_version CHECK (version >= 1),
    CONSTRAINT ck_prompt_versions_content_sha256 CHECK (octet_length(content_sha256) = 32),
    CONSTRAINT ck_prompt_versions_source_ref CHECK (char_length(source_ref) BETWEEN 1 AND 500),
    CONSTRAINT ck_prompt_versions_status CHECK (status IN ('draft', 'evaluated', 'approved', 'retired')),
    CONSTRAINT ck_prompt_versions_eval_report_ref CHECK (char_length(eval_report_ref) BETWEEN 1 AND 500),
    CONSTRAINT ck_prompt_versions_eval_report CHECK (
        status NOT IN ('evaluated', 'approved') OR eval_report_ref IS NOT NULL
    ),
    -- Both or neither; a version retired without an approval has none.
    CONSTRAINT ck_prompt_versions_approval CHECK (
        (approved_by_operator_id IS NULL) = (approved_at IS NULL)
        AND (status <> 'approved' OR approved_at IS NOT NULL)
        AND (status IN ('approved', 'retired') OR approved_at IS NULL)
    ),
    CONSTRAINT fk_prompt_versions_approved_by_operator_id FOREIGN KEY (approved_by_operator_id)
        REFERENCES operators (id) ON DELETE RESTRICT
)""",
    "CREATE INDEX ix_prompt_versions_approved_by_operator_id ON prompt_versions (approved_by_operator_id) "
    "WHERE approved_by_operator_id IS NOT NULL",
    """
CREATE TABLE prompt_rollouts (
    id uuid NOT NULL DEFAULT gen_random_uuid(),
    prompt_version_id uuid NOT NULL,
    tenant_id uuid,
    percent smallint NOT NULL,
    status text NOT NULL DEFAULT 'planned',
    started_at timestamptz,
    ended_at timestamptz,
    created_at timestamptz NOT NULL DEFAULT now(),
    updated_at timestamptz NOT NULL DEFAULT now(),
    version integer NOT NULL DEFAULT 1,
    CONSTRAINT pk_prompt_rollouts PRIMARY KEY (id),
    CONSTRAINT ck_prompt_rollouts_percent CHECK (percent BETWEEN 0 AND 100),
    CONSTRAINT ck_prompt_rollouts_status CHECK (
        status IN ('planned', 'active', 'paused', 'completed', 'rolled_back')
    ),
    -- A planned rollout that is given up is rolled back without ever starting.
    CONSTRAINT ck_prompt_rollouts_started_at CHECK (
        (status <> 'planned' OR started_at IS NULL)
        AND (status NOT IN ('active', 'paused', 'completed') OR started_at IS NOT NULL)
    ),
    CONSTRAINT ck_prompt_rollouts_ended_at CHECK (
        (ended_at IS NOT NULL) = (status IN ('completed', 'rolled_back')) AND ended_at >= started_at
    ),
    CONSTRAINT ck_prompt_rollouts_version CHECK (version >= 1),
    CONSTRAINT fk_prompt_rollouts_prompt_version_id FOREIGN KEY (prompt_version_id)
        REFERENCES prompt_versions (id) ON DELETE RESTRICT,
    CONSTRAINT fk_prompt_rollouts_tenant_id FOREIGN KEY (tenant_id)
        REFERENCES tenants (id) ON DELETE RESTRICT
)""",
    "CREATE INDEX ix_prompt_rollouts_status ON prompt_rollouts (status) WHERE status = 'active'",
    # One rollout of a version per tenant, or for every tenant, until it ends: a repeated request adds no
    # second one that a rollback of the first would leave running.
    "CREATE UNIQUE INDEX ux_prompt_rollouts_live ON prompt_rollouts (prompt_version_id, tenant_id) "
    "NULLS NOT DISTINCT WHERE status IN ('planned', 'active', 'paused')",
    "CREATE INDEX ix_prompt_rollouts_prompt_version_id ON prompt_rollouts (prompt_version_id)",
    "CREATE INDEX ix_prompt_rollouts_tenant_id ON prompt_rollouts (tenant_id) WHERE tenant_id IS NOT NULL",
)

# {s} is the platform schema.
GUARD_FUNCTIONS = {
    "guard_prompt_version()": """
CREATE FUNCTION {s}.guard_prompt_version() RETURNS trigger
    LANGUAGE plpgsql SET search_path = pg_catalog, pg_temp
AS $$
DECLARE
    v_owner boolean := current_user = (SELECT pg_catalog.pg_get_userbyid(c.relowner)
                                         FROM pg_catalog.pg_class c WHERE c.oid = TG_RELID);
    -- The operator of the session approve_prompt_version resolved (operator_for_session, p002). Honoured only
    -- for the owner: only the owner's definer functions set it after checking a session.
    v_actor uuid;
BEGIN
    IF v_owner THEN
        v_actor := NULLIF(current_setting('slotsense.acting_operator_id', true), '')::uuid;
    END IF;
    IF TG_OP = 'DELETE' THEN
        RAISE EXCEPTION USING ERRCODE = '42501', MESSAGE = 'a prompt version is retired, not deleted';
    END IF;
    IF TG_OP = 'INSERT' THEN
        IF NEW.status NOT IN ('draft', 'evaluated') OR NEW.approved_by_operator_id IS NOT NULL
           OR NEW.approved_at IS NOT NULL THEN
            RAISE EXCEPTION USING ERRCODE = '42501',
                MESSAGE = 'a prompt version starts as a draft or evaluated, without an approval';
        END IF;
        RETURN NEW;
    END IF;
    IF NEW.id IS DISTINCT FROM OLD.id OR NEW.prompt_key IS DISTINCT FROM OLD.prompt_key
       OR NEW.version IS DISTINCT FROM OLD.version OR NEW.content_sha256 IS DISTINCT FROM OLD.content_sha256
       OR NEW.source_ref IS DISTINCT FROM OLD.source_ref
       OR NEW.created_at IS DISTINCT FROM OLD.created_at THEN
        RAISE EXCEPTION USING ERRCODE = '42501',
            MESSAGE = 'a prompt version keeps its text; register a new version';
    END IF;
    IF NEW.eval_report_ref IS DISTINCT FROM OLD.eval_report_ref AND OLD.status <> 'draft' THEN
        RAISE EXCEPTION USING ERRCODE = '42501',
            MESSAGE = 'the evaluation report is recorded before approval and then kept';
    END IF;
    IF NEW.status IS DISTINCT FROM OLD.status AND NOT (
        (OLD.status = 'draft' AND NEW.status IN ('evaluated', 'retired'))
        OR (OLD.status = 'evaluated' AND NEW.status IN ('approved', 'retired'))
        OR (OLD.status = 'approved' AND NEW.status = 'retired')
    ) THEN
        RAISE EXCEPTION USING ERRCODE = '42501',
            MESSAGE = 'a prompt version moves forward only: draft, evaluated, approved, retired';
    END IF;
    IF OLD.status = 'evaluated' AND NEW.status = 'approved' THEN
        IF v_actor IS NULL OR NEW.approved_by_operator_id IS DISTINCT FROM v_actor THEN
            RAISE EXCEPTION USING ERRCODE = '42501',
                MESSAGE = 'a prompt version is approved by the acting operator';
        END IF;
    ELSIF NEW.approved_by_operator_id IS DISTINCT FROM OLD.approved_by_operator_id
          OR NEW.approved_at IS DISTINCT FROM OLD.approved_at THEN
        RAISE EXCEPTION USING ERRCODE = '42501',
            MESSAGE = 'an approval is recorded when the version is approved';
    END IF;
    -- The row is locked by now, so a rollout inserted at the same time (FOR SHARE) has committed and shows.
    IF NEW.status = 'retired' AND OLD.status <> 'retired' AND EXISTS (
        SELECT 1 FROM {s}.prompt_rollouts r
         WHERE r.prompt_version_id = OLD.id AND r.status IN ('planned', 'active', 'paused')
    ) THEN
        RAISE EXCEPTION USING ERRCODE = '42501',
            MESSAGE = 'a prompt version in a rollout is not retired; end its rollouts first';
    END IF;
    NEW.updated_at := now();
    RETURN NEW;
END
$$""",
    "guard_prompt_rollout()": """
CREATE FUNCTION {s}.guard_prompt_rollout() RETURNS trigger
    LANGUAGE plpgsql SET search_path = pg_catalog, pg_temp
AS $$
DECLARE
    v_version_status text;
BEGIN
    IF TG_OP = 'DELETE' THEN
        RAISE EXCEPTION USING ERRCODE = '42501', MESSAGE = 'a rollout is ended, not deleted';
    END IF;
    IF TG_OP = 'INSERT' THEN
        IF NEW.status NOT IN ('planned', 'active') THEN
            RAISE EXCEPTION USING ERRCODE = '42501', MESSAGE = 'a rollout starts planned or active';
        END IF;
        -- FOR SHARE blocks a retirement of the version until this rollout commits.
        SELECT v.status INTO v_version_status FROM {s}.prompt_versions v
         WHERE v.id = NEW.prompt_version_id FOR SHARE;
        IF v_version_status IS DISTINCT FROM 'approved' THEN
            RAISE EXCEPTION USING ERRCODE = '42501', MESSAGE = 'only an approved prompt version rolls out';
        END IF;
        NEW.started_at := CASE WHEN NEW.status = 'active' THEN now() END;
        NEW.ended_at := NULL;
        RETURN NEW;
    END IF;
    IF NEW.id IS DISTINCT FROM OLD.id OR NEW.prompt_version_id IS DISTINCT FROM OLD.prompt_version_id
       OR NEW.tenant_id IS DISTINCT FROM OLD.tenant_id OR NEW.created_at IS DISTINCT FROM OLD.created_at THEN
        RAISE EXCEPTION USING ERRCODE = '42501',
            MESSAGE = 'a rollout keeps its version and tenant; start a new rollout';
    END IF;
    IF NEW.percent IS DISTINCT FROM OLD.percent AND OLD.status IN ('completed', 'rolled_back') THEN
        RAISE EXCEPTION USING ERRCODE = '42501', MESSAGE = 'an ended rollout keeps its percentage';
    END IF;
    IF NEW.status IS DISTINCT FROM OLD.status AND NOT (
        (OLD.status = 'planned' AND NEW.status IN ('active', 'rolled_back'))
        OR (OLD.status = 'active' AND NEW.status IN ('paused', 'completed', 'rolled_back'))
        OR (OLD.status = 'paused' AND NEW.status IN ('active', 'rolled_back'))
        OR (OLD.status = 'completed' AND NEW.status = 'rolled_back')
    ) THEN
        RAISE EXCEPTION USING ERRCODE = '42501',
            MESSAGE = 'a rollout moves from planned to active, pauses, completes or is rolled back';
    END IF;
    NEW.started_at := OLD.started_at;
    NEW.ended_at := OLD.ended_at;
    IF NEW.status IS DISTINCT FROM OLD.status THEN
        IF NEW.status = 'active' THEN
            NEW.started_at := coalesce(OLD.started_at, now());
        ELSIF NEW.status IN ('completed', 'rolled_back') THEN
            NEW.ended_at := now();
        END IF;
    END IF;
    NEW.updated_at := now();
    NEW.version := OLD.version + 1;
    RETURN NEW;
END
$$""",
}
# SECURITY DEFINER, executed by the ops role only. The operator comes from the presented session first, then
# the argument is checked, so the function says nothing to a caller without a live session.
APPROVE_SIGNATURE = "approve_prompt_version(bytea, uuid)"
APPROVE_FUNCTION = """
CREATE FUNCTION {s}.approve_prompt_version(p_session_token_hash bytea, p_prompt_version_id uuid)
RETURNS uuid
    LANGUAGE plpgsql VOLATILE SECURITY DEFINER SET search_path = pg_catalog, pg_temp
AS $$
DECLARE
    v_operator uuid := {s}.operator_for_session(p_session_token_hash);
    v_id uuid;
BEGIN
    IF p_prompt_version_id IS NULL THEN
        RAISE EXCEPTION USING ERRCODE = '22023', MESSAGE = 'a prompt version is required';
    END IF;
    -- Two approvals at once: the second waits for the row, finds it approved and returns NULL.
    UPDATE {s}.prompt_versions v
       SET status = 'approved', approved_by_operator_id = v_operator, approved_at = now()
     WHERE v.id = p_prompt_version_id AND v.status = 'evaluated'
    RETURNING v.id INTO v_id;
    RETURN v_id;
END
$$"""
# Every column but the row times; none is free text.
VERSION_AUDIT = (
    "audit_row_change('prompt_version', 'id', 'prompt_key', 'version', 'content_sha256', 'source_ref', "
    "'status', 'eval_report_ref', 'approved_by_operator_id', 'approved_at')"
)
ROLLOUT_AUDIT = (
    "audit_row_change('prompt_rollout', 'id', 'prompt_version_id', 'tenant_id', 'percent', 'status', "
    "'started_at', 'ended_at', 'version')"
)
TRIGGERS = (
    "CREATE TRIGGER prompt_versions_guard BEFORE INSERT OR UPDATE OR DELETE ON prompt_versions "
    "FOR EACH ROW EXECUTE FUNCTION guard_prompt_version()",
    "CREATE TRIGGER prompt_versions_audit AFTER INSERT OR UPDATE ON prompt_versions "
    f"FOR EACH ROW EXECUTE FUNCTION {VERSION_AUDIT}",
    "CREATE TRIGGER prompt_rollouts_guard BEFORE INSERT OR UPDATE OR DELETE ON prompt_rollouts "
    "FOR EACH ROW EXECUTE FUNCTION guard_prompt_rollout()",
    "CREATE TRIGGER prompt_rollouts_audit AFTER INSERT OR UPDATE ON prompt_rollouts "
    f"FOR EACH ROW EXECUTE FUNCTION {ROLLOUT_AUDIT}",
)


def _target() -> tuple[str, SchemaSet]:
    config = op.get_context().config
    if config is None:
        raise RuntimeError("run migrations through the Alembic command line (env.py sets the target)")
    schema: str = config.attributes["schema"]
    schema_set: SchemaSet = config.attributes["schema_set"]
    names = (
        schema, schema_set.app_role, schema_set.gateway_role, schema_set.platform_ops_role,
        schema_set.maintenance_role,
    )  # fmt: skip
    for name in names:
        if not _IDENTIFIER.fullmatch(name):
            raise ValueError(f"unsafe identifier {name!r}")
    return schema, schema_set


def upgrade() -> None:
    schema, roles = _target()
    ops, app = roles.platform_ops_role, roles.app_role
    op.execute("SET LOCAL lock_timeout = '3s'")
    for statement in TABLE_DDL:
        op.execute(statement)
    for table in TABLES:
        op.execute(f"ALTER TABLE {table} ENABLE ROW LEVEL SECURITY")
        op.execute(f"ALTER TABLE {table} FORCE ROW LEVEL SECURITY")
        op.execute(
            f"CREATE POLICY ops_all ON {table} FOR ALL TO {ops}, clinic_migrator "
            "USING (true) WITH CHECK (true)"
        )
        op.execute(f"GRANT SELECT ON {table} TO {ops}")
    # The columns the deploy job and the ops API set; approvals, times and hashes of existing rows are not
    # among them.
    op.execute(
        "GRANT INSERT (id, prompt_key, version, content_sha256, source_ref, status, eval_report_ref), "
        f"UPDATE (status, eval_report_ref) ON prompt_versions TO {ops}"
    )
    op.execute(
        "GRANT INSERT (id, prompt_version_id, tenant_id, percent, status), UPDATE (percent, status) "
        f"ON prompt_rollouts TO {ops}"
    )
    readers = f"{app}, {roles.gateway_role}, {roles.maintenance_role}"
    op.execute(f"CREATE POLICY runtime_read ON prompt_versions FOR SELECT TO {readers} USING (true)")
    op.execute(f"GRANT SELECT ON prompt_versions TO {readers}")
    # The tenant comes first, so a read without a tenant context fails on any row, shared ones included.
    op.execute(
        f"CREATE POLICY runtime_read ON prompt_rollouts FOR SELECT TO {app} "
        f"USING (tenant_id = (SELECT {schema}.current_tenant_id()) OR tenant_id IS NULL)"
    )
    op.execute(f"GRANT SELECT ON prompt_rollouts TO {app}")
    for ddl in GUARD_FUNCTIONS.values():
        op.execute(ddl.format(s=schema))
    for statement in TRIGGERS:
        op.execute(statement)
    op.execute(APPROVE_FUNCTION.format(s=schema))
    op.execute(f"REVOKE ALL ON FUNCTION {schema}.{APPROVE_SIGNATURE} FROM PUBLIC")
    op.execute(f"GRANT EXECUTE ON FUNCTION {schema}.{APPROVE_SIGNATURE} TO {ops}")


def _refuse_data_loss() -> None:
    """Rule M-12: the registry says which prompt each tenant ran; it goes only with a change record."""
    if context.get_x_argument(as_dictionary=True).get("allow_data_loss") == revision:
        return
    counts = (
        op.get_bind()
        .execute(
            text(
                "SELECT (SELECT count(*) FROM prompt_versions) AS prompt_versions,"
                " (SELECT count(*) FROM prompt_rollouts) AS prompt_rollouts"
            )
        )
        .one()
    )
    found = {name: value for name, value in counts._mapping.items() if value}
    if found:
        raise RuntimeError(
            f"p005 downgrade refused: rows this revision did not create exist {found} (data LLD 4.1 rule "
            "M-12); with an approved change record run again with -x allow_data_loss=p005."
        )


def downgrade() -> None:
    schema, _ = _target()
    _refuse_data_loss()
    op.execute("SET LOCAL lock_timeout = '3s'")
    op.execute(f"DROP FUNCTION {schema}.{APPROVE_SIGNATURE}")
    for table in TABLES:
        op.execute(f"DROP TABLE {table}")
    for signature in GUARD_FUNCTIONS:
        op.execute(f"DROP FUNCTION {schema}.{signature}")
