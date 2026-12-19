"""Inbox lookups: which tenants have webhook events to announce or to purge (P4-S04-T04, T05; backend LLD 7.6,
8.3; data LLD 3.17, RC-INT).

Expand revision, run as clinic_migrator with search_path set to the tenant schema (env.py). No table changes.

The worker asks across tenants, before it has a tenant context, the way the outbox relay does (0005 step 4):
- inbox_due_tenants(p_before, p_limit): tenants with rows still 'received' that arrived by p_before, the
  oldest first. The worker announces those rows (the local stand-in for the gateway's queue send, D-70, and
  the inbox.sweep job). Suspended and offboarding tenants are included: their patients' messages still get
  emergency replies (E05-S05-AC4), and processing decides what else they get.
- inbox_purge_tenants(p_clear_before, p_delete_before, p_limit): tenants with a payload due to be cleared or
  an ended row due to be deleted (RC-INT: payloads 30 days, rows 90 days).
Both return tenant ids only, at most p_limit, and refuse a missing argument or a limit outside 1 to 1000.
They are SECURITY DEFINER, owned by clinic_migrator, with a fixed search_path, and executable by the runtime
app role only. webhook_inbox is forced, so the owner reads it through the policy inbox_lookup (SELECT,
clinic_migrator only), open while app.inbox_lookup is on; the functions set app.tenant_id to the nil UUID,
which no tenant has, so tenant_isolation matches no row instead of failing, and put back the caller's values
before they return. The partial indexes ix_webhook_inbox_pending and ix_webhook_inbox_purge (0004) serve the
first two conditions; old ended rows are found by a scan, once a day.

Downgrade drops both functions and the policy; nothing is stored, so nothing is lost.

Revision ID: 0029
Revises: 0023
Create Date: 2026-12-20
"""

from collections.abc import Sequence

from alembic import op

from newtables import LOCK_TIMEOUT, OWNER, target

revision: str = "0029"
down_revision: str | None = "0023"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None
PHASE = "expand"

POLICY = "inbox_lookup"
LIMIT = 1000
NO_TENANT = "00000000-0000-0000-0000-000000000000"
# Settings are set inside the body: PostgreSQL refuses a SET clause naming a custom setting to a non-superuser
# (0005). set_config(..., true) lasts until the transaction ends, so the caller's values are put back.
_BODY = """
CREATE OR REPLACE FUNCTION {s}.{name}({params})
RETURNS SETOF uuid
LANGUAGE plpgsql VOLATILE SECURITY DEFINER
SET search_path = pg_catalog, pg_temp
AS $$
DECLARE
    prior_tenant text := current_setting('app.tenant_id', true);
    prior_lookup text := current_setting('app.inbox_lookup', true);
BEGIN
    IF {missing} OR p_limit IS NULL OR p_limit < 1 OR p_limit > {limit} THEN
        RAISE EXCEPTION USING ERRCODE = '22023',
            MESSAGE = '{name} needs every argument and a p_limit from 1 to {limit}';
    END IF;
    PERFORM pg_catalog.set_config('app.tenant_id', '{no_tenant}', true);
    PERFORM pg_catalog.set_config('app.inbox_lookup', 'on', true);
    RETURN QUERY {query};
    PERFORM pg_catalog.set_config('app.tenant_id', coalesce(prior_tenant, ''), true);
    PERFORM pg_catalog.set_config('app.inbox_lookup', coalesce(prior_lookup, ''), true);
END
$$"""
FUNCTIONS = {
    "inbox_due_tenants": (
        "p_before timestamptz, p_limit integer",
        "timestamptz, integer",
        "p_before IS NULL",
        "SELECT i.tenant_id FROM {s}.webhook_inbox AS i"
        " WHERE i.status = 'received' AND i.received_at <= p_before"
        " GROUP BY i.tenant_id ORDER BY min(i.received_at), i.tenant_id LIMIT p_limit",
    ),
    "inbox_purge_tenants": (
        "p_clear_before timestamptz, p_delete_before timestamptz, p_limit integer",
        "timestamptz, timestamptz, integer",
        "p_clear_before IS NULL OR p_delete_before IS NULL",
        "SELECT due.tenant_id FROM ("
        " SELECT i.tenant_id FROM {s}.webhook_inbox AS i"
        "  WHERE i.payload_ct IS NOT NULL AND i.purge_after <= p_clear_before"
        "    AND i.status IN ('processed', 'failed', 'ignored')"
        " UNION"
        " SELECT i.tenant_id FROM {s}.webhook_inbox AS i"
        "  WHERE i.status IN ('processed', 'failed', 'ignored') AND i.received_at < p_delete_before"
        ") AS due ORDER BY due.tenant_id LIMIT p_limit",
    ),
}


def upgrade() -> None:
    where = target()
    app_role = where.roles.app_role
    op.execute(f"SET LOCAL lock_timeout = '{LOCK_TIMEOUT}'")
    op.execute(f"DROP POLICY IF EXISTS {POLICY} ON webhook_inbox")
    op.execute(
        f"CREATE POLICY {POLICY} ON webhook_inbox AS PERMISSIVE FOR SELECT TO {OWNER} "
        "USING (current_setting('app.inbox_lookup', true) = 'on')"
    )
    for name, (params, types, missing, query) in FUNCTIONS.items():
        op.execute(
            _BODY.format(
                s=where.schema,
                name=name,
                params=params,
                missing=missing,
                limit=LIMIT,
                no_tenant=NO_TENANT,
                query=query.format(s=where.schema),
            )
        )
        op.execute(f"REVOKE ALL ON FUNCTION {where.schema}.{name}({types}) FROM PUBLIC")
        op.execute(f"GRANT EXECUTE ON FUNCTION {where.schema}.{name}({types}) TO {app_role}")


def downgrade() -> None:
    where = target()
    op.execute(f"SET LOCAL lock_timeout = '{LOCK_TIMEOUT}'")
    for name, (_, types, _, _) in FUNCTIONS.items():
        op.execute(f"DROP FUNCTION IF EXISTS {where.schema}.{name}({types})")
    op.execute(f"DROP POLICY IF EXISTS {POLICY} ON webhook_inbox")
