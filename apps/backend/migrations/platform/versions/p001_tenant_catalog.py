"""Tenant catalog and routing, platform audit log and outbox (P2-S01; data LLD 2.5, 3.2, 4.3, 4.9).

Platform history, shared cluster only. Every table is new and born final, so no statement locks an
existing table. Runs as clinic_migrator with search_path set to the platform schema (env.py); the lookup
functions name every object with its schema because they run with an empty search_path.

- T6 lookup tables (tenants, db_clusters, tenant_domains, channel_routes) have row-level security enabled
  but not forced. Runtime roles get no privilege on them, only EXECUTE on the SECURITY DEFINER lookup
  functions, which the owner runs and which return only the rows matching their key.
- tenant_controls, tenant_data_keys, platform_audit_log and platform_outbox_events are forced; their
  ops_all policy also names clinic_migrator, so the lookup functions and data migrations can read them.
- The tenant_read policies of template T2 (tenant_domains, channel_routes, tenant_controls,
  tenant_data_keys) need clinic.current_tenant_id(), which tenant revision 0004 creates after this
  revision has run (deploy order: platform history first). A later platform revision adds them.
- The route-approval columns of channel_routes reference platform.operators (p002) and come with
  P2-S03-T01.

Tenant 1 (the Phase 1 clinic) gets its fixed ID from data LLD 4.3 where the Phase 1 data lives: when the
schema set's tenant schema holds the single clinic_settings row, this revision inserts the environment's
shared cluster, tenant 1 (active, names and time zone from clinic_settings) and its controls row. Elsewhere
the clinic is onboarded like any other tenant. Until the AWS adapters exist the cluster's DSN reference and
the tenant's key reference name the local adapters (LOCAL_DSN_REF, LOCAL_KMS_KEY_REF).

Downgrade drops everything only while nothing but those rows exists (data LLD 4.1 rule M-12); otherwise it
stops and prints the counts, unless run with -x allow_data_loss=p001.

Revision ID: p001
Revises:
Create Date: 2026-12-15
"""

import re
import uuid
from collections.abc import Sequence

from alembic import context, op
from sqlalchemy import Connection, text

from clinic.config import SchemaSet

revision: str = "p001"
down_revision: str | None = None
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None
PHASE = "expand"

TENANT_1_ID = "00000000-0000-7000-8000-000000000001"
# References resolved by the local adapters until AWS Secrets Manager and KMS are in use.
LOCAL_DSN_REF = "local:env"
LOCAL_KMS_KEY_REF = "local:key-file"
SHARED_CLUSTER_NAME = "shared-1"

T6_TABLES = ("db_clusters", "tenants", "tenant_domains", "channel_routes")
FORCED_TABLES = ("tenant_controls", "tenant_data_keys", "platform_audit_log", "platform_outbox_events")
OPS_DML_TABLES = (*T6_TABLES, "tenant_controls", "tenant_data_keys")
# Dropped in this order: children before the tables they reference.
TABLES = (
    "platform_outbox_events", "platform_audit_log", "tenant_data_keys", "tenant_controls", "channel_routes",
    "tenant_domains", "tenants", "db_clusters",
)  # fmt: skip
_IDENTIFIER = re.compile(r"^[a-z_][a-z0-9_]{0,62}$")

