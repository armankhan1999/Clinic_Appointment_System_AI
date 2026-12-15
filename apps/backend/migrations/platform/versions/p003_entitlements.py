"""Plan entitlements: the feature catalogue, plans, plan features and tenant entitlements (P2-S07-T01; data
LLD 2.5, 3.2, 4.9; backend LLD 11.3; ADR-227).

Platform history, shared cluster only. Every table is new and born final (rule M-11); the existing tables
touched are tenants and operators, which new foreign keys reference, so lock_timeout bounds the wait
(rule M-3).

- features, plans and plan_features follow template T3: forced, runtime_read for the app, gateway and
  maintenance roles, ops_all for the ops role and the owner.
- tenant_entitlements follows template T2: forced, tenant_read for the app role through
  platform.current_tenant_id() (p002), ops_all for the ops role and the owner. The service resolves an
  override first, then a pilot, then the plan (data LLD 3.2).
- Overrides change only through three SECURITY DEFINER functions, each given the hash of the operator's
  session and taking the operator from it (operator_for_session(), p002). request_entitlement_override adds
  a request: an override row with its requester, a reason of 20 to 500 characters and no approver. A
  request has no effect: the tenant does not see it and it is not a current row.
  approve_entitlement_override, run by a different operator, ends the override it replaces and records the
  approver and the time. withdraw_entitlement_request deletes a request, for its requester only. The ops
  role only reads tenant_entitlements; plan and pilot rows are written by the owner (migrations, seeds).
- guard_tenant_entitlement keeps every row's tenant, feature and source. It keeps an override's terms and
  requester, lets a request change only by its approval and an approved override only by its end, and
  deletes nothing but a request that is not yet approved: plan, pilot and approved rows stay. Every insert,
  change and removal of an override row is audited with before and after values but not the reason
  (audit_row_change, p002).
- Seeds the switch and limit codes the services check (backend LLD 11.3). Meter rows are seeded by the
  revision of the story that first writes them, and plans and their features by the plan catalogue
  (E05-S04), so neither is seeded here.

Downgrade drops everything only while nothing but the seeded features exists (rule M-12), unless run with
-x allow_data_loss=p003.

Revision ID: p003
Revises: p002
Create Date: 2026-12-15
"""

import re
import uuid
from collections.abc import Sequence

from alembic import context, op
from sqlalchemy import text

from clinic.config import SchemaSet

revision: str = "p003"
down_revision: str | None = "p002"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None
PHASE = "expand"

RUNTIME_READ_TABLES = ("features", "plans", "plan_features")
# An override without an approver is a request: not current, and not visible to the tenant.
APPROVED = "(source <> 'override' OR approved_by_operator_id IS NOT NULL)"
# Dropped in this order: children before the tables they reference.
TABLES = ("tenant_entitlements", "plan_features", "plans", "features")
_IDENTIFIER = re.compile(r"[a-z_][a-z0-9_]{0,62}")
_WORD = "[a-z][a-z0-9_]*"

# Backend LLD 11.3: (code, kind, unit, name, description). F15.dictation is switched on only by SlotSense
# operations, through an approved override row.
SEED_FEATURES = (
    ("F1.chain", "switch", None, "Hospital chain",
     "Several hospitals and branches, cross-branch availability, SSO connections"),
    ("F1.departments", "switch", None, "Departments", "Department catalogue and branch switches"),
    ("F4", "switch", None, "HIS connector", "One standard HIS connector, mappings, sync runs, dead letters"),
    ("F4.hub", "switch", None, "Integration hub", "Several and custom connectors, outbound webhooks"),
    ("F8", "switch", None, "ABDM", "ABHA verification and creation, Scan & Share, pre-visit documents"),
    ("F10.regional", "switch", None, "Regional languages", "Regional languages beyond English and Hindi"),
    ("F11", "switch", None, "AI voice receptionist", "AI voice receptionist"),
    ("F12", "switch", None, "Contact centre",
     "Calls, callbacks, wallboard, enquiries, referrals, skill routing"),
    ("F13", "switch", None, "OPD queue", "OPD queue, displays, ETA, KPI 22 view"),
    ("F14.risk", "switch", None, "No-show risk", "No-show risk scores, call list, overbooking"),
    ("F14.risk_model", "switch", None, "Learned no-show risk model",
     "Use of an activated learned risk model; off returns scoring to the rules"),
    ("F15", "switch", None, "E-prescriptions",
     "E-prescriptions, reports, holds, pharmacy shares, delegations"),
    ("F15.dictation", "switch", None, "AI dictation",
     "AI dictation of prescription lines; switched on only by SlotSense operations"),
    ("F16", "switch", None, "Video teleconsultation", "Video teleconsultation"),
    ("F17", "switch", None, "Follow-up journeys", "Follow-up and discharge journeys, nurse queue"),
    ("F18.scorecards", "switch", None, "Scorecards", "Doctor and branch scorecards, public rating summaries"),
    ("F19", "switch", None, "Hospital payment gateway", "Payments through the hospital's own gateway"),
    ("F20", "switch", None, "Estimates and cashless insurance",
     "Estimates and the cashless-insurance companion"),
    ("F21", "switch", None, "Staff knowledge hub", "Staff knowledge hub"),
    ("F22", "switch", None, "Chain analytics", "Chain analytics, exports and schedules, league table"),
    ("F22.embedded_bi", "switch", None, "Embedded BI", "Embedded BI guest tokens; a paid add-on"),
    ("limit.branches", "limit", "branch", "Active branches", "Active facilities (branches)"),
    ("limit.connectors", "limit", "connector", "Active production connectors",
     "Active production connectors: 1 with F4, more with F4.hub"),
)  # fmt: skip

