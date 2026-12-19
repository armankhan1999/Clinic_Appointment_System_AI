"""Runs of scheduled jobs, and the tenants they run for (P4-S03-T02, P2-S09-T01; data LLD 3.2, 2.4; backend
LLD 8.5; decision D-72).

- job_runs has one row per job, tenant and window. Its unique key is what makes each window run once: the
  scheduler's leader inserts the row with ON CONFLICT DO NOTHING and starts only what it inserted, so a
  second leader during a failover starts nothing twice.
- The scheduler inserts the row in the tenant's own transaction, with the outbox event that starts the run,
  so a run is never recorded without being started. It does that as the app role, and the worker records the
  end as the role the job runs as. Both see their tenant's rows only (policy tenant_runs) and write only the
  columns they need. Jobs without a tenant get their own grant with the first of them.
- list_active_tenants now returns the status and also lists suspended tenants, which keep their compliance
  jobs and the reminders for appointments already booked (D-72). Its result type changes, so it is dropped
  and created again; no release calls the old one.

Downgrade (rule M-12) refuses while runs are recorded: they are the evidence that retention ran. Run it with
-x allow_data_loss=p007 under a change record.

Revision ID: p007
Revises: p006
Create Date: 2026-12-17
"""

import re
from collections.abc import Sequence

from alembic import context, op
from sqlalchemy import text

from clinic.config import SchemaSet

revision: str = "p007"
down_revision: str | None = "p006"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None
PHASE = "expand"

_IDENTIFIER = re.compile(r"[a-z_][a-z0-9_]{0,62}")

TABLE_DDL = (
    """
CREATE TABLE job_runs (
    id uuid NOT NULL DEFAULT gen_random_uuid(),
    job_name text NOT NULL,
    db_cluster_id uuid,
    tenant_id uuid,
    scope_key text NOT NULL DEFAULT '',
    window_start timestamptz NOT NULL,
    started_at timestamptz NOT NULL DEFAULT now(),
    finished_at timestamptz,
    status text NOT NULL DEFAULT 'running',
    rows_affected bigint,
    error_code text,
    error_detail text,
    lease_owner text NOT NULL,
    CONSTRAINT pk_job_runs PRIMARY KEY (id),
    CONSTRAINT uq_job_runs_window UNIQUE NULLS NOT DISTINCT (job_name, tenant_id, scope_key, window_start),
    CONSTRAINT ck_job_runs_status CHECK (status IN ('running', 'succeeded', 'failed', 'skipped')),
    CONSTRAINT ck_job_runs_finished_at CHECK ((status = 'running') = (finished_at IS NULL)),
    CONSTRAINT ck_job_runs_rows_affected CHECK (rows_affected >= 0),
    CONSTRAINT ck_job_runs_text CHECK (
        char_length(job_name) BETWEEN 1 AND 100 AND char_length(scope_key) <= 200
        AND char_length(error_code) BETWEEN 1 AND 100 AND char_length(error_detail) <= 2000
        AND char_length(lease_owner) BETWEEN 1 AND 200
    )
)""",
    "CREATE INDEX ix_job_runs_job_name_started_at ON job_runs (job_name, started_at DESC)",
)
READ_COLUMNS = "id, job_name, tenant_id, scope_key, window_start, status"
START_COLUMNS = "job_name, tenant_id, window_start, lease_owner"
END_COLUMNS = "finished_at, status, rows_affected, error_code"

SIGNATURE = "list_active_tenants()"
# {s} is the platform schema.
NEW_FUNCTION = """
CREATE FUNCTION {s}.list_active_tenants()
RETURNS TABLE (tenant_id uuid, db_cluster_id uuid, timezone text, is_canary boolean, status text)
    LANGUAGE sql STABLE SECURITY DEFINER SET search_path = pg_catalog, pg_temp
AS $$
    SELECT t.id, t.db_cluster_id, t.timezone, t.is_canary, t.status
      FROM {s}.tenants t
     WHERE t.status IN ('active', 'suspended')
     ORDER BY t.id
$$"""
# As p001 created it and p002 left it.
OLD_FUNCTION = """
CREATE FUNCTION {s}.list_active_tenants()
RETURNS TABLE (tenant_id uuid, db_cluster_id uuid, timezone text, is_canary boolean)
    LANGUAGE sql STABLE SECURITY DEFINER SET search_path = pg_catalog, pg_temp
AS $$
    SELECT t.id, t.db_cluster_id, t.timezone, t.is_canary
      FROM {s}.tenants t
     WHERE t.status = 'active'
     ORDER BY t.id
$$"""