TABLE_DDL = (
    """
CREATE TABLE db_clusters (
    id uuid NOT NULL DEFAULT gen_random_uuid(),
    name text NOT NULL,
    provider text NOT NULL,
    kind text NOT NULL,
    region text NOT NULL DEFAULT 'ap-south-1',
    pg_major smallint NOT NULL,
    dsn_secret_arn text NOT NULL,
    replica_dsn_secret_arn text,
    cmk_key_arn text,
    status text NOT NULL DEFAULT 'provisioning',
    created_at timestamptz NOT NULL DEFAULT now(),
    updated_at timestamptz NOT NULL DEFAULT now(),
    version integer NOT NULL DEFAULT 1,
    CONSTRAINT pk_db_clusters PRIMARY KEY (id),
    CONSTRAINT uq_db_clusters_name UNIQUE (name),
    CONSTRAINT ck_db_clusters_name CHECK (char_length(name) BETWEEN 1 AND 63),
    CONSTRAINT ck_db_clusters_provider CHECK (provider IN ('supabase', 'rds', 'aurora')),
    CONSTRAINT ck_db_clusters_kind CHECK (kind IN ('shared', 'dedicated')),
    CONSTRAINT ck_db_clusters_region CHECK (region = 'ap-south-1'),
    CONSTRAINT ck_db_clusters_status CHECK (status IN ('provisioning', 'active', 'draining', 'retired')),
    CONSTRAINT ck_db_clusters_cmk CHECK (cmk_key_arn IS NULL OR provider IN ('rds', 'aurora')),
    CONSTRAINT ck_db_clusters_references CHECK (
        char_length(dsn_secret_arn) BETWEEN 1 AND 2048
        AND char_length(replica_dsn_secret_arn) <= 2048 AND char_length(cmk_key_arn) <= 2048
    ),
    CONSTRAINT ck_db_clusters_version CHECK (version >= 1)
)""",
    """
CREATE TABLE tenants (
    id uuid NOT NULL DEFAULT gen_random_uuid(),
    slug text NOT NULL,
    legal_name text NOT NULL,
    display_name text NOT NULL,
    status text NOT NULL DEFAULT 'onboarding',
    tier text NOT NULL DEFAULT 'pooled',
    db_cluster_id uuid NOT NULL,
    data_region text NOT NULL DEFAULT 'ap-south-1',
    kms_key_arn text NOT NULL,
    default_locale text NOT NULL DEFAULT 'en',
    timezone text NOT NULL DEFAULT 'Asia/Kolkata',
    suspended_reason text,
    offboard_requested_at timestamptz,
    closed_at timestamptz,
    is_canary boolean NOT NULL DEFAULT false,
    created_at timestamptz NOT NULL DEFAULT now(),
    updated_at timestamptz NOT NULL DEFAULT now(),
    version integer NOT NULL DEFAULT 1,
    CONSTRAINT pk_tenants PRIMARY KEY (id),
    -- Lower case only, so this key is also unique in any letter case (P2-S01-AC2).
    CONSTRAINT uq_tenants_slug UNIQUE (slug),
    CONSTRAINT ck_tenants_slug CHECK (slug ~ '^[a-z0-9-]{3,40}$'),
    CONSTRAINT ck_tenants_legal_name CHECK (char_length(legal_name) BETWEEN 2 AND 200),
    CONSTRAINT ck_tenants_display_name CHECK (char_length(display_name) BETWEEN 2 AND 120),
    CONSTRAINT ck_tenants_status CHECK (
        status IN ('onboarding', 'active', 'suspended', 'offboarding', 'closed')
    ),
    CONSTRAINT ck_tenants_tier CHECK (tier IN ('pooled', 'dedicated')),
    CONSTRAINT ck_tenants_data_region CHECK (data_region = 'ap-south-1'),
    CONSTRAINT ck_tenants_kms_key_arn CHECK (char_length(kms_key_arn) BETWEEN 1 AND 2048),
    CONSTRAINT ck_tenants_text CHECK (
        char_length(default_locale) BETWEEN 2 AND 35 AND char_length(timezone) BETWEEN 1 AND 64
        AND char_length(suspended_reason) <= 500
    ),
    CONSTRAINT ck_tenants_suspended CHECK (status <> 'suspended' OR suspended_reason IS NOT NULL),
    CONSTRAINT ck_tenants_version CHECK (version >= 1),
    CONSTRAINT fk_tenants_db_cluster_id FOREIGN KEY (db_cluster_id)
        REFERENCES db_clusters (id) ON DELETE RESTRICT
)""",
    """
CREATE TABLE tenant_domains (
    id uuid NOT NULL DEFAULT gen_random_uuid(),
    tenant_id uuid NOT NULL,
    host text NOT NULL,
    kind text NOT NULL,
    status text NOT NULL DEFAULT 'pending_dns',
    verification_token_hash bytea,
    verified_at timestamptz,
    certificate_ref text,
    created_at timestamptz NOT NULL DEFAULT now(),
    updated_at timestamptz NOT NULL DEFAULT now(),
    version integer NOT NULL DEFAULT 1,
    CONSTRAINT pk_tenant_domains PRIMARY KEY (id),
    CONSTRAINT ck_tenant_domains_host CHECK (host = lower(host) AND host ~ '^[a-z0-9.-]{4,253}$'),
    CONSTRAINT ck_tenant_domains_kind CHECK (kind IN ('patient_web', 'staff_web', 'widget_origin')),
    CONSTRAINT ck_tenant_domains_status CHECK (status IN ('pending_dns', 'verifying', 'active', 'disabled')),
    CONSTRAINT ck_tenant_domains_certificate_ref CHECK (char_length(certificate_ref) <= 2048),
    CONSTRAINT ck_tenant_domains_version CHECK (version >= 1),
    CONSTRAINT fk_tenant_domains_tenant_id FOREIGN KEY (tenant_id) REFERENCES tenants (id) ON DELETE RESTRICT
)""",
    "CREATE UNIQUE INDEX ux_tenant_domains_host ON tenant_domains (lower(host))",
    "CREATE INDEX ix_tenant_domains_tenant_id ON tenant_domains (tenant_id)",
    """
CREATE TABLE channel_routes (
    id uuid NOT NULL DEFAULT gen_random_uuid(),
    tenant_id uuid NOT NULL,
    branch_id uuid,
    channel text NOT NULL,
    external_key text NOT NULL,
    channel_account_id uuid,
    status text NOT NULL DEFAULT 'active',
    created_at timestamptz NOT NULL DEFAULT now(),
    updated_at timestamptz NOT NULL DEFAULT now(),
    version integer NOT NULL DEFAULT 1,
    CONSTRAINT pk_channel_routes PRIMARY KEY (id),
    CONSTRAINT ck_channel_routes_channel CHECK (channel IN (
        'whatsapp', 'telegram', 'voice', 'sms', 'email',
        'razorpay', 'cashfree', 'payu', 'connector', 'abdm_hip'
    )),
    CONSTRAINT ck_channel_routes_external_key CHECK (char_length(external_key) BETWEEN 1 AND 200),
    CONSTRAINT ck_channel_routes_status CHECK (status IN ('pending_approval', 'active', 'disabled')),
    CONSTRAINT ck_channel_routes_version CHECK (version >= 1),
    CONSTRAINT fk_channel_routes_tenant_id FOREIGN KEY (tenant_id) REFERENCES tenants (id) ON DELETE RESTRICT
)""",
    # One live owner per provider identity.
    "CREATE UNIQUE INDEX ux_channel_routes_active ON channel_routes (channel, external_key) "
    "WHERE status = 'active'",
    "CREATE INDEX ix_channel_routes_tenant_id ON channel_routes (tenant_id)",
    """
CREATE TABLE tenant_controls (
    tenant_id uuid NOT NULL,
    ai_enabled boolean NOT NULL DEFAULT true,
    ai_disabled_reason text,
    voice_enabled boolean NOT NULL DEFAULT true,
    outbound_messaging_enabled boolean NOT NULL DEFAULT true,
    read_only_mode boolean NOT NULL DEFAULT false,
    updated_at timestamptz NOT NULL DEFAULT now(),
    updated_by text,
    version integer NOT NULL DEFAULT 1,
    CONSTRAINT pk_tenant_controls PRIMARY KEY (tenant_id),
    CONSTRAINT ck_tenant_controls_text CHECK (
        char_length(ai_disabled_reason) <= 500 AND char_length(updated_by) <= 80
    ),
    CONSTRAINT ck_tenant_controls_version CHECK (version >= 1),
    CONSTRAINT fk_tenant_controls_tenant_id FOREIGN KEY (tenant_id) REFERENCES tenants (id) ON DELETE RESTRICT
)""",
    """
CREATE TABLE tenant_data_keys (
    id uuid NOT NULL DEFAULT gen_random_uuid(),
    tenant_id uuid NOT NULL,
    purpose text NOT NULL,
    key_version smallint NOT NULL,
    wrapped_key bytea NOT NULL,
    kms_key_arn text NOT NULL,
    status text NOT NULL DEFAULT 'active',
    retired_at timestamptz,
    destroyed_at timestamptz,
    created_at timestamptz NOT NULL DEFAULT now(),
    updated_at timestamptz NOT NULL DEFAULT now(),
    version integer NOT NULL DEFAULT 1,
    CONSTRAINT pk_tenant_data_keys PRIMARY KEY (id),
    CONSTRAINT uq_tenant_data_keys_tenant_id_purpose_key_version UNIQUE (tenant_id, purpose, key_version),
    CONSTRAINT ck_tenant_data_keys_purpose CHECK (purpose IN ('field_encryption', 'blind_index')),
    CONSTRAINT ck_tenant_data_keys_key_version CHECK (key_version >= 1),
    CONSTRAINT ck_tenant_data_keys_kms_key_arn CHECK (char_length(kms_key_arn) BETWEEN 1 AND 2048),
    CONSTRAINT ck_tenant_data_keys_status CHECK (
        status IN ('active', 'decrypt_only', 'retired', 'destroyed')
    ),
    CONSTRAINT ck_tenant_data_keys_version CHECK (version >= 1),
    CONSTRAINT fk_tenant_data_keys_tenant_id FOREIGN KEY (tenant_id)
        REFERENCES tenants (id) ON DELETE RESTRICT
)""",
    "CREATE UNIQUE INDEX ux_tenant_data_keys_active ON tenant_data_keys (tenant_id, purpose) "
    "WHERE status = 'active'",
    # Platform actions only; actions inside a tenant go to that tenant's audit_log. tenant_id has no foreign
    # key, so the evidence survives the tenant (as Phase 1's audit_log.patient_id).
    """
CREATE TABLE platform_audit_log (
    id bigint GENERATED ALWAYS AS IDENTITY,
    occurred_at timestamptz NOT NULL DEFAULT now(),
    actor_type text NOT NULL,
    actor_id text,
    tenant_id uuid,
    action text NOT NULL,
    target_type text NOT NULL,
    target_id text,
    before_hash bytea,
    after_hash bytea,
    request_id text,
    ip inet,
    user_agent text,
    result text NOT NULL,
    CONSTRAINT pk_platform_audit_log PRIMARY KEY (id),
    CONSTRAINT ck_platform_audit_log_actor_type CHECK (actor_type IN ('operator', 'system')),
    CONSTRAINT ck_platform_audit_log_result CHECK (result IN ('ok', 'denied', 'error')),
    CONSTRAINT ck_platform_audit_log_text CHECK (
        char_length(action) BETWEEN 1 AND 100 AND char_length(target_type) BETWEEN 1 AND 100
        AND char_length(actor_id) <= 100 AND char_length(target_id) <= 200
        AND char_length(request_id) <= 100 AND char_length(user_agent) <= 512
    )
)""",
    "CREATE INDEX ix_platform_audit_log_tenant_id_occurred_at "
    "ON platform_audit_log (tenant_id, occurred_at DESC)",
    """
CREATE FUNCTION reject_append_only_change() RETURNS trigger
    LANGUAGE plpgsql SET search_path = ''
    AS $$ BEGIN
        RAISE EXCEPTION USING ERRCODE = '42501', MESSAGE = TG_TABLE_NAME || ' is append-only';
    END $$""",
    "CREATE TRIGGER platform_audit_log_append_only BEFORE UPDATE OR DELETE ON platform_audit_log "
    "FOR EACH ROW EXECUTE FUNCTION reject_append_only_change()",
    """
CREATE TABLE platform_outbox_events (
    id uuid NOT NULL DEFAULT gen_random_uuid(),
    event_type text NOT NULL,
    aggregate_type text NOT NULL,
    aggregate_id uuid NOT NULL,
    tenant_id uuid,
    payload jsonb NOT NULL,
    occurred_at timestamptz NOT NULL DEFAULT now(),
    published_at timestamptz,
    attempts smallint NOT NULL DEFAULT 0,
    next_attempt_at timestamptz NOT NULL DEFAULT now(),
    last_error text,
    CONSTRAINT pk_platform_outbox_events PRIMARY KEY (id),
    CONSTRAINT ck_platform_outbox_events_payload CHECK (octet_length(payload::text) <= 65536),
    CONSTRAINT ck_platform_outbox_events_attempts CHECK (attempts >= 0),
    CONSTRAINT ck_platform_outbox_events_text CHECK (
        char_length(event_type) BETWEEN 1 AND 100 AND char_length(aggregate_type) BETWEEN 1 AND 100
        AND char_length(last_error) <= 2000
    )
)""",
    "CREATE INDEX ix_platform_outbox_events_unpublished ON platform_outbox_events (next_attempt_at) "
    "WHERE published_at IS NULL",
)