TABLE_DDL = (
    f"""
CREATE TABLE features (
    id uuid NOT NULL DEFAULT gen_random_uuid(),
    code text NOT NULL,
    name text NOT NULL,
    kind text NOT NULL,
    unit text,
    aggregation text,
    billable boolean NOT NULL DEFAULT true,
    description text NOT NULL DEFAULT '',
    created_at timestamptz NOT NULL DEFAULT now(),
    updated_at timestamptz NOT NULL DEFAULT now(),
    version integer NOT NULL DEFAULT 1,
    CONSTRAINT pk_features PRIMARY KEY (id),
    CONSTRAINT uq_features_code UNIQUE (code),
    CONSTRAINT ck_features_kind CHECK (kind IN ('switch', 'limit', 'meter')),
    -- The kind is the code's prefix (backend LLD 11.3, decision BE-34): F<n>[.word], limit.word, meter.word.
    CONSTRAINT ck_features_code CHECK (
        char_length(code) <= 64
        AND code ~ '^(F[1-9][0-9]?([.]{_WORD})?|limit[.]{_WORD}|meter[.]{_WORD})$'
        AND (kind = 'switch') = (code ~ '^F') AND (kind = 'limit') = (code ~ '^limit[.]')
    ),
    CONSTRAINT ck_features_unit CHECK (kind = 'switch' OR unit IS NOT NULL),
    CONSTRAINT ck_features_unit_value CHECK (unit IN (
        'message', 'second', 'minute', 'token', 'document', 'sms', 'seat', 'branch', 'day', 'connector',
        'conversation', 'count', 'megabyte', 'gb_month'
    )),
    CONSTRAINT ck_features_aggregation CHECK (
        (kind = 'meter') = (aggregation IS NOT NULL) AND aggregation IN ('sum', 'max')
    ),
    CONSTRAINT ck_features_billable CHECK (kind = 'meter' OR billable),
    CONSTRAINT ck_features_text CHECK (
        char_length(name) BETWEEN 1 AND 120 AND char_length(description) <= 1000
    ),
    CONSTRAINT ck_features_version CHECK (version >= 1)
)""",
    """
CREATE TABLE plans (
    id uuid NOT NULL DEFAULT gen_random_uuid(),
    code text NOT NULL,
    name text NOT NULL,
    status text NOT NULL DEFAULT 'draft',
    sort_order smallint NOT NULL DEFAULT 0,
    created_at timestamptz NOT NULL DEFAULT now(),
    updated_at timestamptz NOT NULL DEFAULT now(),
    version integer NOT NULL DEFAULT 1,
    CONSTRAINT pk_plans PRIMARY KEY (id),
    CONSTRAINT uq_plans_code UNIQUE (code),
    CONSTRAINT ck_plans_code CHECK (code ~ '^[a-z][a-z0-9_]{1,39}$'),
    CONSTRAINT ck_plans_name CHECK (char_length(name) BETWEEN 1 AND 80),
    CONSTRAINT ck_plans_status CHECK (status IN ('draft', 'active', 'retired')),
    CONSTRAINT ck_plans_sort_order CHECK (sort_order >= 0),
    CONSTRAINT ck_plans_version CHECK (version >= 1)
)""",
    """
CREATE TABLE plan_features (
    plan_id uuid NOT NULL,
    feature_id uuid NOT NULL,
    enabled boolean NOT NULL DEFAULT true,
    limit_value bigint,
    CONSTRAINT pk_plan_features PRIMARY KEY (plan_id, feature_id),
    CONSTRAINT ck_plan_features_limit_value CHECK (limit_value >= 0),
    CONSTRAINT fk_plan_features_plan_id FOREIGN KEY (plan_id) REFERENCES plans (id) ON DELETE CASCADE,
    CONSTRAINT fk_plan_features_feature_id FOREIGN KEY (feature_id)
        REFERENCES features (id) ON DELETE RESTRICT
)""",
    "CREATE INDEX ix_plan_features_feature_id ON plan_features (feature_id)",
    """
CREATE TABLE tenant_entitlements (
    id uuid NOT NULL DEFAULT gen_random_uuid(),
    tenant_id uuid NOT NULL,
    feature_id uuid NOT NULL,
    source text NOT NULL,
    enabled boolean NOT NULL,
    limit_value bigint,
    effective_from timestamptz NOT NULL DEFAULT now(),
    effective_to timestamptz,
    reason text,
    requested_by_operator_id uuid,
    approved_by_operator_id uuid,
    created_at timestamptz NOT NULL DEFAULT now(),
    updated_at timestamptz NOT NULL DEFAULT now(),
    version integer NOT NULL DEFAULT 1,
    CONSTRAINT pk_tenant_entitlements PRIMARY KEY (id),
    CONSTRAINT ck_tenant_entitlements_source CHECK (source IN ('plan', 'pilot', 'override')),
    -- An override has its reason and the operator who asked for it; the approver, once there is one, is
    -- a different operator. Without an approver it is a request and has no effect.
    CONSTRAINT ck_tenant_entitlements_override CHECK (
        source <> 'override' OR (
            reason IS NOT NULL AND requested_by_operator_id IS NOT NULL
            AND approved_by_operator_id IS DISTINCT FROM requested_by_operator_id
        )
    ),
    CONSTRAINT ck_tenant_entitlements_effective_to CHECK (effective_to > effective_from),
    CONSTRAINT ck_tenant_entitlements_limit_value CHECK (limit_value >= 0),
    CONSTRAINT ck_tenant_entitlements_reason CHECK (char_length(reason) BETWEEN 20 AND 500),
    CONSTRAINT ck_tenant_entitlements_version CHECK (version >= 1),
    CONSTRAINT fk_tenant_entitlements_tenant_id FOREIGN KEY (tenant_id)
        REFERENCES tenants (id) ON DELETE RESTRICT,
    CONSTRAINT fk_tenant_entitlements_feature_id FOREIGN KEY (feature_id)
        REFERENCES features (id) ON DELETE RESTRICT,
    CONSTRAINT fk_tenant_entitlements_requested_by_operator_id FOREIGN KEY (requested_by_operator_id)
        REFERENCES operators (id) ON DELETE RESTRICT,
    CONSTRAINT fk_tenant_entitlements_approved_by_operator_id FOREIGN KEY (approved_by_operator_id)
        REFERENCES operators (id) ON DELETE RESTRICT
)""",
    # One current row per tenant, feature and source; an override request is not current. It also serves
    # the tenant_read policy and tenant_id.
    "CREATE UNIQUE INDEX ux_tenant_entitlements_current ON tenant_entitlements "
    f"(tenant_id, feature_id, source) WHERE effective_to IS NULL AND {APPROVED}",
    "CREATE INDEX ix_tenant_entitlements_feature_id ON tenant_entitlements (feature_id)",
    "CREATE INDEX ix_tenant_entitlements_requested_by_operator_id ON tenant_entitlements "
    "(requested_by_operator_id) WHERE requested_by_operator_id IS NOT NULL",
    "CREATE INDEX ix_tenant_entitlements_approved_by_operator_id ON tenant_entitlements "
    "(approved_by_operator_id) WHERE approved_by_operator_id IS NOT NULL",
)
GUARD_FUNCTION = """
CREATE FUNCTION {s}.guard_tenant_entitlement() RETURNS trigger
    LANGUAGE plpgsql SET search_path = pg_catalog, pg_temp
AS $$
DECLARE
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
        IF OLD.source IS DISTINCT FROM 'override' OR OLD.approved_by_operator_id IS NOT NULL THEN
            RAISE EXCEPTION USING ERRCODE = '42501',
                MESSAGE = 'only an override request not yet approved is deleted; entitlements end instead';
        END IF;
        RETURN OLD;
    END IF;
    IF TG_OP = 'INSERT' THEN
        IF NEW.source = 'override' AND (NOT v_owner OR NEW.approved_by_operator_id IS NOT NULL
               OR NEW.requested_by_operator_id IS DISTINCT FROM v_actor) THEN
            RAISE EXCEPTION USING ERRCODE = '42501',
                MESSAGE = 'an override starts as a request by the acting operator';
        END IF;
        RETURN NEW;
    END IF;
    IF NEW.id IS DISTINCT FROM OLD.id OR NEW.tenant_id IS DISTINCT FROM OLD.tenant_id
       OR NEW.feature_id IS DISTINCT FROM OLD.feature_id OR NEW.source IS DISTINCT FROM OLD.source
       OR NEW.created_at IS DISTINCT FROM OLD.created_at THEN
        RAISE EXCEPTION USING ERRCODE = '42501',
            MESSAGE = 'an entitlement keeps its tenant, feature and source';
    END IF;
    IF OLD.source = 'override' THEN
        IF NOT v_owner OR NEW.enabled IS DISTINCT FROM OLD.enabled
           OR NEW.limit_value IS DISTINCT FROM OLD.limit_value OR NEW.reason IS DISTINCT FROM OLD.reason
           OR NEW.requested_by_operator_id IS DISTINCT FROM OLD.requested_by_operator_id THEN
            RAISE EXCEPTION USING ERRCODE = '42501',
                MESSAGE = 'an override keeps its terms; request a new one';
        END IF;
        IF OLD.approved_by_operator_id IS NULL THEN
            IF NEW.approved_by_operator_id IS NULL OR NEW.effective_to IS NOT NULL THEN
                RAISE EXCEPTION USING ERRCODE = '42501', MESSAGE = 'a request changes only by its approval';
            END IF;
            IF NEW.approved_by_operator_id = NEW.requested_by_operator_id THEN
                RAISE EXCEPTION USING ERRCODE = '42501', MESSAGE = 'segregation_of_duties';
            END IF;
            IF NEW.approved_by_operator_id IS DISTINCT FROM v_actor THEN
                RAISE EXCEPTION USING ERRCODE = '42501', MESSAGE = 'the approver is the acting operator';
            END IF;
        ELSIF NEW.approved_by_operator_id IS DISTINCT FROM OLD.approved_by_operator_id
              OR NEW.effective_from IS DISTINCT FROM OLD.effective_from
              OR OLD.effective_to IS NOT NULL OR NEW.effective_to IS NULL THEN
            RAISE EXCEPTION USING ERRCODE = '42501',
                MESSAGE = 'an approved override only ends, when another replaces it';
        END IF;
    END IF;
    NEW.updated_at := now();
    NEW.version := OLD.version + 1;
    RETURN NEW;
END
$$"""
# SECURITY DEFINER, executed by the ops role only. Each takes the operator from the presented session first,
# then checks its arguments before it writes, so no CHECK quotes a row in an error.
FUNCTIONS = {
    "request_entitlement_override(bytea, uuid, text, boolean, bigint, text)": """
CREATE FUNCTION {s}.request_entitlement_override(
    p_session_token_hash bytea, p_tenant_id uuid, p_feature_code text, p_enabled boolean,
    p_limit_value bigint, p_reason text)
RETURNS uuid
    LANGUAGE plpgsql VOLATILE SECURITY DEFINER SET search_path = pg_catalog, pg_temp
AS $$
DECLARE
    v_operator uuid := {s}.operator_for_session(p_session_token_hash);
    v_feature uuid;
    v_id uuid := gen_random_uuid();
BEGIN
    IF p_tenant_id IS NULL OR p_feature_code IS NULL OR p_enabled IS NULL OR p_reason IS NULL
       OR char_length(p_reason) NOT BETWEEN 20 AND 500 OR p_limit_value < 0 THEN
        RAISE EXCEPTION USING ERRCODE = '22023',
            MESSAGE = 'a tenant, a feature, a setting and a reason of 20 to 500 characters are required';
    END IF;
    SELECT f.id INTO v_feature FROM {s}.features f WHERE f.code = p_feature_code;
    IF v_feature IS NULL OR NOT EXISTS (SELECT 1 FROM {s}.tenants t WHERE t.id = p_tenant_id) THEN
        RAISE EXCEPTION USING ERRCODE = '22023', MESSAGE = 'unknown tenant or feature';
    END IF;
    INSERT INTO {s}.tenant_entitlements (id, tenant_id, feature_id, source, enabled, limit_value, reason,
                                         requested_by_operator_id)
    VALUES (v_id, p_tenant_id, v_feature, 'override', p_enabled, p_limit_value, p_reason, v_operator);
    RETURN v_id;
END
$$""",
    "approve_entitlement_override(bytea, uuid)": """
CREATE FUNCTION {s}.approve_entitlement_override(p_session_token_hash bytea, p_entitlement_id uuid)
RETURNS uuid
    LANGUAGE plpgsql VOLATILE SECURITY DEFINER SET search_path = pg_catalog, pg_temp
AS $$
DECLARE
    v_operator uuid := {s}.operator_for_session(p_session_token_hash);
    v_requested_by uuid;
    v_tenant uuid;
    v_feature uuid;
    -- clock_timestamp(), so two approvals in one transaction still end one override before the next starts.
    v_now timestamptz := clock_timestamp();
BEGIN
    IF p_entitlement_id IS NULL THEN
        RAISE EXCEPTION USING ERRCODE = '22023', MESSAGE = 'an override request is required';
    END IF;
    SELECT e.requested_by_operator_id, e.tenant_id, e.feature_id INTO v_requested_by, v_tenant, v_feature
      FROM {s}.tenant_entitlements e
     WHERE e.id = p_entitlement_id AND e.source = 'override' AND e.approved_by_operator_id IS NULL
       FOR UPDATE;
    IF NOT FOUND THEN
        RETURN NULL;
    END IF;
    IF v_requested_by = v_operator THEN
        RAISE EXCEPTION USING ERRCODE = '42501', MESSAGE = 'segregation_of_duties';
    END IF;
    UPDATE {s}.tenant_entitlements e SET effective_to = v_now
     WHERE e.tenant_id = v_tenant AND e.feature_id = v_feature AND e.source = 'override'
       AND e.approved_by_operator_id IS NOT NULL AND e.effective_to IS NULL;
    UPDATE {s}.tenant_entitlements e SET approved_by_operator_id = v_operator, effective_from = v_now
     WHERE e.id = p_entitlement_id;
    RETURN p_entitlement_id;
END
$$""",
    "withdraw_entitlement_request(bytea, uuid)": """
CREATE FUNCTION {s}.withdraw_entitlement_request(p_session_token_hash bytea, p_entitlement_id uuid)
RETURNS uuid
    LANGUAGE plpgsql VOLATILE SECURITY DEFINER SET search_path = pg_catalog, pg_temp
AS $$
DECLARE
    v_operator uuid := {s}.operator_for_session(p_session_token_hash);
    v_requested_by uuid;
BEGIN
    IF p_entitlement_id IS NULL THEN
        RAISE EXCEPTION USING ERRCODE = '22023', MESSAGE = 'an override request is required';
    END IF;
    SELECT e.requested_by_operator_id INTO v_requested_by
      FROM {s}.tenant_entitlements e
     WHERE e.id = p_entitlement_id AND e.source = 'override' AND e.approved_by_operator_id IS NULL
       FOR UPDATE;
    IF NOT FOUND THEN
        RETURN NULL;
    END IF;
    IF v_requested_by IS DISTINCT FROM v_operator THEN
        RAISE EXCEPTION USING ERRCODE = '42501', MESSAGE = 'only the requester withdraws a request';
    END IF;
    DELETE FROM {s}.tenant_entitlements e WHERE e.id = p_entitlement_id;
    RETURN p_entitlement_id;
END
$$""",
}
# Audited values of an override: everything but the free-text reason. A trigger's WHEN cannot read OLD on
# INSERT or NEW on DELETE, so each operation has its own trigger.
OVERRIDE_AUDIT = (
    "audit_row_change('tenant_entitlement', 'id', 'tenant_id', 'feature_id', 'source', 'enabled', "
    "'limit_value', 'effective_from', 'effective_to', 'requested_by_operator_id', 'approved_by_operator_id', "
    "'version')"
)
TRIGGERS = (
    "CREATE TRIGGER tenant_entitlements_guard BEFORE INSERT OR UPDATE OR DELETE ON tenant_entitlements "
    "FOR EACH ROW EXECUTE FUNCTION guard_tenant_entitlement()",
    "CREATE TRIGGER tenant_entitlements_audit_insert AFTER INSERT ON tenant_entitlements FOR EACH ROW "
    f"WHEN (NEW.source = 'override') EXECUTE FUNCTION {OVERRIDE_AUDIT}",
    "CREATE TRIGGER tenant_entitlements_audit_update AFTER UPDATE ON tenant_entitlements FOR EACH ROW "
    f"WHEN (OLD.source = 'override' OR NEW.source = 'override') EXECUTE FUNCTION {OVERRIDE_AUDIT}",
    "CREATE TRIGGER tenant_entitlements_audit_delete AFTER DELETE ON tenant_entitlements FOR EACH ROW "
    f"WHEN (OLD.source = 'override') EXECUTE FUNCTION {OVERRIDE_AUDIT}",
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
    op.execute(f"GRANT SELECT, INSERT, UPDATE, DELETE ON features, plans, plan_features TO {ops}")
    op.execute(f"GRANT SELECT ON tenant_entitlements TO {ops}")
    readers = f"{app}, {roles.gateway_role}, {roles.maintenance_role}"
    for table in RUNTIME_READ_TABLES:
        op.execute(f"CREATE POLICY runtime_read ON {table} FOR SELECT TO {readers} USING (true)")
        op.execute(f"GRANT SELECT ON {table} TO {readers}")
    op.execute(
        f"CREATE POLICY tenant_read ON tenant_entitlements FOR SELECT TO {app} "
        f"USING (tenant_id = (SELECT {schema}.current_tenant_id()) AND {APPROVED})"
    )
    op.execute(f"GRANT SELECT ON tenant_entitlements TO {app}")
    op.execute(GUARD_FUNCTION.format(s=schema))
    for statement in TRIGGERS:
        op.execute(statement)
    for signature, ddl in FUNCTIONS.items():
        op.execute(ddl.format(s=schema))
        op.execute(f"REVOKE ALL ON FUNCTION {schema}.{signature} FROM PUBLIC")
        op.execute(f"GRANT EXECUTE ON FUNCTION {schema}.{signature} TO {ops}")
    insert = text(
        "INSERT INTO features (id, code, name, kind, unit, description) "
        "VALUES (:id, :code, :name, :kind, :unit, :description)"
    )
    for code, kind, unit, name, description in SEED_FEATURES:
        op.get_bind().execute(
            insert,
            {
                "id": uuid.uuid7(),
                "code": code,
                "name": name,
                "kind": kind,
                "unit": unit,
                "description": description,
            },
        )


def _refuse_data_loss() -> None:
    """Rule M-12: only the seeded features may be dropped; plans and entitlements are customer contracts."""
    if context.get_x_argument(as_dictionary=True).get("allow_data_loss") == revision:
        return
    counts = (
        op.get_bind()
        .execute(
            text(
                "SELECT"
                " (SELECT count(*) FROM tenant_entitlements) AS tenant_entitlements,"
                " (SELECT count(*) FROM plan_features) AS plan_features,"
                " (SELECT count(*) FROM plans) AS plans,"
                " (SELECT count(*) FROM features"
                "   WHERE code <> ALL (CAST(:seeded AS text[]))) AS other_features"
            ),
            {"seeded": [code for code, *_ in SEED_FEATURES]},
        )
        .one()
    )
    found = {name: value for name, value in counts._mapping.items() if value}
    if found:
        raise RuntimeError(
            f"p003 downgrade refused: rows this revision did not create exist {found}. Plans and "
            "entitlements are customer contracts (data LLD 4.1 rule M-12); with an approved change record "
            "run again with -x allow_data_loss=p003."
        )


def downgrade() -> None:
    schema, _ = _target()
    _refuse_data_loss()
    op.execute("SET LOCAL lock_timeout = '3s'")
    for signature in FUNCTIONS:
        op.execute(f"DROP FUNCTION {schema}.{signature}")
    for table in TABLES:
        op.execute(f"DROP TABLE {table}")
    op.execute(f"DROP FUNCTION {schema}.guard_tenant_entitlement()")
