"""Two-person approval of channel routes and the unrouted-webhook record (P2-S03-T01; data LLD 2.5, 3.2, 4.1;
P2-S03-AC2, AC6).

Platform history, shared cluster only. channel_routes exists (p001), so this revision follows the rules for
existing tables:

1. Transaction one, lock_timeout = '3s' (rule M-3): add changed_by_kind (constant default, stored in the
   catalog with no rewrite, rule M-7), requested_by_operator_id, approved_by_operator_id and effective_at
   (nullable); add the CHECKs and the foreign keys to operators NOT VALID (rule M-5); create
   unrouted_webhooks, born final (rule M-11); create the route functions and triggers and narrow the ops
   role's privileges.
2. Autocommit: VALIDATE CONSTRAINT for each, which takes only SHARE UPDATE EXCLUSIVE, so routing reads and
   writes go on (rule M-5).

If the connection drops after step 1 commits, the revision is not yet stamped; running it again sees
unrouted_webhooks and goes straight to step 2, which is safe to repeat.

Operators change routes only through two SECURITY DEFINER functions, each given the hash of the
operator's session and taking the operator from it (operator_for_session(), p002):
request_channel_route_change adds a pending_approval row requested by that operator, and
approve_channel_route_change, run by a different operator, disables the
active row it replaces and activates the change with effective_at (P2-S03-AC6). Both accept only a tenant
that is onboarding or active. Approval checks it again with the tenant row locked FOR SHARE, which a
concurrent status change (FOR NO KEY UPDATE) waits for, so a tenant suspended after the request gets no new
route; the guard repeats the check on every activation. The ops role keeps SELECT
and DELETE only. guard_channel_route keeps a route's target fixed, moves status forward only (pending,
active, disabled), refuses to delete an active route, and accepts system routes only from the table owner
(migrations and seeds). resolve_channel_route (p001) returns active rows only, so a pending change routes
nothing. Every change is audited with before and after values (audit_row_change, p002).

unrouted_webhooks keeps nothing about the sender: no payload, no sender number, no message ID and no
signature result, since a request whose signature fails is refused before anything is written (D-60,
P2-S03-AC2, data LLD 3.2). The provider name, our account's key and the event type are checked to be short
identifiers, so no message text fits. The gateway may only insert those three columns; operations read and
delete (7-day retention).

Downgrade (rule M-12) refuses while unrouted rows or operator approval data exist, unless run with
-x allow_data_loss=p004.

Revision ID: p004
Revises: p003
Create Date: 2026-12-15
"""

import re
from collections.abc import Sequence

from alembic import context, op
from sqlalchemy import text

from clinic.config import SchemaSet

revision: str = "p004"
down_revision: str | None = "p003"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None
PHASE = "expand"

_IDENTIFIER = re.compile(r"[a-z_][a-z0-9_]{0,62}")

ROUTE_COLUMNS = (
    "ADD COLUMN changed_by_kind text NOT NULL DEFAULT 'system'",
    "ADD COLUMN requested_by_operator_id uuid",
    "ADD COLUMN approved_by_operator_id uuid",
    "ADD COLUMN effective_at timestamptz",
)
# name -> definition; each is added NOT VALID, then validated (rule M-5).
ROUTE_CONSTRAINTS = {
    "ck_channel_routes_changed_by_kind": "CHECK (changed_by_kind IN ('system', 'operator'))",
    "ck_channel_routes_requested_by": (
        "CHECK (changed_by_kind <> 'operator' OR requested_by_operator_id IS NOT NULL)"
    ),
    # Data LLD 3.2, word for word.
    "ck_channel_routes_two_person": (
        "CHECK (changed_by_kind <> 'operator' OR status <> 'active' OR (approved_by_operator_id IS NOT NULL "
        "AND approved_by_operator_id IS DISTINCT FROM requested_by_operator_id))"
    ),
    "ck_channel_routes_effective_at": (
        "CHECK (changed_by_kind <> 'operator' OR status <> 'active' OR effective_at IS NOT NULL)"
    ),
    "fk_channel_routes_requested_by_operator_id": (
        "FOREIGN KEY (requested_by_operator_id) REFERENCES operators (id) ON DELETE RESTRICT"
    ),
    "fk_channel_routes_approved_by_operator_id": (
        "FOREIGN KEY (approved_by_operator_id) REFERENCES operators (id) ON DELETE RESTRICT"
    ),
}