def _target() -> tuple[str, SchemaSet]:
    config = op.get_context().config
    if config is None:
        raise RuntimeError("run migrations through the Alembic command line (env.py sets the target)")
    schema: str = config.attributes["schema"]
    roles: SchemaSet = config.attributes["schema_set"]
    for name in (schema, roles.app_role, roles.platform_ops_role, roles.maintenance_role):
        if not _IDENTIFIER.fullmatch(name):
            raise ValueError(f"unsafe identifier {name!r}")
    return schema, roles


def _replace_function(ddl: str, schema: str, roles: SchemaSet) -> None:
    op.execute(f"DROP FUNCTION {schema}.{SIGNATURE}")
    op.execute(ddl.format(s=schema))
    op.execute(f"REVOKE ALL ON FUNCTION {schema}.{SIGNATURE} FROM PUBLIC")
    op.execute(
        f"GRANT EXECUTE ON FUNCTION {schema}.{SIGNATURE} TO {roles.app_role}, {roles.maintenance_role}"
    )


def upgrade() -> None:
    schema, roles = _target()
    app, maintenance, ops = roles.app_role, roles.maintenance_role, roles.platform_ops_role
    op.execute("SET LOCAL lock_timeout = '3s'")
    for statement in TABLE_DDL:
        op.execute(statement)
    op.execute("ALTER TABLE job_runs ENABLE ROW LEVEL SECURITY")
    op.execute("ALTER TABLE job_runs FORCE ROW LEVEL SECURITY")
    op.execute(
        f"CREATE POLICY ops_all ON job_runs FOR ALL TO {ops}, clinic_migrator USING (true) WITH CHECK (true)"
    )
    op.execute(f"GRANT EXECUTE ON FUNCTION {schema}.current_tenant_id() TO {maintenance}")  # for the policy
    op.execute(
        f"CREATE POLICY tenant_runs ON job_runs FOR ALL TO {app}, {maintenance} "
        f"USING (tenant_id = (SELECT {schema}.current_tenant_id())) "
        f"WITH CHECK (tenant_id = (SELECT {schema}.current_tenant_id()))"
    )
    op.execute(f"GRANT SELECT ON job_runs TO {ops}")
    op.execute(f"GRANT SELECT ({READ_COLUMNS}), INSERT ({START_COLUMNS}) ON job_runs TO {app}")
    op.execute(f"GRANT SELECT ({READ_COLUMNS}) ON job_runs TO {maintenance}")
    op.execute(f"GRANT UPDATE ({END_COLUMNS}) ON job_runs TO {app}, {maintenance}")
    _replace_function(NEW_FUNCTION, schema, roles)


def _refuse_data_loss() -> None:
    if context.get_x_argument(as_dictionary=True).get("allow_data_loss") == revision:
        return
    runs = op.get_bind().execute(text("SELECT count(*) FROM job_runs")).scalar_one()
    if runs:
        raise RuntimeError(
            f"p007 downgrade refused: {runs} job runs are recorded (data LLD 4.1 rule M-12); with an "
            "approved change record run again with -x allow_data_loss=p007."
        )


def downgrade() -> None:
    schema, roles = _target()
    _refuse_data_loss()
    op.execute("SET LOCAL lock_timeout = '3s'")
    _replace_function(OLD_FUNCTION, schema, roles)
    op.execute("DROP TABLE job_runs")
    op.execute(f"REVOKE EXECUTE ON FUNCTION {schema}.current_tenant_id() FROM {roles.maintenance_role}")