# Template T6 lookups (data LLD 2.5): each returns only the rows that match its key. {s} is the schema.
FUNCTIONS = {
    "resolve_channel_route(text, text)": """
CREATE FUNCTION {s}.resolve_channel_route(p_channel text, p_external_key text)
RETURNS TABLE (tenant_id uuid, branch_id uuid, db_cluster_id uuid, tenant_status text)
    LANGUAGE sql STABLE SECURITY DEFINER SET search_path = ''
AS $$
    SELECT r.tenant_id, r.branch_id, t.db_cluster_id, t.status
      FROM {s}.channel_routes r
      JOIN {s}.tenants t ON t.id = r.tenant_id
     WHERE r.channel = p_channel AND r.external_key = p_external_key AND r.status = 'active'
$$""",
    "resolve_tenant_domain(text)": """
CREATE FUNCTION {s}.resolve_tenant_domain(p_host text)
RETURNS TABLE (tenant_id uuid, domain_kind text, db_cluster_id uuid, tenant_status text)
    LANGUAGE sql STABLE SECURITY DEFINER SET search_path = ''
AS $$
    SELECT d.tenant_id, d.kind, t.db_cluster_id, t.status
      FROM {s}.tenant_domains d
      JOIN {s}.tenants t ON t.id = d.tenant_id
     WHERE lower(d.host) = lower(p_host) AND d.status = 'active'
$$""",
    "tenant_runtime_config(uuid)": """
CREATE FUNCTION {s}.tenant_runtime_config(p_tenant_id uuid)
RETURNS TABLE (tenant_id uuid, status text, tier text, db_cluster_id uuid, timezone text,
               default_locale text, ai_enabled boolean, voice_enabled boolean,
               outbound_messaging_enabled boolean, read_only_mode boolean)
    LANGUAGE sql STABLE SECURITY DEFINER SET search_path = ''
AS $$
    SELECT t.id, t.status, t.tier, t.db_cluster_id, t.timezone, t.default_locale,
           c.ai_enabled, c.voice_enabled, c.outbound_messaging_enabled, c.read_only_mode
      FROM {s}.tenants t
      JOIN {s}.tenant_controls c ON c.tenant_id = t.id
     WHERE t.id = p_tenant_id
$$""",
    "list_active_tenants()": """
CREATE FUNCTION {s}.list_active_tenants()
RETURNS TABLE (tenant_id uuid, db_cluster_id uuid, timezone text, is_canary boolean)
    LANGUAGE sql STABLE SECURITY DEFINER SET search_path = ''
AS $$
    SELECT t.id, t.db_cluster_id, t.timezone, t.is_canary
      FROM {s}.tenants t
     WHERE t.status = 'active'
     ORDER BY t.id
$$""",
}


