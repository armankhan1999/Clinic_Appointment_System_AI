"""Staff and operator identity: sessions, sign-in state, identity index, operators (P3-S01-T02; data LLD
2.5, 3.2, 3.3; controls CTL-09 and CTL-14).

Platform history, shared cluster only. Every table is new and born final (rule M-11); the only existing
table touched is tenants, which new foreign keys reference, so lock_timeout bounds the wait (rule M-3).

- T6 (enabled, not forced): staff_sessions and staff_identity_index are read before a tenant is known.
  Runtime roles get no table privilege, only the SECURITY DEFINER functions resolve_staff_session,
  create_staff_session, revoke_staff_session and staff_tenants_for_sub. Operators may read, revoke and
  delete staff sessions and identity links but never write a token hash or a link, so no operator can
  sign in as a staff member (CTL-14). oidc_login_states is owner-only: no policy, no grant.
- Forced, ops_all for the ops role and the owner: operators, operator_sessions, operator_access_grants,
  idp_connections and role_templates. operator_access_grants and idp_connections add template T2
  tenant_read; role_templates adds template T3 runtime_read.
- Session tokens, sign-in state and nonces are stored as SHA-256 digests only (32 bytes, checked); the PKCE
  verifier and IdP client secrets are stored encrypted by the application (data LLD 5.5).
- The T2 policies call platform.current_tenant_id(), created here: an invoker function that returns the
  tenant schema's current_tenant_id() (data LLD 2.4). PL/pgSQL resolves that call when it runs, so this
  revision deploys before tenant revision 0004 creates the helper (deploy order, data LLD 4.9), and the
  policy fails closed with 42501 while no tenant context is set.

Downgrade drops the tables only while they are empty (rule M-12), unless run with -x allow_data_loss=p002.

Revision ID: p002
Revises: p001
Create Date: 2026-12-15
"""

import re
from collections.abc import Sequence

from alembic import context, op
from sqlalchemy import text

from clinic.config import SchemaSet

revision: str = "p002"
down_revision: str | None = "p001"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None
PHASE = "expand"

T6_TABLES = ("staff_identity_index", "staff_sessions")
OWNER_ONLY_TABLES = ("oidc_login_states",)
FORCED_TABLES = (
    "operators",
    "operator_sessions",
    "operator_access_grants",
    "idp_connections",
    "role_templates",
)
TENANT_READ_TABLES = ("operator_access_grants", "idp_connections")
RUNTIME_READ_TABLES = ("role_templates",)
# Dropped in this order: children before the tables they reference.
TABLES = (
    "operator_access_grants", "operator_sessions", "operators", "oidc_login_states", "staff_sessions",
    "staff_identity_index", "idp_connections", "role_templates",
)  # fmt: skip
_IDENTIFIER = re.compile(r"[a-z_][a-z0-9_]{0,62}")
# A permission code is dot-separated lower-case words, for example appointments.book (data LLD 3.2).
_PERMISSION = "[a-z][a-z0-9_]*([.][a-z][a-z0-9_]*)+"

