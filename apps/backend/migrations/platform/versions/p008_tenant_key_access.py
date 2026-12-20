"""Runtime access to tenant data keys (P4-S04-T03; data LLD 2.5 template T2, 5.5, 5.6; ADR-212; CTL-08).

Platform history, shared cluster only. No table changes: tenant_data_keys exists (p001), forced, and so far
only the ops role and the owner reach it. The processes that encrypt fields (api, gateway, worker and
maintenance jobs) need their tenant's wrapped data keys, and the first use for a tenant needs to store them.

- tenant_read (SELECT) shows the app, gateway and maintenance roles the rows of the tenant in context only,
  through platform.current_tenant_id() (p002), which fails closed with 42501 without a tenant. They may read
  those rows and nothing else: no runtime role may insert, change or delete a key. Rotation, retirement and
  destruction stay with the ops role.
- tenant_kms_key_ref() returns the tenant's key reference from the catalog, for the tenant in context only.
- add_first_tenant_data_key(p_purpose, p_wrapped_key) stores version 1 of one purpose's key for the tenant in
  context, and does nothing when that tenant already has a version 1 (ON CONFLICT DO NOTHING): of two
  processes that both make a first key, the second one's insert is skipped. The caller always reads the
  active key back afterwards and uses that one, so the loser encrypts with the winner's key. Only the
  purposes of ck_tenant_data_keys_purpose are accepted, the wrapped key must be 1 to 4096 bytes, and a
  closed tenant gets no key.
- Both functions are SECURITY DEFINER, owned by clinic_migrator, search pg_catalog then pg_temp, and are
  executable by the app, gateway and maintenance roles only. Their errors have fixed texts: no key, wrapped
  key or key reference ever appears in one.
- Every insert, change and deletion of a key is audited (audit_row_change, p002) with its id, tenant,
  purpose, version and status: never the wrapped key or the key reference.

Downgrade drops the functions, the trigger and the policy and takes the grants back. Keys stored meanwhile
stay: they belong to p001's table, and dropping them would make the tenants' encrypted fields unreadable.

Revision ID: p008
Revises: p006 (temporarily; p007 once the worker branch is merged)
Create Date: 2026-12-20
"""

import re
from collections.abc import Sequence

from alembic import op

from clinic.config import SchemaSet

revision: str = "p008"
# p007 (job runs) is on the worker branch. Until it is merged this sits on p006 so it can be tested; the
# merge re-points it to "p007".
down_revision: str | None = "p007"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None
PHASE = "expand"

_IDENTIFIER = re.compile(r"[a-z_][a-z0-9_]{0,62}")
READ_COLUMNS = "tenant_id, purpose, key_version, wrapped_key, kms_key_arn, status"
KEY_AUDIT_COLUMNS = "'tenant_data_key', 'id', 'tenant_id', 'purpose', 'key_version', 'status'"
MAX_WRAPPED_BYTES = 4096

# {s} is the platform schema. current_tenant_id() raises 42501 without a tenant context, before any read.
FUNCTIONS = {
    "tenant_kms_key_ref()": """
CREATE FUNCTION {s}.tenant_kms_key_ref() RETURNS text
    LANGUAGE plpgsql STABLE SECURITY DEFINER SET search_path = pg_catalog, pg_temp
AS $$
DECLARE
    v_tenant uuid := {s}.current_tenant_id();
    v_ref text;
BEGIN
    SELECT t.kms_key_arn INTO v_ref FROM {s}.tenants t WHERE t.id = v_tenant AND t.status <> 'closed';
    RETURN v_ref;
END
$$""",
    "add_first_tenant_data_key(text, bytea)": """
CREATE FUNCTION {s}.add_first_tenant_data_key(p_purpose text, p_wrapped_key bytea) RETURNS void
    LANGUAGE plpgsql VOLATILE SECURITY DEFINER SET search_path = pg_catalog, pg_temp
AS $$
DECLARE
    v_tenant uuid := {s}.current_tenant_id();
    v_ref text;
BEGIN
    IF p_purpose IS NULL OR p_purpose NOT IN ('field_encryption', 'blind_index') THEN
        RAISE EXCEPTION USING ERRCODE = '22023', MESSAGE = 'unknown data key purpose';
    END IF;
    IF p_wrapped_key IS NULL OR octet_length(p_wrapped_key) NOT BETWEEN 1 AND {max_wrapped} THEN
        RAISE EXCEPTION USING ERRCODE = '22023', MESSAGE = 'wrapped key must be 1 to {max_wrapped} bytes';
    END IF;
    SELECT t.kms_key_arn INTO v_ref FROM {s}.tenants t WHERE t.id = v_tenant AND t.status <> 'closed';
    IF v_ref IS NULL THEN
        RAISE EXCEPTION USING ERRCODE = '42501', MESSAGE = 'no data key for this tenant';
    END IF;
    INSERT INTO {s}.tenant_data_keys (tenant_id, purpose, key_version, wrapped_key, kms_key_arn, status)
    VALUES (v_tenant, p_purpose, 1, p_wrapped_key, v_ref, 'active')
    ON CONFLICT DO NOTHING;
END
$$""",
}