def _target() -> tuple[str, SchemaSet]:
    config = op.get_context().config
    if config is None:
        raise RuntimeError("run migrations through the Alembic command line (env.py sets the target)")
    schema: str = config.attributes["schema"]
    schema_set: SchemaSet = config.attributes["schema_set"]
    names = (
        schema, schema_set.tenant_schema, schema_set.app_role, schema_set.gateway_role,
        schema_set.platform_ops_role, schema_set.maintenance_role,
    )  # fmt: skip
    for name in names:
        if not _IDENTIFIER.match(name):
            raise ValueError(f"unsafe identifier {name!r}")
    return schema, schema_set


def _function_grants(roles: SchemaSet) -> dict[str, tuple[str, ...]]:
    return {
        "resolve_channel_route(text, text)": (roles.gateway_role, roles.app_role),
        "resolve_tenant_domain(text)": (roles.app_role,),
        "tenant_runtime_config(uuid)": (roles.app_role, roles.maintenance_role),
        "list_active_tenants()": (roles.app_role, roles.maintenance_role),
    }


def _insert_tenant_1(schema_set: SchemaSet) -> None:
    """Tenant 1 where the Phase 1 data lives: the tenant schema holds the single clinic_settings row."""
    bind = op.get_bind()
    settings_table = f'"{schema_set.tenant_schema}".clinic_settings'
    if bind.execute(text("SELECT to_regclass(:name) IS NULL"), {"name": settings_table}).scalar_one():
        return
    # Since tenant revision 0007 clinic_migrator is under the tenant policy: reading clinic_settings needs a
    # tenant context, and tenant 1's row is the one read. An error ends the transaction, and the setting too.
    bind.execute(text("SELECT set_config('app.tenant_id', :tenant_id, true)"), {"tenant_id": TENANT_1_ID})
    _copy_tenant_1(bind, settings_table)
    bind.execute(text("SELECT set_config('app.tenant_id', '', true)"))