TABLE_DDL = (
    """
CREATE TABLE operators (
    id uuid NOT NULL DEFAULT gen_random_uuid(),
    cognito_sub text NOT NULL,
    email text NOT NULL,
    display_name text NOT NULL,
    role text NOT NULL,
    status text NOT NULL DEFAULT 'active',
    last_login_at timestamptz,
    created_at timestamptz NOT NULL DEFAULT now(),
    updated_at timestamptz NOT NULL DEFAULT now(),
    version integer NOT NULL DEFAULT 1,
    CONSTRAINT pk_operators PRIMARY KEY (id),
    CONSTRAINT uq_operators_cognito_sub UNIQUE (cognito_sub),
    CONSTRAINT ck_operators_role CHECK (role IN ('support', 'engineer', 'billing', 'compliance', 'admin')),
    CONSTRAINT ck_operators_status CHECK (status IN ('active', 'disabled')),
    CONSTRAINT ck_operators_text CHECK (
        char_length(cognito_sub) BETWEEN 1 AND 128 AND char_length(email) BETWEEN 3 AND 254
        AND position('@' IN email) > 1 AND char_length(display_name) BETWEEN 1 AND 120
    ),
    CONSTRAINT ck_operators_version CHECK (version >= 1)
)""",
    "CREATE UNIQUE INDEX ux_operators_email ON operators (lower(email))",
    """
CREATE TABLE operator_sessions (
    id uuid NOT NULL DEFAULT gen_random_uuid(),
    operator_id uuid NOT NULL,
    token_hash bytea NOT NULL,
    created_at timestamptz NOT NULL DEFAULT now(),
    expires_at timestamptz NOT NULL,
    idle_expires_at timestamptz NOT NULL,
    last_seen_at timestamptz NOT NULL DEFAULT now(),
    mfa_at timestamptz NOT NULL,
    created_ip inet,
    user_agent text,
    revoked_at timestamptz,
    CONSTRAINT pk_operator_sessions PRIMARY KEY (id),
    CONSTRAINT uq_operator_sessions_token_hash UNIQUE (token_hash),
    CONSTRAINT ck_operator_sessions_token_hash CHECK (octet_length(token_hash) = 32),
    CONSTRAINT ck_operator_sessions_expires_at CHECK (
        expires_at > created_at AND idle_expires_at > created_at AND idle_expires_at <= expires_at
    ),
    CONSTRAINT ck_operator_sessions_user_agent CHECK (char_length(user_agent) <= 300),
    CONSTRAINT fk_operator_sessions_operator_id FOREIGN KEY (operator_id)
        REFERENCES operators (id) ON DELETE CASCADE
)""",
    "CREATE INDEX ix_operator_sessions_operator_id ON operator_sessions (operator_id) "
    "WHERE revoked_at IS NULL",
    "CREATE INDEX ix_operator_sessions_expires_at ON operator_sessions (expires_at)",
    # support_ticket_id references support_tickets, which a later revision creates; its foreign key is
    # added NOT VALID there (rule M-15).
    """
CREATE TABLE operator_access_grants (
    id uuid NOT NULL DEFAULT gen_random_uuid(),
    tenant_id uuid NOT NULL,
    operator_id uuid NOT NULL,
    reason text NOT NULL,
    ticket_ref text NOT NULL,
    support_ticket_id uuid,
    scope text NOT NULL,
    status text NOT NULL DEFAULT 'requested',
    approved_by_operator_id uuid,
    tenant_approval_required boolean NOT NULL DEFAULT false,
    tenant_approved_by uuid,
    starts_at timestamptz,
    expires_at timestamptz,
    revoked_at timestamptz,
    revoke_reason text,
    created_at timestamptz NOT NULL DEFAULT now(),
    updated_at timestamptz NOT NULL DEFAULT now(),
    version integer NOT NULL DEFAULT 1,
    CONSTRAINT pk_operator_access_grants PRIMARY KEY (id),
    CONSTRAINT ck_operator_access_grants_scope CHECK (scope IN ('read_only', 'support_write')),
    CONSTRAINT ck_operator_access_grants_status CHECK (
        status IN ('requested', 'approved', 'rejected', 'active', 'expired', 'revoked')
    ),
    CONSTRAINT ck_operator_access_grants_reason CHECK (char_length(reason) BETWEEN 20 AND 500),
    CONSTRAINT ck_operator_access_grants_text CHECK (
        char_length(ticket_ref) BETWEEN 1 AND 64 AND char_length(revoke_reason) <= 500
    ),
    CONSTRAINT ck_operator_access_grants_two_person CHECK (
        approved_by_operator_id IS NULL OR approved_by_operator_id <> operator_id
    ),
    -- The 2-hour ceiling of P3-S08-AC2; an end time needs a start, so the ceiling always applies.
    CONSTRAINT ck_operator_access_grants_window CHECK (
        expires_at IS NULL OR (starts_at IS NOT NULL AND expires_at > starts_at
                               AND expires_at <= starts_at + interval '2 hours')
    ),
    CONSTRAINT ck_operator_access_grants_active CHECK (
        status NOT IN ('approved', 'active') OR approved_by_operator_id IS NOT NULL
    ),
    -- Write scope always needs the tenant's approval (P3-S08-AC5).
    CONSTRAINT ck_operator_access_grants_tenant CHECK (
        status <> 'active' OR tenant_approved_by IS NOT NULL
        OR (scope = 'read_only' AND NOT tenant_approval_required)
    ),
    CONSTRAINT ck_operator_access_grants_version CHECK (version >= 1),
    CONSTRAINT fk_operator_access_grants_tenant_id FOREIGN KEY (tenant_id)
        REFERENCES tenants (id) ON DELETE RESTRICT,
    CONSTRAINT fk_operator_access_grants_operator_id FOREIGN KEY (operator_id)
        REFERENCES operators (id) ON DELETE RESTRICT,
    CONSTRAINT fk_operator_access_grants_approved_by_operator_id FOREIGN KEY (approved_by_operator_id)
        REFERENCES operators (id) ON DELETE RESTRICT
)""",
    "CREATE INDEX ix_operator_access_grants_tenant_id_status ON operator_access_grants (tenant_id, status)",
    "CREATE INDEX ix_operator_access_grants_operator_id ON operator_access_grants (operator_id)",
    "CREATE INDEX ix_operator_access_grants_approved_by_operator_id ON operator_access_grants "
    "(approved_by_operator_id) WHERE approved_by_operator_id IS NOT NULL",
    """
CREATE TABLE idp_connections (
    id uuid NOT NULL DEFAULT gen_random_uuid(),
    tenant_id uuid NOT NULL,
    protocol text NOT NULL,
    cognito_provider_name text NOT NULL,
    display_name text NOT NULL,
    issuer text,
    client_id text,
    client_secret_ct bytea,
    enc_key_version smallint,
    saml_metadata_url text,
    email_domains text[] NOT NULL DEFAULT '{}',
    status text NOT NULL DEFAULT 'draft',
    created_at timestamptz NOT NULL DEFAULT now(),
    updated_at timestamptz NOT NULL DEFAULT now(),
    version integer NOT NULL DEFAULT 1,
    CONSTRAINT pk_idp_connections PRIMARY KEY (id),
    CONSTRAINT uq_idp_connections_cognito_provider_name UNIQUE (cognito_provider_name),
    CONSTRAINT ck_idp_connections_protocol CHECK (
        protocol IN ('oidc', 'saml') AND (protocol = 'oidc') = (issuer IS NOT NULL AND client_id IS NOT NULL)
    ),
    CONSTRAINT ck_idp_connections_status CHECK (status IN ('draft', 'testing', 'active', 'disabled')),
    CONSTRAINT ck_idp_connections_client_secret CHECK (
        (client_secret_ct IS NULL) = (enc_key_version IS NULL) AND octet_length(client_secret_ct) <= 4096
        AND enc_key_version >= 1
    ),
    CONSTRAINT ck_idp_connections_text CHECK (
        char_length(cognito_provider_name) BETWEEN 1 AND 32 AND char_length(display_name) BETWEEN 1 AND 120
        AND char_length(issuer) <= 2048 AND char_length(client_id) <= 256
        AND char_length(saml_metadata_url) <= 2048
    ),
    -- Lower-case host names for home-realm discovery; no empty or NULL element.
    CONSTRAINT ck_idp_connections_email_domains CHECK (
        cardinality(email_domains) <= 50 AND array_position(email_domains, NULL) IS NULL
        AND array_to_string(email_domains, ',') ~ '^([a-z0-9.-]{3,253}(,[a-z0-9.-]{3,253})*)?$'
    ),
    CONSTRAINT ck_idp_connections_version CHECK (version >= 1),
    CONSTRAINT fk_idp_connections_tenant_id FOREIGN KEY (tenant_id) REFERENCES tenants (id) ON DELETE RESTRICT
)""",
    "CREATE INDEX ix_idp_connections_tenant_id ON idp_connections (tenant_id)",
    "CREATE INDEX ix_idp_connections_email_domains ON idp_connections USING gin (email_domains)",
    # Staff work identities only: the cognito subject is a pseudonymous identifier, and the staff record with
    # the person's name and contact details stays in the tenant's staff_users (data LLD 3.3).
    """
CREATE TABLE staff_identity_index (
    id uuid NOT NULL DEFAULT gen_random_uuid(),
    cognito_sub text NOT NULL,
    tenant_id uuid NOT NULL,
    staff_user_id uuid NOT NULL,
    status text NOT NULL DEFAULT 'active',
    created_at timestamptz NOT NULL DEFAULT now(),
    updated_at timestamptz NOT NULL DEFAULT now(),
    CONSTRAINT pk_staff_identity_index PRIMARY KEY (id),
    CONSTRAINT uq_staff_identity_index_cognito_sub_tenant_id UNIQUE (cognito_sub, tenant_id),
    CONSTRAINT ck_staff_identity_index_cognito_sub CHECK (char_length(cognito_sub) BETWEEN 1 AND 128),
    CONSTRAINT ck_staff_identity_index_status CHECK (status IN ('active', 'disabled')),
    CONSTRAINT fk_staff_identity_index_tenant_id FOREIGN KEY (tenant_id)
        REFERENCES tenants (id) ON DELETE RESTRICT
)""",
    "CREATE INDEX ix_staff_identity_index_tenant_id ON staff_identity_index (tenant_id, staff_user_id)",
    """
CREATE TABLE staff_sessions (
    id uuid NOT NULL DEFAULT gen_random_uuid(),
    tenant_id uuid NOT NULL,
    staff_user_id uuid NOT NULL,
    cognito_sub text,
    token_hash bytea NOT NULL,
    auth_method text NOT NULL,
    mfa_at timestamptz,
    reauth_at timestamptz,
    active_branch_id uuid,
    created_at timestamptz NOT NULL DEFAULT now(),
    expires_at timestamptz NOT NULL,
    last_seen_at timestamptz NOT NULL DEFAULT now(),
    created_ip inet,
    user_agent text,
    revoked_at timestamptz,
    revoke_reason text,
    CONSTRAINT pk_staff_sessions PRIMARY KEY (id),
    CONSTRAINT uq_staff_sessions_token_hash UNIQUE (token_hash),
    CONSTRAINT ck_staff_sessions_token_hash CHECK (octet_length(token_hash) = 32),
    CONSTRAINT ck_staff_sessions_auth_method CHECK (
        auth_method IN ('cognito', 'cognito_federated', 'password_legacy')
    ),
    CONSTRAINT ck_staff_sessions_cognito_sub CHECK (
        (cognito_sub IS NOT NULL OR auth_method = 'password_legacy') AND char_length(cognito_sub) <= 128
    ),
    -- The 12-hour absolute limit (NFR in P3-S01-AC3) holds whatever the service passes.
    CONSTRAINT ck_staff_sessions_expires_at CHECK (
        expires_at > created_at AND expires_at <= created_at + interval '12 hours'
    ),
    CONSTRAINT ck_staff_sessions_user_agent CHECK (char_length(user_agent) <= 300),
    CONSTRAINT ck_staff_sessions_revoked CHECK (
        (revoked_at IS NULL) = (revoke_reason IS NULL)
        AND revoke_reason IN ('logout', 'idle', 'admin', 'mfa_reset', 'offboarded', 'tenant_suspended')
    ),
    CONSTRAINT fk_staff_sessions_tenant_id FOREIGN KEY (tenant_id) REFERENCES tenants (id) ON DELETE RESTRICT
)""",
    "CREATE INDEX ix_staff_sessions_tenant_user ON staff_sessions (tenant_id, staff_user_id) "
    "WHERE revoked_at IS NULL",
    "CREATE INDEX ix_staff_sessions_expires_at ON staff_sessions (expires_at)",
    # tenant_id has no foreign key (data LLD 3.2): the row is deleted an hour after it expires.
    """
CREATE TABLE oidc_login_states (
    id uuid NOT NULL DEFAULT gen_random_uuid(),
    tenant_id uuid,
    client text NOT NULL,
    state_hash bytea NOT NULL,
    nonce_hash bytea NOT NULL,
    pkce_verifier_ct bytea NOT NULL,
    redirect_path text NOT NULL DEFAULT '/',
    created_at timestamptz NOT NULL DEFAULT now(),
    expires_at timestamptz NOT NULL,
    consumed_at timestamptz,
    CONSTRAINT pk_oidc_login_states PRIMARY KEY (id),
    CONSTRAINT uq_oidc_login_states_state_hash UNIQUE (state_hash),
    CONSTRAINT ck_oidc_login_states_client CHECK (client IN ('staff_web', 'ops')),
    CONSTRAINT ck_oidc_login_states_tenant_id CHECK (client = 'staff_web' OR tenant_id IS NULL),
    CONSTRAINT ck_oidc_login_states_hashes CHECK (
        octet_length(state_hash) = 32 AND octet_length(nonce_hash) = 32
    ),
    CONSTRAINT ck_oidc_login_states_pkce_verifier_ct CHECK (
        octet_length(pkce_verifier_ct) BETWEEN 1 AND 1024
    ),
    -- A path on our own host only: no scheme, no protocol-relative '//', no backslash, space or control.
    CONSTRAINT ck_oidc_login_states_redirect_path CHECK (
        char_length(redirect_path) <= 2048 AND redirect_path ~ '^/([^/]|$)'
        AND redirect_path !~ '[[:space:][:cntrl:]]' AND position(chr(92) IN redirect_path) = 0
    ),
    CONSTRAINT ck_oidc_login_states_expires_at CHECK (
        expires_at > created_at AND expires_at <= created_at + interval '10 minutes'
    ),
    CONSTRAINT ck_oidc_login_states_consumed_at CHECK (consumed_at IS NULL OR consumed_at >= created_at)
)""",
    "CREATE INDEX ix_oidc_login_states_expires_at ON oidc_login_states (expires_at)",
    f"""
CREATE TABLE role_templates (
    id uuid NOT NULL DEFAULT gen_random_uuid(),
    code text NOT NULL,
    name text NOT NULL,
    description text NOT NULL DEFAULT '',
    permissions text[] NOT NULL,
    is_system boolean NOT NULL DEFAULT true,
    created_at timestamptz NOT NULL DEFAULT now(),
    updated_at timestamptz NOT NULL DEFAULT now(),
    version integer NOT NULL DEFAULT 1,
    CONSTRAINT pk_role_templates PRIMARY KEY (id),
    CONSTRAINT uq_role_templates_code UNIQUE (code),
    CONSTRAINT ck_role_templates_code CHECK (code ~ '^[a-z][a-z0-9_]{{1,39}}$'),
    CONSTRAINT ck_role_templates_text CHECK (
        char_length(name) BETWEEN 1 AND 80 AND char_length(description) <= 500
    ),
    CONSTRAINT ck_role_templates_permissions CHECK (
        cardinality(permissions) <= 500 AND array_position(permissions, NULL) IS NULL
        AND array_to_string(permissions, ',') ~ '^({_PERMISSION}(,{_PERMISSION})*)?$'
    ),
    CONSTRAINT ck_role_templates_version CHECK (version >= 1)
)""",
)