UNROUTED_DDL = (
    """
CREATE TABLE unrouted_webhooks (
    id uuid NOT NULL DEFAULT gen_random_uuid(),
    provider text NOT NULL,
    external_key text,
    event_type text,
    received_at timestamptz NOT NULL DEFAULT now(),
    CONSTRAINT pk_unrouted_webhooks PRIMARY KEY (id),
    CONSTRAINT ck_unrouted_webhooks_provider CHECK (provider ~ '^[a-z][a-z0-9_]{1,39}$'),
    -- Our own account's identity, as in channel_routes.external_key, never the sender's: an account number,
    -- a phone number ID or one of our own addresses. No spaces, so no text.
    CONSTRAINT ck_unrouted_webhooks_external_key CHECK (
        external_key ~ '^[A-Za-z0-9+][A-Za-z0-9_.:+@-]{0,199}$'
    ),
    -- The provider's event type only, for example messages or payment.captured: no spaces, so no text.
    CONSTRAINT ck_unrouted_webhooks_event_type CHECK (event_type ~ '^[A-Za-z0-9_.:-]{1,100}$')
)""",
    "CREATE INDEX ix_unrouted_webhooks_received_at ON unrouted_webhooks (received_at)",
)

# The route columns an audit row records: all of them, none is free text. {s} is the platform schema.
ROUTE_AUDIT_COLUMNS = (
    "'channel_route', 'id', 'tenant_id', 'branch_id', 'channel', 'external_key', 'channel_account_id', "
    "'status', 'changed_by_kind', 'requested_by_operator_id', 'approved_by_operator_id', 'effective_at', "
    "'version'"
)
GUARD_FUNCTION = """
CREATE FUNCTION {s}.guard_channel_route() RETURNS trigger
    LANGUAGE plpgsql SET search_path = pg_catalog, pg_temp
AS $$
DECLARE
    v_tenant_status text;
    v_owner boolean := current_user = (SELECT pg_catalog.pg_get_userbyid(c.relowner)
                                         FROM pg_catalog.pg_class c WHERE c.oid = TG_RELID);
    -- The operator of the session an operator function resolved (operator_for_session, p002). Honoured only
    -- for the owner: only the owner's definer functions set it after checking a session.
    v_actor uuid;
BEGIN
    IF v_owner THEN
        v_actor := NULLIF(current_setting('slotsense.acting_operator_id', true), '')::uuid;
    END IF;
    IF TG_OP = 'DELETE' THEN
        IF OLD.status = 'active' THEN
            RAISE EXCEPTION USING ERRCODE = '42501',
                MESSAGE = 'an active route is replaced or disabled, not deleted';
        END IF;
        RETURN OLD;
    END IF;
    IF TG_OP = 'INSERT' THEN
        IF NEW.changed_by_kind = 'operator' THEN
            IF NEW.status <> 'pending_approval' OR NEW.approved_by_operator_id IS NOT NULL
               OR NEW.effective_at IS NOT NULL
               OR NEW.requested_by_operator_id IS DISTINCT FROM v_actor THEN
                RAISE EXCEPTION USING ERRCODE = '42501',
                    MESSAGE = 'an operator route change starts as a request by the acting operator';
            END IF;
        ELSIF NOT v_owner THEN
            RAISE EXCEPTION USING ERRCODE = '42501', MESSAGE = 'system routes come from migrations and seeds';
        END IF;
        RETURN NEW;
    END IF;
    IF NEW.id IS DISTINCT FROM OLD.id OR NEW.tenant_id IS DISTINCT FROM OLD.tenant_id
       OR NEW.branch_id IS DISTINCT FROM OLD.branch_id OR NEW.channel IS DISTINCT FROM OLD.channel
       OR NEW.external_key IS DISTINCT FROM OLD.external_key
       OR NEW.channel_account_id IS DISTINCT FROM OLD.channel_account_id
       OR NEW.changed_by_kind IS DISTINCT FROM OLD.changed_by_kind
       OR NEW.requested_by_operator_id IS DISTINCT FROM OLD.requested_by_operator_id
       OR NEW.created_at IS DISTINCT FROM OLD.created_at THEN
        RAISE EXCEPTION USING ERRCODE = '42501', MESSAGE = 'a route keeps its target; request a new route';
    END IF;
    IF OLD.status = 'disabled' OR (OLD.status = 'active' AND NEW.status <> 'disabled') THEN
        RAISE EXCEPTION USING ERRCODE = '42501',
            MESSAGE = 'a route moves forward only: pending, active, disabled';
    END IF;
    IF OLD.status = 'pending_approval' AND NEW.status = 'active' THEN
        SELECT t.status INTO v_tenant_status FROM {s}.tenants t WHERE t.id = NEW.tenant_id FOR SHARE;
        IF v_tenant_status IS NULL OR v_tenant_status NOT IN ('onboarding', 'active') THEN
            RAISE EXCEPTION USING ERRCODE = '42501',
                MESSAGE = 'routes change only for an onboarding or active tenant';
        END IF;
        IF NEW.changed_by_kind = 'operator' THEN
            IF NEW.approved_by_operator_id = NEW.requested_by_operator_id THEN
                RAISE EXCEPTION USING ERRCODE = '42501', MESSAGE = 'segregation_of_duties';
            END IF;
            IF NEW.approved_by_operator_id IS DISTINCT FROM v_actor THEN
                RAISE EXCEPTION USING ERRCODE = '42501', MESSAGE = 'the approver is the acting operator';
            END IF;
        END IF;
    ELSIF NEW.approved_by_operator_id IS DISTINCT FROM OLD.approved_by_operator_id
          OR NEW.effective_at IS DISTINCT FROM OLD.effective_at THEN
        RAISE EXCEPTION USING ERRCODE = '42501',
            MESSAGE = 'an approval is recorded when the route is approved';
    END IF;
    NEW.updated_at := now();
    NEW.version := OLD.version + 1;
    RETURN NEW;
END
$$"""
TRIGGERS = (
    "CREATE TRIGGER channel_routes_guard BEFORE INSERT OR UPDATE OR DELETE ON channel_routes "
    "FOR EACH ROW EXECUTE FUNCTION guard_channel_route()",
    "CREATE TRIGGER channel_routes_audit AFTER INSERT OR UPDATE OR DELETE ON channel_routes "
    f"FOR EACH ROW EXECUTE FUNCTION audit_row_change({ROUTE_AUDIT_COLUMNS})",
)
# SECURITY DEFINER, executed by the ops role only. Each takes the operator from the presented session first,
# then checks its arguments before it writes, so a CHECK on this unforced table never quotes a row in an
# error.
FUNCTIONS = {
    "request_channel_route_change(bytea, text, text, uuid, uuid, uuid)": """
CREATE FUNCTION {s}.request_channel_route_change(
    p_session_token_hash bytea, p_channel text, p_external_key text, p_tenant_id uuid, p_branch_id uuid,
    p_channel_account_id uuid)
RETURNS uuid
    LANGUAGE plpgsql VOLATILE SECURITY DEFINER SET search_path = pg_catalog, pg_temp
AS $$
DECLARE
    v_operator uuid := {s}.operator_for_session(p_session_token_hash);
    v_tenant_status text;
    v_id uuid := gen_random_uuid();
BEGIN
    IF p_channel IS NULL OR p_external_key IS NULL OR p_tenant_id IS NULL
       OR p_channel NOT IN ('whatsapp', 'telegram', 'voice', 'sms', 'email', 'razorpay', 'cashfree', 'payu',
                            'connector', 'abdm_hip')
       OR char_length(p_external_key) NOT BETWEEN 1 AND 200 THEN
        RAISE EXCEPTION USING ERRCODE = '22023',
            MESSAGE = 'a known channel, an account key and a tenant are required';
    END IF;
    SELECT t.status INTO v_tenant_status FROM {s}.tenants t WHERE t.id = p_tenant_id;
    IF v_tenant_status IS NULL OR v_tenant_status NOT IN ('onboarding', 'active') THEN
        RAISE EXCEPTION USING ERRCODE = '42501',
            MESSAGE = 'routes change only for an onboarding or active tenant';
    END IF;
    INSERT INTO {s}.channel_routes (id, tenant_id, branch_id, channel, external_key, channel_account_id,
                                    status, changed_by_kind, requested_by_operator_id)
    VALUES (v_id, p_tenant_id, p_branch_id, p_channel, p_external_key, p_channel_account_id,
            'pending_approval', 'operator', v_operator);
    RETURN v_id;
END
$$""",
    "approve_channel_route_change(bytea, uuid)": """
CREATE FUNCTION {s}.approve_channel_route_change(p_session_token_hash bytea, p_route_id uuid)
RETURNS uuid
    LANGUAGE plpgsql VOLATILE SECURITY DEFINER SET search_path = pg_catalog, pg_temp
AS $$
DECLARE
    v_operator uuid := {s}.operator_for_session(p_session_token_hash);
    v_requested_by uuid;
    v_tenant uuid;
    v_tenant_status text;
    v_channel text;
    v_external_key text;
BEGIN
    IF p_route_id IS NULL THEN
        RAISE EXCEPTION USING ERRCODE = '22023', MESSAGE = 'a route change is required';
    END IF;
    SELECT r.requested_by_operator_id, r.tenant_id, r.channel, r.external_key
      INTO v_requested_by, v_tenant, v_channel, v_external_key
      FROM {s}.channel_routes r
     WHERE r.id = p_route_id AND r.status = 'pending_approval' AND r.changed_by_kind = 'operator'
       FOR UPDATE;
    IF NOT FOUND THEN
        RETURN NULL;
    END IF;
    IF v_requested_by = v_operator THEN
        RAISE EXCEPTION USING ERRCODE = '42501', MESSAGE = 'segregation_of_duties';
    END IF;
    -- FOR SHARE, not FOR KEY SHARE: a status change takes FOR NO KEY UPDATE, which only FOR SHARE blocks.
    SELECT t.status INTO v_tenant_status FROM {s}.tenants t WHERE t.id = v_tenant FOR SHARE;
    IF v_tenant_status IS NULL OR v_tenant_status NOT IN ('onboarding', 'active') THEN
        RAISE EXCEPTION USING ERRCODE = '42501',
            MESSAGE = 'routes change only for an onboarding or active tenant';
    END IF;
    -- The route it replaces stops routing in the same transaction (ux_channel_routes_active, p001).
    UPDATE {s}.channel_routes r SET status = 'disabled'
     WHERE r.channel = v_channel AND r.external_key = v_external_key AND r.status = 'active';
    UPDATE {s}.channel_routes r
       SET status = 'active', approved_by_operator_id = v_operator, effective_at = now()
     WHERE r.id = p_route_id;
    RETURN p_route_id;
END
$$""",
}