def _copy_tenant_1(bind: Connection, settings_table: str) -> None:
    if bind.execute(text(f"SELECT count(*) FROM {settings_table}")).scalar_one() != 1:  # noqa: S608  # checked
        return
    cluster_id = uuid.uuid7()
    bind.execute(
        text(
            "INSERT INTO db_clusters (id, name, provider, kind, pg_major, dsn_secret_arn, status) "
            "VALUES (:id, :name, 'supabase', 'shared', "
            "current_setting('server_version_num')::integer / 10000, :dsn_ref, 'active')"
        ),
        {"id": cluster_id, "name": SHARED_CLUSTER_NAME, "dsn_ref": LOCAL_DSN_REF},
    )
    # Values come from the row itself, so no name appears in the SQL text.
    bind.execute(
        text(
            "INSERT INTO tenants "  # noqa: S608  # the only identifier was checked in _target()
            "(id, slug, legal_name, display_name, status, db_cluster_id, kms_key_arn, timezone) "
            "SELECT :tenant_id, "
            "left(trim(both '-' from regexp_replace(lower(clinic_name), '[^a-z0-9]+', '-', 'g')), 40), "
            "left(clinic_name, 200), left(clinic_name, 120), 'active', :cluster_id, :kms_ref, timezone "
            f"FROM {settings_table}"
        ),
        {"tenant_id": TENANT_1_ID, "cluster_id": cluster_id, "kms_ref": LOCAL_KMS_KEY_REF},
    )
    bind.execute(
        text("INSERT INTO tenant_controls (tenant_id) VALUES (:tenant_id)"), {"tenant_id": TENANT_1_ID}
    )