# The T2 policies' tenant (data LLD 2.4): an invoker function, so the caller's context decides. {t} is the
# tenant schema of the same schema set.
TENANT_HELPER = """
CREATE FUNCTION {s}.current_tenant_id() RETURNS uuid
    LANGUAGE plpgsql STABLE PARALLEL SAFE SET search_path = ''
AS $$
BEGIN
    RETURN {t}.current_tenant_id();
END
$$"""

# Template T6 (data LLD 2.5, 3.3). {s} is the platform schema. Column references carry a table alias
# because the RETURNS TABLE columns are variables inside a PL/pgSQL body.
FUNCTIONS = {
    "resolve_staff_session(bytea, interval, interval)": """
CREATE FUNCTION {s}.resolve_staff_session(p_token_hash bytea, p_idle_timeout interval, p_touch_after interval)
RETURNS TABLE (session_id uuid, tenant_id uuid, staff_user_id uuid, auth_method text, mfa_at timestamptz,
               reauth_at timestamptz, active_branch_id uuid, created_at timestamptz, expires_at timestamptz,
               tenant_status text, db_cluster_id uuid)
    LANGUAGE plpgsql VOLATILE SECURITY DEFINER SET search_path = ''
AS $$
DECLARE
    v_id uuid;
    v_last_seen_at timestamptz;
BEGIN
    IF p_idle_timeout IS NULL OR p_idle_timeout <= interval '0' THEN
        RAISE EXCEPTION USING ERRCODE = '22023', MESSAGE = 'idle timeout must be a positive interval';
    END IF;
    SELECT s.id, s.last_seen_at INTO v_id, v_last_seen_at
      FROM {s}.staff_sessions s
     WHERE s.token_hash = p_token_hash AND s.revoked_at IS NULL AND s.expires_at > now();
    IF v_id IS NULL THEN
        RETURN;
    END IF;
    IF v_last_seen_at < now() - p_idle_timeout THEN
        UPDATE {s}.staff_sessions s SET revoked_at = now(), revoke_reason = 'idle'
         WHERE s.id = v_id AND s.revoked_at IS NULL;
        RETURN;
    END IF;
    -- Activity is written at most once per p_touch_after; NULL checks without counting as activity.
    IF p_touch_after IS NOT NULL AND v_last_seen_at < now() - p_touch_after THEN
        UPDATE {s}.staff_sessions s SET last_seen_at = now() WHERE s.id = v_id;
    END IF;
    RETURN QUERY
        SELECT s.id, s.tenant_id, s.staff_user_id, s.auth_method, s.mfa_at, s.reauth_at, s.active_branch_id,
               s.created_at, s.expires_at, t.status, t.db_cluster_id
          FROM {s}.staff_sessions s
          JOIN {s}.tenants t ON t.id = s.tenant_id
         WHERE s.id = v_id;
END
$$""",
    "create_staff_session(uuid, uuid, uuid, text, text, bytea, timestamptz, uuid, interval, inet, text)": """
CREATE FUNCTION {s}.create_staff_session(
    p_session_id uuid, p_tenant_id uuid, p_staff_user_id uuid, p_cognito_sub text, p_auth_method text,
    p_token_hash bytea, p_mfa_at timestamptz, p_active_branch_id uuid, p_absolute_timeout interval,
    p_created_ip inet, p_user_agent text)
RETURNS uuid
    LANGUAGE plpgsql VOLATILE SECURITY DEFINER SET search_path = ''
AS $$
BEGIN
    IF p_absolute_timeout IS NULL OR p_absolute_timeout <= interval '0' THEN
        RAISE EXCEPTION USING ERRCODE = '22023', MESSAGE = 'absolute timeout must be a positive interval';
    END IF;
    -- A Cognito sign-in opens a session only where that subject has an active staff account.
    IF p_auth_method IS DISTINCT FROM 'password_legacy' AND NOT EXISTS (
        SELECT 1 FROM {s}.staff_identity_index i
         WHERE i.cognito_sub = p_cognito_sub AND i.tenant_id = p_tenant_id
           AND i.staff_user_id = p_staff_user_id AND i.status = 'active'
    ) THEN
        RAISE EXCEPTION USING ERRCODE = '42501', MESSAGE = 'no active staff identity in this tenant';
    END IF;
    INSERT INTO {s}.staff_sessions (id, tenant_id, staff_user_id, cognito_sub, token_hash, auth_method,
                                    mfa_at, active_branch_id, expires_at, created_ip, user_agent)
    VALUES (p_session_id, p_tenant_id, p_staff_user_id, p_cognito_sub, p_token_hash, p_auth_method,
            p_mfa_at, p_active_branch_id, now() + p_absolute_timeout, p_created_ip, left(p_user_agent, 300));
    RETURN p_session_id;
END
$$""",
    "revoke_staff_session(uuid, uuid, text)": """
CREATE FUNCTION {s}.revoke_staff_session(p_staff_user_id uuid, p_session_id uuid, p_reason text)
RETURNS integer
    LANGUAGE plpgsql VOLATILE SECURITY DEFINER SET search_path = ''
AS $$
DECLARE
    -- The tenant comes from the caller's transaction context only; without one this raises 42501.
    v_tenant_id uuid := {s}.current_tenant_id();
    v_count integer;
BEGIN
    IF p_staff_user_id IS NULL OR p_reason IS NULL THEN
        RAISE EXCEPTION USING ERRCODE = '22023', MESSAGE = 'staff user and reason are required';
    END IF;
    UPDATE {s}.staff_sessions s SET revoked_at = now(), revoke_reason = p_reason
     WHERE s.tenant_id = v_tenant_id AND s.staff_user_id = p_staff_user_id AND s.revoked_at IS NULL
       AND (p_session_id IS NULL OR s.id = p_session_id);
    GET DIAGNOSTICS v_count = ROW_COUNT;
    RETURN v_count;
END
$$""",
    "staff_tenants_for_sub(text)": """
CREATE FUNCTION {s}.staff_tenants_for_sub(p_cognito_sub text)
RETURNS TABLE (tenant_id uuid, staff_user_id uuid, display_name text, tenant_status text, db_cluster_id uuid)
    LANGUAGE sql STABLE SECURITY DEFINER SET search_path = ''
AS $$
    SELECT i.tenant_id, i.staff_user_id, t.display_name, t.status, t.db_cluster_id
      FROM {s}.staff_identity_index i
      JOIN {s}.tenants t ON t.id = i.tenant_id
     WHERE i.cognito_sub = p_cognito_sub AND i.status = 'active'
     ORDER BY t.display_name, i.tenant_id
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
        if not _IDENTIFIER.fullmatch(name):
            raise ValueError(f"unsafe identifier {name!r}")
    return schema, schema_set


def upgrade() -> None:
    schema, roles = _target()
    ops, app = roles.platform_ops_role, roles.app_role
    # The new foreign keys lock tenants briefly; a busy table makes this fail fast, not queue (rule M-3).
    op.execute("SET LOCAL lock_timeout = '3s'")
    for statement in TABLE_DDL:
        op.execute(statement)
    op.execute(TENANT_HELPER.format(s=schema, t=roles.tenant_schema))
    op.execute(f"REVOKE ALL ON FUNCTION {schema}.current_tenant_id() FROM PUBLIC")
    op.execute(f"GRANT EXECUTE ON FUNCTION {schema}.current_tenant_id() TO {app}")

    for table in (*T6_TABLES, *OWNER_ONLY_TABLES):
        op.execute(f"ALTER TABLE {table} ENABLE ROW LEVEL SECURITY")
    for table in T6_TABLES:
        op.execute(f"CREATE POLICY ops_all ON {table} FOR ALL TO {ops} USING (true) WITH CHECK (true)")
    for table in FORCED_TABLES:
        op.execute(f"ALTER TABLE {table} ENABLE ROW LEVEL SECURITY")
        op.execute(f"ALTER TABLE {table} FORCE ROW LEVEL SECURITY")
        op.execute(
            f"CREATE POLICY ops_all ON {table} FOR ALL TO {ops}, clinic_migrator "
            "USING (true) WITH CHECK (true)"
        )
    for table in TENANT_READ_TABLES:
        op.execute(
            f"CREATE POLICY tenant_read ON {table} FOR SELECT TO {app} "
            f"USING (tenant_id = (SELECT {schema}.current_tenant_id()))"
        )
        op.execute(f"GRANT SELECT ON {table} TO {app}")
    readers = f"{app}, {roles.gateway_role}, {roles.maintenance_role}"
    for table in RUNTIME_READ_TABLES:
        op.execute(f"CREATE POLICY runtime_read ON {table} FOR SELECT TO {readers} USING (true)")
        op.execute(f"GRANT SELECT ON {table} TO {readers}")

    # Operators disable rather than delete people and keep grants as evidence (retention RC-ID, RC-AUDIT).
    for table in ("operators", "operator_access_grants"):
        op.execute(f"GRANT SELECT, INSERT, UPDATE ON {table} TO {ops}")
    for table in ("operator_sessions", "idp_connections", "role_templates"):
        op.execute(f"GRANT SELECT, INSERT, UPDATE, DELETE ON {table} TO {ops}")
    # No INSERT and no update of the hash or the link: an operator cannot sign in as a staff member.
    op.execute(f"GRANT SELECT, DELETE ON staff_sessions, staff_identity_index TO {ops}")
    op.execute(f"GRANT UPDATE (revoked_at, revoke_reason) ON staff_sessions TO {ops}")
    op.execute(f"GRANT UPDATE (status, updated_at) ON staff_identity_index TO {ops}")

    for signature, ddl in FUNCTIONS.items():
        op.execute(ddl.format(s=schema))
        op.execute(f"REVOKE ALL ON FUNCTION {schema}.{signature} FROM PUBLIC")
        op.execute(f"GRANT EXECUTE ON FUNCTION {schema}.{signature} TO {app}")


def _refuse_data_loss() -> None:
    """Rule M-12: the tables are dropped only while empty; sessions, operators and grants are evidence."""
    if context.get_x_argument(as_dictionary=True).get("allow_data_loss") == revision:
        return
    columns = ", ".join(f"(SELECT count(*) FROM {table}) AS {table}" for table in TABLES)  # noqa: S608  # fixed names
    counts = op.get_bind().execute(text(f"SELECT {columns}")).one()
    found = {name: value for name, value in counts._mapping.items() if value}
    if found:
        raise RuntimeError(
            f"p002 downgrade refused: rows exist {found}. Operators, sessions and access grants are evidence "
            "(data LLD 4.1 rule M-12); with an approved change record run again with -x allow_data_loss=p002."
        )


def downgrade() -> None:
    schema, _ = _target()
    _refuse_data_loss()
    op.execute("SET LOCAL lock_timeout = '3s'")
    for signature in FUNCTIONS:
        op.execute(f"DROP FUNCTION {schema}.{signature}")
    for table in TABLES:
        op.execute(f"DROP TABLE {table}")
    op.execute(f"DROP FUNCTION {schema}.current_tenant_id()")