def _target() -> tuple[str, SchemaSet]:
    config = op.get_context().config
    if config is None:
        raise RuntimeError("run migrations through the Alembic command line (env.py sets the target)")
    schema: str = config.attributes["schema"]
    schema_set: SchemaSet = config.attributes["schema_set"]
    for name in (schema, schema_set.gateway_role, schema_set.platform_ops_role):
        if not _IDENTIFIER.fullmatch(name):
            raise ValueError(f"unsafe identifier {name!r}")
    return schema, schema_set


def upgrade() -> None:
    schema, roles = _target()
    ops = roles.platform_ops_role
    expanded = op.get_bind().execute(text("SELECT to_regclass('unrouted_webhooks') IS NOT NULL")).scalar_one()
    if not expanded:
        op.execute("SET LOCAL lock_timeout = '3s'")
        op.execute(f"ALTER TABLE channel_routes {', '.join(ROUTE_COLUMNS)}")
        for name, definition in ROUTE_CONSTRAINTS.items():
            op.execute(f"ALTER TABLE channel_routes ADD CONSTRAINT {name} {definition} NOT VALID")
        for statement in UNROUTED_DDL:
            op.execute(statement)
        op.execute("ALTER TABLE unrouted_webhooks ENABLE ROW LEVEL SECURITY")
        op.execute("ALTER TABLE unrouted_webhooks FORCE ROW LEVEL SECURITY")
        op.execute(
            f"CREATE POLICY ops_all ON unrouted_webhooks FOR ALL TO {ops}, clinic_migrator "
            "USING (true) WITH CHECK (true)"
        )
        op.execute(
            f"CREATE POLICY gateway_insert ON unrouted_webhooks FOR INSERT TO {roles.gateway_role} "
            "WITH CHECK (true)"
        )
        op.execute(
            f"GRANT INSERT (provider, external_key, event_type) ON unrouted_webhooks TO {roles.gateway_role}"
        )
        op.execute(f"GRANT SELECT, DELETE ON unrouted_webhooks TO {ops}")
        # p001 let the ops role write routes; from here it reaches them through the two functions only.
        op.execute(f"REVOKE INSERT, UPDATE ON channel_routes FROM {ops}")
        op.execute(GUARD_FUNCTION.format(s=schema))
        for statement in TRIGGERS:
            op.execute(statement)
        for signature, ddl in FUNCTIONS.items():
            op.execute(ddl.format(s=schema))
            op.execute(f"REVOKE ALL ON FUNCTION {schema}.{signature} FROM PUBLIC")
            op.execute(f"GRANT EXECUTE ON FUNCTION {schema}.{signature} TO {ops}")
    # Validation takes SHARE UPDATE EXCLUSIVE only and runs outside the transaction above (rule M-5).
    with op.get_context().autocommit_block():
        op.execute("SET lock_timeout = '10min'")
        for name in ROUTE_CONSTRAINTS:
            op.execute(f"ALTER TABLE channel_routes VALIDATE CONSTRAINT {name}")
        op.execute("RESET lock_timeout")