def upgrade() -> None:
    schema, roles = _target()
    for statement in TABLE_DDL:
        op.execute(statement)
    for table in T6_TABLES:
        op.execute(f"ALTER TABLE {table} ENABLE ROW LEVEL SECURITY")
        op.execute(
            f"CREATE POLICY ops_all ON {table} FOR ALL TO {roles.platform_ops_role} "
            "USING (true) WITH CHECK (true)"
        )
    for table in FORCED_TABLES:
        op.execute(f"ALTER TABLE {table} ENABLE ROW LEVEL SECURITY")
        op.execute(f"ALTER TABLE {table} FORCE ROW LEVEL SECURITY")
        op.execute(
            f"CREATE POLICY ops_all ON {table} FOR ALL TO {roles.platform_ops_role}, clinic_migrator "
            "USING (true) WITH CHECK (true)"
        )
    op.execute(
        f"CREATE POLICY maintenance_insert ON platform_outbox_events FOR INSERT TO {roles.maintenance_role} "
        "WITH CHECK (true)"
    )
    # Runtime roles get nothing on the T6 tables; operators manage the catalog through the ops API.
    for table in OPS_DML_TABLES:
        op.execute(f"GRANT SELECT, INSERT, UPDATE, DELETE ON {table} TO {roles.platform_ops_role}")
    # Template T5: the audit log is append-only for every role, the owner included (trigger above).
    op.execute(f"GRANT SELECT, INSERT ON platform_audit_log TO {roles.platform_ops_role}")
    op.execute(f"GRANT SELECT, INSERT ON platform_outbox_events TO {roles.platform_ops_role}")
    op.execute(f"GRANT INSERT ON platform_outbox_events TO {roles.maintenance_role}")
    for signature, ddl in FUNCTIONS.items():
        op.execute(ddl.format(s=schema))
        op.execute(f"REVOKE ALL ON FUNCTION {schema}.{signature} FROM PUBLIC")
        grantees = ", ".join(_function_grants(roles)[signature])
        op.execute(f"GRANT EXECUTE ON FUNCTION {schema}.{signature} TO {grantees}")
    _insert_tenant_1(roles)


