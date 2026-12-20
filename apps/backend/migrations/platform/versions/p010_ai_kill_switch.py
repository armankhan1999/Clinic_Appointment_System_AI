"""The hospital's AI switch, set from the staff API (P6-S08-T03; data LLD 3.2; NFR-AI-4).

Platform history, shared cluster only. No table changes: tenant_controls (p001) holds ai_enabled and
ai_disabled_reason, forced, and only the ops role and the owner may change it.

- set_tenant_ai_enabled(p_enabled, p_reason, p_actor) switches AI on or off for the tenant in context only,
  through current_tenant_id() (p002), which fails closed with 42501 without a tenant. Switching off needs a
  reason of 1 to 500 characters; switching on clears it. `p_actor` (1 to 80 characters, such as
  `staff:<uuid>`) goes to updated_by. The row is locked, the version raised, and the earlier value returned,
  so the caller audits before and after (`ai.kill_switch_changed` in the tenant's audit log).
- SECURITY DEFINER, owned by clinic_migrator, search pg_catalog then pg_temp, executable by the app role
  only. Fixed error texts: no reason or actor is ever quoted in one. Operators keep switching any tenant
  with the ops role's own rights on the table.

p010 was reserved for this function; p011 was applied first, so this revision follows it.

Downgrade drops the function. The switch keeps its value; only operators can change it until p010 is back.

Revision ID: p010
Revises: p011
Create Date: 2026-12-21
"""

import re
from collections.abc import Sequence

from alembic import op

from clinic.config import SchemaSet

revision: str = "p010"
down_revision: str | None = "p011"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None
PHASE = "expand"

_IDENTIFIER = re.compile(r"[a-z_][a-z0-9_]{0,62}")
SIGNATURE = "set_tenant_ai_enabled(boolean, text, text)"
FUNCTION = """
CREATE FUNCTION {s}.set_tenant_ai_enabled(p_enabled boolean, p_reason text, p_actor text) RETURNS boolean
    LANGUAGE plpgsql VOLATILE SECURITY DEFINER SET search_path = pg_catalog, pg_temp
AS $$
DECLARE
    v_tenant uuid := {s}.current_tenant_id();
    v_before boolean;
BEGIN
    IF p_enabled IS NULL THEN
        RAISE EXCEPTION USING ERRCODE = '22023', MESSAGE = 'say whether AI is on or off';
    END IF;
    IF p_actor IS NULL OR char_length(p_actor) NOT BETWEEN 1 AND 80 THEN
        RAISE EXCEPTION USING ERRCODE = '22023', MESSAGE = 'actor must be 1 to 80 characters';
    END IF;
    IF NOT p_enabled AND (p_reason IS NULL OR char_length(btrim(p_reason)) NOT BETWEEN 1 AND 500) THEN
        RAISE EXCEPTION USING ERRCODE = '22023', MESSAGE = 'a reason of 1 to 500 characters is needed';
    END IF;
    SELECT c.ai_enabled INTO v_before FROM {s}.tenant_controls c WHERE c.tenant_id = v_tenant FOR UPDATE;
    IF NOT FOUND THEN
        RAISE EXCEPTION USING ERRCODE = '42501', MESSAGE = 'no controls for this tenant';
    END IF;
    UPDATE {s}.tenant_controls c
       SET ai_enabled = p_enabled,
           ai_disabled_reason = CASE WHEN p_enabled THEN NULL ELSE btrim(p_reason) END,
           updated_at = now(),
           updated_by = p_actor,
           version = c.version + 1
     WHERE c.tenant_id = v_tenant;
    RETURN v_before;
END
$$"""


def _target() -> tuple[str, SchemaSet]:
    config = op.get_context().config
    if config is None:
        raise RuntimeError("run migrations through the Alembic command line (env.py sets the target)")
    schema: str = config.attributes["schema"]
    roles: SchemaSet = config.attributes["schema_set"]
    for name in (schema, roles.app_role):
        if not _IDENTIFIER.fullmatch(name):
            raise ValueError(f"unsafe identifier {name!r}")
    return schema, roles


def upgrade() -> None:
    schema, roles = _target()
    op.execute("SET LOCAL lock_timeout = '3s'")
    op.execute(FUNCTION.format(s=schema))
    op.execute(f"REVOKE ALL ON FUNCTION {schema}.{SIGNATURE} FROM PUBLIC")
    op.execute(f"GRANT EXECUTE ON FUNCTION {schema}.{SIGNATURE} TO {roles.app_role}")


def downgrade() -> None:
    schema, _ = _target()
    op.execute("SET LOCAL lock_timeout = '3s'")
    op.execute(f"DROP FUNCTION IF EXISTS {schema}.{SIGNATURE}")