def _refuse_data_loss() -> None:
    """Rule M-12: approval data and unrouted records are dropped only with an approved change record."""
    if context.get_x_argument(as_dictionary=True).get("allow_data_loss") == revision:
        return
    counts = (
        op.get_bind()
        .execute(
            text(
                "SELECT"
                " (SELECT count(*) FROM unrouted_webhooks) AS unrouted_webhooks,"
                " (SELECT count(*) FROM channel_routes WHERE changed_by_kind <> 'system'"
                "   OR requested_by_operator_id IS NOT NULL OR approved_by_operator_id IS NOT NULL"
                "   OR effective_at IS NOT NULL) AS routes_with_approval_data"
            )
        )
        .one()
    )
    found = {name: value for name, value in counts._mapping.items() if value}
    if found:
        raise RuntimeError(
            f"p004 downgrade refused: rows this revision did not create exist {found} (data LLD 4.1 rule "
            "M-12); with an approved change record run again with -x allow_data_loss=p004."
        )


def downgrade() -> None:
    schema, roles = _target()
    _refuse_data_loss()
    op.execute("SET LOCAL lock_timeout = '3s'")
    for signature in FUNCTIONS:
        op.execute(f"DROP FUNCTION {schema}.{signature}")
    op.execute("DROP TRIGGER channel_routes_audit ON channel_routes")
    op.execute("DROP TRIGGER channel_routes_guard ON channel_routes")
    op.execute(f"DROP FUNCTION {schema}.guard_channel_route()")
    op.execute(f"GRANT INSERT, UPDATE ON channel_routes TO {roles.platform_ops_role}")
    op.execute("DROP TABLE unrouted_webhooks")
    drops = [f"DROP CONSTRAINT {name}" for name in ROUTE_CONSTRAINTS]
    drops += [f"DROP COLUMN {column.split()[2]}" for column in ROUTE_COLUMNS]
    op.execute(f"ALTER TABLE channel_routes {', '.join(drops)}")