def _target() -> tuple[str, SchemaSet]:
    config = op.get_context().config
    if config is None:
        raise RuntimeError("run migrations through the Alembic command line (env.py sets the target)")
    schema: str = config.attributes["schema"]
    schema_set: SchemaSet = config.attributes["schema_set"]
    names = (schema, schema_set.app_role, schema_set.gateway_role, schema_set.maintenance_role)
    for name in names:
        if not _IDENTIFIER.fullmatch(name):
            raise ValueError(f"unsafe identifier {name!r}")
    return schema, schema_set


def _runtime_roles(roles: SchemaSet) -> str:
    return f"{roles.app_role}, {roles.gateway_role}, {roles.maintenance_role}"


def upgrade() -> None:
    schema, roles = _target()
    runtime = _runtime_roles(roles)
    op.execute("SET LOCAL lock_timeout = '3s'")
    op.execute(
        f"CREATE POLICY tenant_read ON tenant_data_keys FOR SELECT TO {runtime} "
        f"USING (tenant_id = (SELECT {schema}.current_tenant_id()))"
    )
    op.execute(f"GRANT SELECT ({READ_COLUMNS}) ON tenant_data_keys TO {runtime}")
    op.execute(f"REVOKE ALL ON FUNCTION {schema}.current_tenant_id() FROM PUBLIC")
    op.execute(f"GRANT EXECUTE ON FUNCTION {schema}.current_tenant_id() TO {runtime}")
    for signature, ddl in FUNCTIONS.items():
        op.execute(ddl.format(s=schema, max_wrapped=MAX_WRAPPED_BYTES))
        op.execute(f"REVOKE ALL ON FUNCTION {schema}.{signature} FROM PUBLIC")
        op.execute(f"GRANT EXECUTE ON FUNCTION {schema}.{signature} TO {runtime}")
    op.execute(
        "CREATE TRIGGER audit_tenant_data_keys AFTER INSERT OR UPDATE OR DELETE ON tenant_data_keys "
        f"FOR EACH ROW EXECUTE FUNCTION {schema}.audit_row_change({KEY_AUDIT_COLUMNS})"
    )


def downgrade() -> None:
    schema, roles = _target()
    runtime = _runtime_roles(roles)
    op.execute("SET LOCAL lock_timeout = '3s'")
    op.execute("DROP TRIGGER IF EXISTS audit_tenant_data_keys ON tenant_data_keys")
    for signature in FUNCTIONS:
        op.execute(f"DROP FUNCTION IF EXISTS {schema}.{signature}")
    # The app role keeps current_tenant_id(), which p002 granted it.
    op.execute(f"REVOKE EXECUTE ON FUNCTION {schema}.current_tenant_id() FROM {roles.gateway_role}")
    op.execute(f"REVOKE EXECUTE ON FUNCTION {schema}.current_tenant_id() FROM {roles.maintenance_role}")
    # p001 granted the runtime roles nothing on the table, so all of their rights on it are p008's.
    op.execute(f"REVOKE ALL ON tenant_data_keys FROM {runtime}")
    op.execute("DROP POLICY IF EXISTS tenant_read ON tenant_data_keys")
