"""Waiting-hall screens: a doctor's room at a branch and the lookups of a screen's tenant (E13-S04-T02, T03;
E13-S03-AC2 "Dr Iyer in room 14"; decision D-96; backend LLD 7.3, data LLD 3.6).

Expand revision, run as clinic_migrator with search_path set to the tenant schema (env.py).

1. doctor_branches.room, NULL until the doctor's branch settings name one: 1 to 20 ASCII letters, digits,
   spaces, '/' and '-', starting with a letter or digit, the rule of the transfer room (no dot, so it cannot
   read as a link). Call next stamps it on a token that has no room yet. Adding a column without a default
   rewrites no row; its check is added NOT VALID, then validated (rule M-5).
2. A TV has no staff session, so the tenant of its call comes from the screen itself, the way a staff
   session's comes from resolve_staff_session:
   - display_device_for(p_device_id): the tenant and id of a screen waiting to be paired, for the TV's
     request for a pairing code. A paired or revoked screen is not answered, so its id tells nobody anything.
   - display_device_for_token(p_token_hash): the tenant and id of the paired screen whose device token has
     this SHA-256 hash, for the feed; the unique partial index ux_display_devices_token serves it. A token
     that is not yet paired or was revoked is not answered.
   Both return at most one row of ids only and refuse a NULL argument. They are SECURITY DEFINER, owned by
   clinic_migrator, with search_path pinned to pg_catalog, pg_temp, and executable by the runtime app role
   only. display_devices is forced, so the owner reads it through the policy display_lookup (SELECT,
   clinic_migrator only), open while app.display_lookup is on; the functions set app.tenant_id to the nil
   UUID, which no tenant has, so tenant_isolation matches no row instead of failing, and put back the
   caller's values before they return (as revision 0029).

Downgrade refuses, with counts only, while a doctor's room is set (rule M-12; -x allow_data_loss=0057
overrides it), then drops the functions, the policy, the check and the column.

Revision ID: 0057
Revises: 0056
Create Date: 2026-12-26
"""

from collections.abc import Sequence

from alembic import op

from clinic.db.unfinished import step_by_step
from newtables import OWNER, refuse_data_loss, target
from steps import Steps

revision: str = "0057"
down_revision: str | None = "0056"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None
PHASE = "expand"

ADD_COLUMN = "ALTER TABLE doctor_branches ADD COLUMN IF NOT EXISTS room text"
CHECKS = {
    "ck_doctor_branches_room": ("doctor_branches", "CHECK (room ~ '^[A-Za-z0-9][A-Za-z0-9 /-]{0,19}$')"),
}
POLICY = "display_lookup"
NO_TENANT = "00000000-0000-0000-0000-000000000000"
# Settings are set inside the body: PostgreSQL refuses a SET clause naming a custom setting to a non-superuser
# (0005). set_config(..., true) lasts until the transaction ends, so the caller's values are put back.
_BODY = """
CREATE OR REPLACE FUNCTION {s}.{name}({param})
RETURNS TABLE (tenant_id uuid, device_id uuid)
LANGUAGE plpgsql VOLATILE SECURITY DEFINER
SET search_path = pg_catalog, pg_temp
AS $$
DECLARE
    prior_tenant text := current_setting('app.tenant_id', true);
    prior_lookup text := current_setting('app.display_lookup', true);
BEGIN
    IF {arg} IS NULL THEN
        RAISE EXCEPTION USING ERRCODE = '22023', MESSAGE = '{name} needs its argument';
    END IF;
    PERFORM pg_catalog.set_config('app.tenant_id', '{no_tenant}', true);
    PERFORM pg_catalog.set_config('app.display_lookup', 'on', true);
    RETURN QUERY SELECT d.tenant_id, d.id FROM {s}.display_devices AS d WHERE {where} LIMIT 1;
    PERFORM pg_catalog.set_config('app.tenant_id', coalesce(prior_tenant, ''), true);
    PERFORM pg_catalog.set_config('app.display_lookup', coalesce(prior_lookup, ''), true);
END
$$"""
FUNCTIONS = {
    "display_device_for": (
        "p_device_id uuid",
        "uuid",
        "p_device_id",
        "d.id = p_device_id AND d.status = 'pairing'",
    ),
    "display_device_for_token": (
        "p_token_hash bytea",
        "bytea",
        "p_token_hash",
        "d.device_token_hash = p_token_hash AND d.status = 'active'",
    ),
}


def upgrade() -> None:
    where = target()
    s = where.schema
    with step_by_step(op.get_context(), s, "upgrade", "0056", revision):
        steps = Steps(revision, "upgrade", where)
        steps.run("added doctor_branches.room", ADD_COLUMN)
        steps.add_checks(CHECKS)
        steps.run(
            "created the display lookups",
            f"DROP POLICY IF EXISTS {POLICY} ON display_devices",
            f"CREATE POLICY {POLICY} ON display_devices AS PERMISSIVE FOR SELECT TO {OWNER} "
            "USING (current_setting('app.display_lookup', true) = 'on')",
            *(
                _BODY.format(s=s, name=name, param=param, arg=arg, where=condition, no_tenant=NO_TENANT)
                for name, (param, _, arg, condition) in FUNCTIONS.items()
            ),
            *(
                f"REVOKE ALL ON FUNCTION {s}.{name}({kind}) FROM PUBLIC"
                for name, (_, kind, _, _) in FUNCTIONS.items()
            ),
            *(
                f"GRANT EXECUTE ON FUNCTION {s}.{name}({kind}) TO {where.roles.app_role}"
                for name, (_, kind, _, _) in FUNCTIONS.items()
            ),
        )
    steps.report()


def downgrade() -> None:
    where = target()
    s = where.schema
    refuse_data_loss(revision, {"doctor_branches": "room IS NOT NULL"})
    with step_by_step(op.get_context(), s, "downgrade", revision, "0056"):
        steps = Steps(revision, "downgrade", where)
        steps.run(
            "dropped the display lookups",
            *(f"DROP FUNCTION IF EXISTS {s}.{name}({kind})" for name, (_, kind, _, _) in FUNCTIONS.items()),
            f"DROP POLICY IF EXISTS {POLICY} ON display_devices",
        )
        steps.run(
            "dropped doctor_branches.room",
            "ALTER TABLE doctor_branches DROP CONSTRAINT IF EXISTS ck_doctor_branches_room",
            "ALTER TABLE doctor_branches DROP COLUMN IF EXISTS room",
        )
    steps.report()