def _refuse_data_loss() -> None:
    """Rule M-12: drop only what this revision created; anything else is evidence or customer data."""
    if context.get_x_argument(as_dictionary=True).get("allow_data_loss") == revision:
        return
    bind = op.get_bind()
    counts = bind.execute(
        text(
            "SELECT"
            " (SELECT count(*) FROM tenants WHERE id <> CAST(:t1 AS uuid)) AS other_tenants,"
            " (SELECT count(*) FROM db_clusters WHERE id NOT IN"
            "   (SELECT db_cluster_id FROM tenants WHERE id = CAST(:t1 AS uuid))) AS other_clusters,"
            " (SELECT count(*) FROM tenant_controls WHERE tenant_id <> CAST(:t1 AS uuid)) AS other_controls,"
            " (SELECT count(*) FROM tenant_domains) AS tenant_domains,"
            " (SELECT count(*) FROM channel_routes) AS channel_routes,"
            " (SELECT count(*) FROM tenant_data_keys) AS tenant_data_keys,"
            " (SELECT count(*) FROM platform_audit_log) AS platform_audit_log,"
            " (SELECT count(*) FROM platform_outbox_events) AS platform_outbox_events"
        ),
        {"t1": TENANT_1_ID},
    ).one()
    found = {name: value for name, value in counts._mapping.items() if value}
    if found:
        raise RuntimeError(
            f"p001 downgrade refused: rows this revision did not create exist {found}. Audit rows are "
            "evidence (data LLD 4.1 rule M-12); with an approved change record run again with "
            "-x allow_data_loss=p001."
        )


def downgrade() -> None:
    schema, _ = _target()
    _refuse_data_loss()
    for signature in FUNCTIONS:
        op.execute(f"DROP FUNCTION {schema}.{signature}")
    for table in TABLES:
        op.execute(f"DROP TABLE {table}")
    op.execute("DROP FUNCTION reject_append_only_change()")
