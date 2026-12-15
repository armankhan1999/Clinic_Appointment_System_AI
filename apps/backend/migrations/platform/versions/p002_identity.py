"""Staff and operator identity: sessions, sign-in state, identity index, operators (P3-S01-T02; data LLD
2.5, 3.2, 3.3; controls CTL-09 and CTL-14).

Platform history, shared cluster only. Every table is new and born final (rule M-11). Two existing tables
are touched: tenants, which new foreign keys reference, and platform_audit_log, which gains the nullable
before_image and after_image columns (a catalog-only change); lock_timeout bounds the wait (rule M-3).

- T6 (enabled, not forced): staff_sessions and staff_identity_index are read before a tenant is known.
  Runtime roles get no table privilege, only the SECURITY DEFINER functions resolve_staff_session,
  create_staff_session, revoke_staff_session and staff_tenants_for_sub. Operators may read, revoke and
  delete staff sessions and identity links but never write a token hash or a link, so no operator can
  sign in as a staff member (CTL-14). oidc_login_states is owner-only: no policy, no grant; the sign-in
  callback consumes a state through consume_oidc_login_state.
- Forced, ops_all for the ops role and the owner: operators, operator_sessions, operator_access_grants,
  idp_connections, idp_connection_domains and role_templates. operator_access_grants, idp_connections and
  idp_connection_domains add template T2 tenant_read (idp_connections column by column, never the client
  secret); role_templates adds template T3 runtime_read.
- Operators sign in through Cognito later or, while Phase 2 runs locally, with a password plus email OTP
  (D-69): each row has a Cognito subject, an argon2id password hash, or both. No runtime role reads the
  hash, opens an operator session or changes an operator: a role that could do so and also decide requests
  could approve its own as a second operator. P3-S08-T03 adds a separate sign-in role for that (D-71).
- An operator acts only through SECURITY DEFINER functions given the SHA-256 of the operator's session
  token. operator_for_session() resolves it to the operator of a live session (not revoked, within its
  absolute and idle limits, MFA proven, the operator active) or refuses with one fixed message, and sets
  slotsense.acting_operator_id for the rest of the transaction. The guards and audit_row_change() honour
  that setting only for writes made as the table owner, which no runtime role is. No runtime role reads
  operator_sessions.token_hash; the ops API resolves and touches a session with resolve_operator_session().
- An access grant is requested by the operator of the session (request_operator_access), approved or
  rejected by another (segregation of duties), revoked by any, and its terms freeze once it leaves requested
  (guard_operator_access_grant). The ops role itself only starts and expires a grant. The tenant's approval
  is recorded only by record_tenant_access_approval, for the staff user of a live session in the caller's
  tenant.
- audit_row_change() writes a platform_audit_log row, with before and after values of the listed columns
  and never free text, for every change of an access grant; p003 and p004 attach it to their tables too.
- Session tokens, sign-in state, nonces and browser bindings are stored as SHA-256 digests only (32 bytes,
  checked); the PKCE verifier and IdP client secrets are stored encrypted by the application (data LLD 5.5).
- The T2 policies call platform.current_tenant_id(), created here: an invoker function that returns the
  tenant schema's current_tenant_id() (data LLD 2.4). PL/pgSQL resolves that call when it runs, so this
  revision deploys before tenant revision 0004 creates the helper (deploy order, data LLD 4.9), and the
  policy fails closed with 42501 while no tenant context is set.
- The definer functions check every argument before they write, with fixed messages, so a CHECK violation
  never quotes a stored row in an error.
- Every function searches pg_catalog, then pg_temp last. With an empty search_path PostgreSQL still
  searches the caller's temporary schema first for relations and types (VULN-0003). The guard and audit
  triggers need it too: they run as the owner inside a definer function. p001 is already applied, so
  this revision alters its four definer lookups, and the downgrade sets them back.

Downgrade drops the tables only while they are empty, and the audit images only while none is set
(rule M-12), unless run with -x allow_data_loss=p002.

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
    "idp_connection_domains",
    "role_templates",
)
TENANT_READ_TABLES = ("operator_access_grants", "idp_connections", "idp_connection_domains")
RUNTIME_READ_TABLES = ("role_templates",)
# p001's definer lookups, whose search_path this revision changes.
P001_LOOKUPS = (
    "resolve_channel_route(text, text)",
    "resolve_tenant_domain(text)",
    "tenant_runtime_config(uuid)",
    "list_active_tenants()",
)
# Dropped in this order: children before the tables they reference.
TABLES = (
    "operator_access_grants", "operator_sessions", "operators", "oidc_login_states", "staff_sessions",
    "staff_identity_index", "idp_connection_domains", "idp_connections", "role_templates",
)  # fmt: skip
# Column grants. The app role reads an identity provider without its client secret. The ops role reads an
# operator session without its token hash and only starts and expires an access grant; requests and
# decisions go through the operator functions.
IDP_TENANT_COLUMNS = (
    "id, tenant_id, protocol, cognito_provider_name, display_name, issuer, client_id, saml_metadata_url, "
    "status, created_at, updated_at, version"
)
OPERATOR_READ_COLUMNS = (
    "id, cognito_sub, email, display_name, role, status, last_login_at, created_at, updated_at, version"
)
OPERATOR_SESSION_READ_COLUMNS = (
    "id, operator_id, created_at, expires_at, idle_expires_at, last_seen_at, mfa_at, created_ip, user_agent, "
    "revoked_at"
)
# Audited values of an access grant: identifiers, states and times, never the free-text reasons.
GRANT_AUDIT_COLUMNS = (
    "'operator_access_grant', 'id', 'tenant_id', 'operator_id', 'ticket_ref', 'support_ticket_id', 'scope', "
    "'status', 'approved_by_operator_id', 'approved_at', 'tenant_approval_required', 'tenant_approved_by', "
    "'tenant_approved_at', 'starts_at', 'expires_at', 'revoked_at', 'revoked_by', 'version'"
)
TRIGGERS = (
    "CREATE TRIGGER operator_access_grants_guard BEFORE INSERT OR UPDATE OR DELETE ON operator_access_grants "
    "FOR EACH ROW EXECUTE FUNCTION guard_operator_access_grant()",
    "CREATE TRIGGER operator_access_grants_audit AFTER INSERT OR UPDATE OR DELETE ON operator_access_grants "
    f"FOR EACH ROW EXECUTE FUNCTION audit_row_change({GRANT_AUDIT_COLUMNS})",
    "CREATE TRIGGER operator_sessions_guard BEFORE INSERT OR UPDATE ON operator_sessions "
    "FOR EACH ROW EXECUTE FUNCTION guard_operator_session()",
    "CREATE TRIGGER staff_sessions_guard BEFORE UPDATE ON staff_sessions "
    "FOR EACH ROW EXECUTE FUNCTION guard_staff_session()",
    "CREATE TRIGGER staff_identity_index_guard BEFORE UPDATE ON staff_identity_index "
    "FOR EACH ROW EXECUTE FUNCTION guard_identity_link()",
)
_IDENTIFIER = re.compile(r"[a-z_][a-z0-9_]{0,62}")
# A permission code is dot-separated lower-case words, for example appointments.book (data LLD 3.2).
_PERMISSION = "[a-z][a-z0-9_]*([.][a-z][a-z0-9_]*)+"

TABLE_DDL = (
    """
CREATE TABLE operators (
    id uuid NOT NULL DEFAULT gen_random_uuid(),
    cognito_sub text,
    password_hash text,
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
    -- Cognito later, a local password plus email OTP while Phase 2 runs locally (D-69); at least one.
    CONSTRAINT ck_operators_credential CHECK (cognito_sub IS NOT NULL OR password_hash IS NOT NULL),
    -- argon2id in the PHC string format of argon2-cffi, as Phase 1 staff passwords
    -- (services/staff_auth.py).
    CONSTRAINT ck_operators_password_hash CHECK (
        char_length(password_hash) <= 255
        AND password_hash ~ ('^[$]argon2id[$]v=19[$]m=[0-9]{1,7},t=[0-9]{1,3},p=[0-9]{1,3}'
                             || '[$][A-Za-z0-9+/]{11,64}[$][A-Za-z0-9+/]{22,128}$')
    ),
    CONSTRAINT ck_operators_role CHECK (role IN ('support', 'engineer', 'billing', 'compliance', 'admin')),
    CONSTRAINT ck_operators_status CHECK (status IN ('active', 'disabled')),
    CONSTRAINT ck_operators_text CHECK (
        (cognito_sub IS NULL OR char_length(cognito_sub) BETWEEN 1 AND 128)
        AND char_length(email) BETWEEN 3 AND 254 AND position('@' IN email) > 1
        AND char_length(display_name) BETWEEN 1 AND 120
    ),
    CONSTRAINT ck_operators_version CHECK (version >= 1)
)""",
    "CREATE UNIQUE INDEX ux_operators_email ON operators (lower(email))",
    # The 8-hour absolute limit of the operations console (frontend LLD 13.6, Proposed) holds whatever the ops
    # API passes; guard_operator_session pins created_at, so the limit cannot be moved.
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
        expires_at > created_at AND expires_at <= created_at + interval '8 hours'
        AND idle_expires_at > created_at AND idle_expires_at <= expires_at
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
    approved_at timestamptz,
    tenant_approval_required boolean NOT NULL DEFAULT false,
    tenant_approved_by uuid,
    tenant_approved_at timestamptz,
    starts_at timestamptz,
    expires_at timestamptz,
    revoked_at timestamptz,
    revoked_by uuid,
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
    -- An approved or active grant has its approver and a bounded window.
    CONSTRAINT ck_operator_access_grants_active CHECK (
        status NOT IN ('approved', 'active') OR (
            approved_by_operator_id IS NOT NULL AND approved_at IS NOT NULL
            AND starts_at IS NOT NULL AND expires_at IS NOT NULL
        )
    ),
    -- Write scope always needs the tenant's approval (P3-S08-AC5).
    CONSTRAINT ck_operator_access_grants_tenant CHECK (
        status <> 'active' OR tenant_approved_by IS NOT NULL
        OR (scope = 'read_only' AND NOT tenant_approval_required)
    ),
    CONSTRAINT ck_operator_access_grants_tenant_approval CHECK (
        (tenant_approved_by IS NULL) = (tenant_approved_at IS NULL)
    ),
    CONSTRAINT ck_operator_access_grants_revoked CHECK (
        (status = 'revoked') = (revoked_at IS NOT NULL) AND (revoked_at IS NULL) = (revoked_by IS NULL)
    ),
    CONSTRAINT ck_operator_access_grants_version CHECK (version >= 1),
    CONSTRAINT fk_operator_access_grants_tenant_id FOREIGN KEY (tenant_id)
        REFERENCES tenants (id) ON DELETE RESTRICT,
    CONSTRAINT fk_operator_access_grants_operator_id FOREIGN KEY (operator_id)
        REFERENCES operators (id) ON DELETE RESTRICT,
    CONSTRAINT fk_operator_access_grants_approved_by_operator_id FOREIGN KEY (approved_by_operator_id)
        REFERENCES operators (id) ON DELETE RESTRICT,
    CONSTRAINT fk_operator_access_grants_revoked_by FOREIGN KEY (revoked_by)
        REFERENCES operators (id) ON DELETE RESTRICT
)""",
    "CREATE INDEX ix_operator_access_grants_tenant_id_status ON operator_access_grants (tenant_id, status)",
    "CREATE INDEX ix_operator_access_grants_operator_id ON operator_access_grants (operator_id)",
    "CREATE INDEX ix_operator_access_grants_approved_by_operator_id ON operator_access_grants "
    "(approved_by_operator_id) WHERE approved_by_operator_id IS NOT NULL",
    "CREATE INDEX ix_operator_access_grants_revoked_by ON operator_access_grants (revoked_by) "
    "WHERE revoked_by IS NOT NULL",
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
    status text NOT NULL DEFAULT 'draft',
    created_at timestamptz NOT NULL DEFAULT now(),
    updated_at timestamptz NOT NULL DEFAULT now(),
    version integer NOT NULL DEFAULT 1,
    CONSTRAINT pk_idp_connections PRIMARY KEY (id),
    CONSTRAINT uq_idp_connections_cognito_provider_name UNIQUE (cognito_provider_name),
    -- The target of idp_connection_domains' foreign key, which keeps a domain in its connection's tenant.
    CONSTRAINT uq_idp_connections_id_tenant_id UNIQUE (id, tenant_id),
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
    CONSTRAINT ck_idp_connections_version CHECK (version >= 1),
    CONSTRAINT fk_idp_connections_tenant_id FOREIGN KEY (tenant_id) REFERENCES tenants (id) ON DELETE RESTRICT
)""",
    "CREATE INDEX ix_idp_connections_tenant_id ON idp_connections (tenant_id)",
    # Home-realm discovery: one email domain leads to one connection, in that connection's tenant. Proving
    # that the tenant controls the domain (a DNS record) is the ops API's work before it inserts the row.
    """
CREATE TABLE idp_connection_domains (
    id uuid NOT NULL DEFAULT gen_random_uuid(),
    connection_id uuid NOT NULL,
    tenant_id uuid NOT NULL,
    domain text NOT NULL,
    created_at timestamptz NOT NULL DEFAULT now(),
    CONSTRAINT pk_idp_connection_domains PRIMARY KEY (id),
    CONSTRAINT uq_idp_connection_domains_domain UNIQUE (domain),
    -- A lower-case host name: labels of letters, digits and inner hyphens, ending in a letter-led label.
    CONSTRAINT ck_idp_connection_domains_domain CHECK (
        char_length(domain) BETWEEN 3 AND 253
        AND domain ~ '^([a-z0-9]([a-z0-9-]{0,61}[a-z0-9])?[.])+[a-z]([a-z0-9-]{0,61}[a-z0-9])?$'
    ),
    CONSTRAINT fk_idp_connection_domains_connection FOREIGN KEY (connection_id, tenant_id)
        REFERENCES idp_connections (id, tenant_id) ON DELETE CASCADE,
    CONSTRAINT fk_idp_connection_domains_tenant_id FOREIGN KEY (tenant_id)
        REFERENCES tenants (id) ON DELETE RESTRICT
)""",
    "CREATE INDEX ix_idp_connection_domains_connection ON idp_connection_domains (connection_id, tenant_id)",
    "CREATE INDEX ix_idp_connection_domains_tenant_id ON idp_connection_domains (tenant_id)",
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
    # auth_method: Cognito (direct or federated) later; while Phase 2 runs locally, a password plus email OTP
    # (password_otp, D-69); password_legacy is a Phase 1 password, for the Phase 1 tenant only.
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
        auth_method IN ('cognito', 'cognito_federated', 'password_otp', 'password_legacy')
    ),
    CONSTRAINT ck_staff_sessions_cognito_sub CHECK (
        (auth_method IN ('cognito', 'cognito_federated')) = (cognito_sub IS NOT NULL)
        AND char_length(cognito_sub) BETWEEN 1 AND 128
    ),
    CONSTRAINT ck_staff_sessions_mfa CHECK (auth_method <> 'password_otp' OR mfa_at IS NOT NULL),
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
    # tenant_id has no foreign key (data LLD 3.2): the row is deleted an hour after it expires. bind_hash is
    # the SHA-256 of the __Host-oidc_bind cookie, so only the browser that started the sign-in ends it
    # (TH-101).
    """
CREATE TABLE oidc_login_states (
    id uuid NOT NULL DEFAULT gen_random_uuid(),
    tenant_id uuid,
    client text NOT NULL,
    state_hash bytea NOT NULL,
    nonce_hash bytea NOT NULL,
    bind_hash bytea NOT NULL,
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
        octet_length(state_hash) = 32 AND octet_length(nonce_hash) = 32 AND octet_length(bind_hash) = 32
    ),
    CONSTRAINT ck_oidc_login_states_pkce_verifier_ct CHECK (
        octet_length(pkce_verifier_ct) BETWEEN 1 AND 1024
    ),
    -- A path on our own host only: no scheme, no '//' anywhere, no backslash raw or encoded (%5c), no encoded
    -- slash (%2f), no dot segment raw or encoded (%2e), no space or control character.
    CONSTRAINT ck_oidc_login_states_redirect_path CHECK (
        char_length(redirect_path) <= 2048 AND redirect_path ~ '^/([^/]|$)'
        AND position('//' IN redirect_path) = 0 AND position(chr(92) IN redirect_path) = 0
        AND redirect_path !~ '[[:space:][:cntrl:]]' AND redirect_path !~* '%(2f|5c)'
        AND redirect_path !~* '(^|/)([.]|%2e){1,2}([/?#]|$)'
    ),
    CONSTRAINT ck_oidc_login_states_expires_at CHECK (
        expires_at > created_at AND expires_at <= created_at + interval '10 minutes'
    ),
    CONSTRAINT ck_oidc_login_states_consumed_at CHECK (
        consumed_at IS NULL OR (consumed_at >= created_at AND consumed_at <= expires_at)
    )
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

# Before and after values of audited rows (data LLD 3.2): the listed columns as JSON, never free text.
AUDIT_IMAGE_COLUMNS = "ADD COLUMN before_image jsonb, ADD COLUMN after_image jsonb"

# The T2 policies' tenant (data LLD 2.4): an invoker function, so the caller's context decides. {t} is the
# tenant schema of the same schema set.
TENANT_HELPER = """
CREATE FUNCTION {s}.current_tenant_id() RETURNS uuid
    LANGUAGE plpgsql STABLE PARALLEL SAFE SET search_path = pg_catalog, pg_temp
AS $$
BEGIN
    RETURN {t}.current_tenant_id();
END
$$"""

# Trigger functions run as the role whose statement fires them (the ops role, or the owner inside a definer
# function), like p001's reject_append_only_change. {s} is the platform schema.
TRIGGER_FUNCTIONS = {
    "guard_operator_access_grant()": """
CREATE FUNCTION {s}.guard_operator_access_grant() RETURNS trigger
    LANGUAGE plpgsql SET search_path = pg_catalog, pg_temp
AS $$
DECLARE
    v_owner boolean := current_user = (SELECT pg_catalog.pg_get_userbyid(c.relowner)
                                         FROM pg_catalog.pg_class c WHERE c.oid = TG_RELID);
    -- The operator of the session an operator function resolved (operator_for_session). Honoured only for
    -- the owner: only the owner's definer functions set it after checking a session.
    v_actor uuid;
BEGIN
    IF v_owner THEN
        v_actor := NULLIF(current_setting('slotsense.acting_operator_id', true), '')::uuid;
    END IF;
    IF TG_OP = 'DELETE' THEN
        IF OLD.status IN ('approved', 'active') THEN
            RAISE EXCEPTION USING ERRCODE = '42501', MESSAGE = 'a live access grant is revoked, not deleted';
        END IF;
        RETURN OLD;
    END IF;
    IF TG_OP = 'INSERT' THEN
        IF NEW.status <> 'requested' OR NEW.approved_by_operator_id IS NOT NULL OR NEW.approved_at IS NOT NULL
           OR NEW.tenant_approved_by IS NOT NULL OR NEW.tenant_approved_at IS NOT NULL
           OR NEW.revoked_at IS NOT NULL OR NEW.revoked_by IS NOT NULL OR NEW.revoke_reason IS NOT NULL THEN
            RAISE EXCEPTION USING ERRCODE = '42501', MESSAGE = 'an access grant starts as a request';
        END IF;
        -- P3-S08-AC2: the operator who needs the access asks for it.
        IF NEW.operator_id IS DISTINCT FROM v_actor THEN
            RAISE EXCEPTION USING ERRCODE = '42501', MESSAGE = 'operators request access for themselves';
        END IF;
        NEW.created_at := now();
        NEW.updated_at := now();
        NEW.version := 1;
        RETURN NEW;
    END IF;
    IF OLD.status IN ('rejected', 'expired', 'revoked') THEN
        RAISE EXCEPTION USING ERRCODE = '42501', MESSAGE = 'a closed access grant cannot change';
    END IF;
    IF NEW.id IS DISTINCT FROM OLD.id OR NEW.tenant_id IS DISTINCT FROM OLD.tenant_id
       OR NEW.operator_id IS DISTINCT FROM OLD.operator_id
       OR NEW.created_at IS DISTINCT FROM OLD.created_at THEN
        RAISE EXCEPTION USING ERRCODE = '42501', MESSAGE = 'an access grant keeps its tenant and operator';
    END IF;
    IF OLD.status <> 'requested' AND (
        NEW.reason IS DISTINCT FROM OLD.reason OR NEW.ticket_ref IS DISTINCT FROM OLD.ticket_ref
        OR NEW.support_ticket_id IS DISTINCT FROM OLD.support_ticket_id
        OR NEW.scope IS DISTINCT FROM OLD.scope
        OR NEW.tenant_approval_required IS DISTINCT FROM OLD.tenant_approval_required
        OR NEW.starts_at IS DISTINCT FROM OLD.starts_at OR NEW.expires_at IS DISTINCT FROM OLD.expires_at
    ) THEN
        RAISE EXCEPTION USING ERRCODE = '42501', MESSAGE = 'the terms of an access grant freeze once decided';
    END IF;
    IF NEW.status IS DISTINCT FROM OLD.status AND NOT (
        (OLD.status = 'requested' AND NEW.status IN ('approved', 'rejected', 'revoked'))
        OR (OLD.status = 'approved' AND NEW.status IN ('active', 'expired', 'revoked'))
        OR (OLD.status = 'active' AND NEW.status IN ('expired', 'revoked'))
    ) THEN
        RAISE EXCEPTION USING ERRCODE = '42501', MESSAGE = 'an access grant moves forward only';
    END IF;
    -- A runtime role only starts and expires a grant; every decision comes through an operator function.
    IF NOT v_owner AND (NEW.status IS NOT DISTINCT FROM OLD.status OR NEW.status NOT IN ('active', 'expired'))
    THEN
        RAISE EXCEPTION USING ERRCODE = '42501',
            MESSAGE = 'access grants are decided through the operator functions';
    END IF;
    -- Who approved or revoked comes from the operator's session, and when from the clock, never the caller.
    IF OLD.status = 'requested' AND NEW.status = 'approved' THEN
        IF v_actor IS NULL THEN
            RAISE EXCEPTION USING ERRCODE = '42501',
                MESSAGE = 'a decision needs the operator of a live session';
        END IF;
        NEW.approved_by_operator_id := v_actor;
        IF NEW.approved_by_operator_id = OLD.operator_id THEN
            RAISE EXCEPTION USING ERRCODE = '42501', MESSAGE = 'segregation_of_duties';
        END IF;
        NEW.approved_at := now();
    ELSIF NEW.approved_by_operator_id IS DISTINCT FROM OLD.approved_by_operator_id
          OR NEW.approved_at IS DISTINCT FROM OLD.approved_at THEN
        RAISE EXCEPTION USING ERRCODE = '42501',
            MESSAGE = 'an approval is recorded when the grant is approved';
    END IF;
    IF NEW.status = 'revoked' THEN
        IF v_actor IS NULL THEN
            RAISE EXCEPTION USING ERRCODE = '42501',
                MESSAGE = 'a decision needs the operator of a live session';
        END IF;
        NEW.revoked_by := v_actor;
        NEW.revoked_at := now();
    ELSIF NEW.revoked_by IS DISTINCT FROM OLD.revoked_by
          OR NEW.revoked_at IS DISTINCT FROM OLD.revoked_at THEN
        RAISE EXCEPTION USING ERRCODE = '42501',
            MESSAGE = 'a revocation is recorded when the grant is revoked';
    END IF;
    IF OLD.tenant_approved_by IS NOT NULL AND (
        NEW.tenant_approved_by IS DISTINCT FROM OLD.tenant_approved_by
        OR NEW.tenant_approved_at IS DISTINCT FROM OLD.tenant_approved_at
    ) THEN
        RAISE EXCEPTION USING ERRCODE = '42501', MESSAGE = 'the tenant approval is recorded once';
    END IF;
    IF NEW.status = 'active' AND OLD.status <> 'active' AND NEW.expires_at <= now() THEN
        RAISE EXCEPTION USING ERRCODE = '42501', MESSAGE = 'an access grant past its end time cannot start';
    END IF;
    IF NEW.status = 'expired' AND NEW.expires_at > now() THEN
        RAISE EXCEPTION USING ERRCODE = '42501', MESSAGE = 'an access grant expires at its end time';
    END IF;
    NEW.updated_at := now();
    NEW.version := OLD.version + 1;
    RETURN NEW;
END
$$""",
    "guard_operator_session()": """
CREATE FUNCTION {s}.guard_operator_session() RETURNS trigger
    LANGUAGE plpgsql SET search_path = pg_catalog, pg_temp
AS $$
BEGIN
    IF TG_OP = 'INSERT' THEN
        NEW.created_at := now();
        RETURN NEW;
    END IF;
    IF NEW.created_at IS DISTINCT FROM OLD.created_at THEN
        RAISE EXCEPTION USING ERRCODE = '42501', MESSAGE = 'a session keeps its creation time';
    END IF;
    IF OLD.revoked_at IS NOT NULL AND NEW.revoked_at IS DISTINCT FROM OLD.revoked_at THEN
        RAISE EXCEPTION USING ERRCODE = '42501', MESSAGE = 'a revoked session stays revoked';
    END IF;
    RETURN NEW;
END
$$""",
    "guard_staff_session()": """
CREATE FUNCTION {s}.guard_staff_session() RETURNS trigger
    LANGUAGE plpgsql SET search_path = pg_catalog, pg_temp
AS $$
BEGIN
    IF OLD.revoked_at IS NOT NULL AND (
        NEW.revoked_at IS DISTINCT FROM OLD.revoked_at OR NEW.revoke_reason IS DISTINCT FROM OLD.revoke_reason
    ) THEN
        RAISE EXCEPTION USING ERRCODE = '42501', MESSAGE = 'a revoked session stays revoked';
    END IF;
    RETURN NEW;
END
$$""",
    "guard_identity_link()": """
CREATE FUNCTION {s}.guard_identity_link() RETURNS trigger
    LANGUAGE plpgsql SET search_path = pg_catalog, pg_temp
AS $$
BEGIN
    IF OLD.status = 'disabled' AND NEW.status IS DISTINCT FROM 'disabled' THEN
        RAISE EXCEPTION USING ERRCODE = '42501', MESSAGE = 'a disabled identity link stays disabled';
    END IF;
    RETURN NEW;
END
$$""",
    # TG_ARGV[0] is the audit target type, the rest the columns whose values are recorded. The actor is the
    # operator whose session an operator function resolved, for a write made as the table owner; otherwise
    # the system, with the database role that acted.
    "audit_row_change()": """
CREATE FUNCTION {s}.audit_row_change() RETURNS trigger
    LANGUAGE plpgsql SET search_path = pg_catalog, pg_temp
AS $$
DECLARE
    v_columns text[] := TG_ARGV[1:TG_NARGS - 1];
    v_operator text;
    v_is_operator boolean;
    v_row jsonb;
    v_before jsonb;
    v_after jsonb;
BEGIN
    IF current_user = (SELECT pg_catalog.pg_get_userbyid(c.relowner)
                         FROM pg_catalog.pg_class c WHERE c.oid = TG_RELID) THEN
        v_operator := NULLIF(current_setting('slotsense.acting_operator_id', true), '');
    END IF;
    v_is_operator := coalesce(v_operator ~* '^[0-9a-f]{{8}}-([0-9a-f]{{4}}-){{3}}[0-9a-f]{{12}}$', false);
    IF TG_OP <> 'INSERT' THEN
        v_row := to_jsonb(OLD);
        SELECT jsonb_object_agg(e.key, e.value) INTO v_before
          FROM jsonb_each(v_row) e WHERE e.key = ANY (v_columns);
    END IF;
    IF TG_OP <> 'DELETE' THEN
        v_row := to_jsonb(NEW);
        SELECT jsonb_object_agg(e.key, e.value) INTO v_after
          FROM jsonb_each(v_row) e WHERE e.key = ANY (v_columns);
    END IF;
    INSERT INTO {s}.platform_audit_log (actor_type, actor_id, tenant_id, action, target_type, target_id,
                                        before_hash, after_hash, before_image, after_image, result)
    VALUES (CASE WHEN v_is_operator THEN 'operator' ELSE 'system' END,
            CASE WHEN v_is_operator THEN lower(v_operator) ELSE session_user::text END,
            (v_row ->> 'tenant_id')::uuid, TG_TABLE_NAME || '.' || lower(TG_OP), TG_ARGV[0], v_row ->> 'id',
            sha256(convert_to(v_before::text, 'UTF8')), sha256(convert_to(v_after::text, 'UTF8')),
            v_before, v_after, 'ok');
    RETURN NULL;
END
$$""",
}

# Template T6 (data LLD 2.5, 3.3), each with the runtime roles that execute it. {s} is the platform schema.
# Column references carry a table alias because the RETURNS TABLE columns are variables inside a PL/pgSQL
# body.
FUNCTIONS = {
    # Internal: run by the definer functions below, which the owner also owns; no runtime role executes it.
    "operator_for_session(bytea)": (
        (),
        """
CREATE FUNCTION {s}.operator_for_session(p_session_token_hash bytea) RETURNS uuid
    LANGUAGE plpgsql VOLATILE SECURITY DEFINER SET search_path = pg_catalog, pg_temp
AS $$
DECLARE
    v_operator uuid;
BEGIN
    -- A live session: not revoked, within its absolute and idle limits, MFA proven, its operator active.
    -- FOR SHARE holds back a revocation or a disabling until the action commits.
    SELECT o.id INTO v_operator
      FROM {s}.operator_sessions s
      JOIN {s}.operators o ON o.id = s.operator_id
     WHERE s.token_hash = p_session_token_hash AND s.revoked_at IS NULL AND s.expires_at > now()
       AND s.idle_expires_at > now() AND s.mfa_at <= now() AND o.status = 'active'
       FOR SHARE;
    -- One answer for a missing, malformed, unknown, expired, idle, revoked or MFA-less session and for a
    -- disabled operator, so the error says nothing about which hashes exist.
    IF v_operator IS NULL THEN
        RAISE EXCEPTION USING ERRCODE = '42501', MESSAGE = 'no live operator session';
    END IF;
    -- For the guards and audit_row_change(), which honour it only for writes made as the table owner.
    PERFORM pg_catalog.set_config('slotsense.acting_operator_id', v_operator::text, true);
    RETURN v_operator;
END
$$""",
    ),
    "resolve_operator_session(bytea, interval)": (
        ("ops",),
        """
CREATE FUNCTION {s}.resolve_operator_session(p_token_hash bytea, p_idle_timeout interval)
RETURNS TABLE (session_id uuid, operator_id uuid, expires_at timestamptz)
    LANGUAGE plpgsql VOLATILE SECURITY DEFINER SET search_path = pg_catalog, pg_temp
AS $$
BEGIN
    -- Frontend LLD 13.6 (Proposed): at most 15 minutes idle, whatever the caller passes.
    IF p_idle_timeout IS NULL OR p_idle_timeout <= interval '0' OR p_idle_timeout > interval '15 minutes' THEN
        RAISE EXCEPTION USING ERRCODE = '22023',
            MESSAGE = 'idle timeout must be over 0 and at most 15 minutes';
    END IF;
    -- A live session, as operator_for_session() defines it, counts as active: its idle limit moves on, never
    -- past its absolute limit. Any other hash returns no row.
    RETURN QUERY
        WITH touched AS (
            UPDATE {s}.operator_sessions s
               SET last_seen_at = now(), idle_expires_at = least(now() + p_idle_timeout, s.expires_at)
              FROM {s}.operators o
             WHERE s.token_hash = p_token_hash AND o.id = s.operator_id AND o.status = 'active'
               AND s.revoked_at IS NULL AND s.expires_at > now() AND s.idle_expires_at > now()
               AND s.mfa_at <= now()
            RETURNING s.id, s.operator_id, s.expires_at
        )
        SELECT t.id, t.operator_id, t.expires_at FROM touched t;
END
$$""",
    ),
    "request_operator_access(bytea, uuid, text, text, uuid, text, boolean)": (
        ("ops",),
        """
CREATE FUNCTION {s}.request_operator_access(
    p_session_token_hash bytea, p_tenant_id uuid, p_reason text, p_ticket_ref text, p_support_ticket_id uuid,
    p_scope text, p_tenant_approval_required boolean)
RETURNS uuid
    LANGUAGE plpgsql VOLATILE SECURITY DEFINER SET search_path = pg_catalog, pg_temp
AS $$
DECLARE
    -- P3-S08-AC2: the operator who needs the access asks for it.
    v_operator uuid := {s}.operator_for_session(p_session_token_hash);
    v_id uuid := gen_random_uuid();
BEGIN
    IF p_tenant_id IS NULL OR p_reason IS NULL OR char_length(p_reason) NOT BETWEEN 20 AND 500
       OR p_ticket_ref IS NULL OR char_length(p_ticket_ref) NOT BETWEEN 1 AND 64
       OR p_scope IS NULL OR p_scope NOT IN ('read_only', 'support_write')
       OR p_tenant_approval_required IS NULL THEN
        RAISE EXCEPTION USING ERRCODE = '22023',
            MESSAGE = 'a tenant, a reason of 20 to 500 characters, a ticket and a scope are required';
    END IF;
    IF NOT EXISTS (SELECT 1 FROM {s}.tenants t WHERE t.id = p_tenant_id) THEN
        RAISE EXCEPTION USING ERRCODE = '22023', MESSAGE = 'unknown tenant';
    END IF;
    INSERT INTO {s}.operator_access_grants (id, tenant_id, operator_id, reason, ticket_ref, support_ticket_id,
                                            scope, tenant_approval_required)
    VALUES (v_id, p_tenant_id, v_operator, p_reason, p_ticket_ref, p_support_ticket_id, p_scope,
            p_tenant_approval_required);
    RETURN v_id;
END
$$""",
    ),
    "approve_operator_access(bytea, uuid, interval)": (
        ("ops",),
        """
CREATE FUNCTION {s}.approve_operator_access(p_session_token_hash bytea, p_grant_id uuid, p_window interval)
RETURNS uuid
    LANGUAGE plpgsql VOLATILE SECURITY DEFINER SET search_path = pg_catalog, pg_temp
AS $$
DECLARE
    v_operator uuid := {s}.operator_for_session(p_session_token_hash);
    v_requested_by uuid;
BEGIN
    -- P3-S08: at most 2 hours, counted from the approval.
    IF p_grant_id IS NULL OR p_window IS NULL OR p_window <= interval '0'
       OR p_window > interval '2 hours' THEN
        RAISE EXCEPTION USING ERRCODE = '22023',
            MESSAGE = 'an access grant and a window over 0 and up to 2 hours are required';
    END IF;
    SELECT g.operator_id INTO v_requested_by
      FROM {s}.operator_access_grants g
     WHERE g.id = p_grant_id AND g.status = 'requested'
       FOR UPDATE;
    IF NOT FOUND THEN
        RETURN NULL;
    END IF;
    IF v_requested_by = v_operator THEN
        RAISE EXCEPTION USING ERRCODE = '42501', MESSAGE = 'segregation_of_duties';
    END IF;
    UPDATE {s}.operator_access_grants g
       SET status = 'approved', approved_by_operator_id = v_operator, starts_at = now(),
           expires_at = now() + p_window
     WHERE g.id = p_grant_id;
    RETURN p_grant_id;
END
$$""",
    ),
    "reject_operator_access(bytea, uuid)": (
        ("ops",),
        """
CREATE FUNCTION {s}.reject_operator_access(p_session_token_hash bytea, p_grant_id uuid)
RETURNS uuid
    LANGUAGE plpgsql VOLATILE SECURITY DEFINER SET search_path = pg_catalog, pg_temp
AS $$
DECLARE
    v_operator uuid := {s}.operator_for_session(p_session_token_hash);
    v_requested_by uuid;
BEGIN
    IF p_grant_id IS NULL THEN
        RAISE EXCEPTION USING ERRCODE = '22023', MESSAGE = 'an access grant is required';
    END IF;
    SELECT g.operator_id INTO v_requested_by
      FROM {s}.operator_access_grants g
     WHERE g.id = p_grant_id AND g.status = 'requested'
       FOR UPDATE;
    IF NOT FOUND THEN
        RETURN NULL;
    END IF;
    -- A rejection is another operator's decision; the requester withdraws with revoke_operator_access.
    IF v_requested_by = v_operator THEN
        RAISE EXCEPTION USING ERRCODE = '42501', MESSAGE = 'segregation_of_duties';
    END IF;
    UPDATE {s}.operator_access_grants g SET status = 'rejected' WHERE g.id = p_grant_id;
    RETURN p_grant_id;
END
$$""",
    ),
    "revoke_operator_access(bytea, uuid, text)": (
        ("ops",),
        """
CREATE FUNCTION {s}.revoke_operator_access(p_session_token_hash bytea, p_grant_id uuid, p_reason text)
RETURNS uuid
    LANGUAGE plpgsql VOLATILE SECURITY DEFINER SET search_path = pg_catalog, pg_temp
AS $$
DECLARE
    v_operator uuid := {s}.operator_for_session(p_session_token_hash);
BEGIN
    IF p_grant_id IS NULL OR p_reason IS NULL OR char_length(p_reason) NOT BETWEEN 1 AND 500 THEN
        RAISE EXCEPTION USING ERRCODE = '22023',
            MESSAGE = 'an access grant and a reason of 1 to 500 characters are required';
    END IF;
    PERFORM 1
       FROM {s}.operator_access_grants g
      WHERE g.id = p_grant_id AND g.status IN ('requested', 'approved', 'active')
        FOR UPDATE;
    IF NOT FOUND THEN
        RETURN NULL;
    END IF;
    UPDATE {s}.operator_access_grants g
       SET status = 'revoked', revoked_by = v_operator, revoke_reason = p_reason
     WHERE g.id = p_grant_id;
    RETURN p_grant_id;
END
$$""",
    ),
    "resolve_staff_session(bytea, interval, interval)": (
        ("app",),
        """
CREATE FUNCTION {s}.resolve_staff_session(p_token_hash bytea, p_idle_timeout interval, p_touch_after interval)
RETURNS TABLE (session_id uuid, tenant_id uuid, staff_user_id uuid, auth_method text, mfa_at timestamptz,
               reauth_at timestamptz, active_branch_id uuid, created_at timestamptz, expires_at timestamptz,
               tenant_status text, db_cluster_id uuid)
    LANGUAGE plpgsql VOLATILE SECURITY DEFINER SET search_path = pg_catalog, pg_temp
AS $$
DECLARE
    v_id uuid;
    v_last_seen_at timestamptz;
BEGIN
    -- P3-S01-AC3: at most 60 minutes idle, whatever the caller passes.
    IF p_idle_timeout IS NULL OR p_idle_timeout <= interval '0' OR p_idle_timeout > interval '60 minutes' THEN
        RAISE EXCEPTION USING ERRCODE = '22023',
            MESSAGE = 'idle timeout must be over 0 and at most 60 minutes';
    END IF;
    IF p_touch_after IS NOT NULL AND (p_touch_after <= interval '0' OR p_touch_after >= p_idle_timeout) THEN
        RAISE EXCEPTION USING ERRCODE = '22023',
            MESSAGE = 'touch interval must be over 0 and under the idle timeout';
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
         WHERE s.id = v_id AND s.revoked_at IS NULL AND s.expires_at > now();
END
$$""",
    ),
    "create_staff_session(uuid, uuid, uuid, text, text, bytea, timestamptz, uuid, interval, inet, text)": (
        ("app",),
        """
CREATE FUNCTION {s}.create_staff_session(
    p_session_id uuid, p_tenant_id uuid, p_staff_user_id uuid, p_cognito_sub text, p_auth_method text,
    p_token_hash bytea, p_mfa_at timestamptz, p_active_branch_id uuid, p_absolute_timeout interval,
    p_created_ip inet, p_user_agent text)
RETURNS uuid
    LANGUAGE plpgsql VOLATILE SECURITY DEFINER SET search_path = pg_catalog, pg_temp
AS $$
DECLARE
    v_tenant_status text;
BEGIN
    IF p_session_id IS NULL OR p_tenant_id IS NULL OR p_staff_user_id IS NULL OR p_auth_method IS NULL
       OR p_token_hash IS NULL OR p_absolute_timeout IS NULL THEN
        RAISE EXCEPTION USING ERRCODE = '22023',
            MESSAGE = 'session, tenant, staff user, method, hash and timeout are required';
    END IF;
    IF p_auth_method NOT IN ('cognito', 'cognito_federated', 'password_otp', 'password_legacy') THEN
        RAISE EXCEPTION USING ERRCODE = '22023', MESSAGE = 'unknown sign-in method';
    END IF;
    IF octet_length(p_token_hash) <> 32 THEN
        RAISE EXCEPTION USING ERRCODE = '22023', MESSAGE = 'the token hash must be a SHA-256 digest';
    END IF;
    IF (p_auth_method IN ('cognito', 'cognito_federated')) <> (p_cognito_sub IS NOT NULL)
       OR char_length(p_cognito_sub) NOT BETWEEN 1 AND 128 THEN
        RAISE EXCEPTION USING ERRCODE = '22023',
            MESSAGE = 'a Cognito sign-in has a subject; a password sign-in has none';
    END IF;
    IF p_mfa_at > clock_timestamp() THEN
        RAISE EXCEPTION USING ERRCODE = '22023', MESSAGE = 'the second factor cannot be in the future';
    END IF;
    IF p_auth_method = 'password_otp' AND p_mfa_at IS NULL THEN
        RAISE EXCEPTION USING ERRCODE = '22023', MESSAGE = 'a password sign-in needs its email OTP time';
    END IF;
    IF p_absolute_timeout <= interval '0' OR p_absolute_timeout > interval '12 hours' THEN
        RAISE EXCEPTION USING ERRCODE = '22023',
            MESSAGE = 'absolute timeout must be over 0 and at most 12 hours';
    END IF;
    SELECT t.status INTO v_tenant_status FROM {s}.tenants t WHERE t.id = p_tenant_id;
    -- Staff also sign in while their tenant is onboarding (the chain admin accepts the DPA before activation,
    -- E05-S01), suspended (compliance features keep working) and offboarding (data export, both E05-S05).
    IF v_tenant_status IS NULL OR v_tenant_status = 'closed' THEN
        RAISE EXCEPTION USING ERRCODE = '42501', MESSAGE = 'the tenant is closed or unknown';
    END IF;
    -- A Phase 1 password signs in to the Phase 1 tenant (p001's tenant 1) only.
    IF p_auth_method = 'password_legacy' AND p_tenant_id <> '00000000-0000-7000-8000-000000000001' THEN
        RAISE EXCEPTION USING ERRCODE = '42501',
            MESSAGE = 'a Phase 1 password signs in to the Phase 1 tenant only';
    END IF;
    -- A Cognito sign-in opens a session only where that subject has an active staff account.
    IF p_auth_method IN ('cognito', 'cognito_federated') AND NOT EXISTS (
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
    ),
    "revoke_staff_session(uuid, uuid, text)": (
        ("app",),
        """
CREATE FUNCTION {s}.revoke_staff_session(p_staff_user_id uuid, p_session_id uuid, p_reason text)
RETURNS integer
    LANGUAGE plpgsql VOLATILE SECURITY DEFINER SET search_path = pg_catalog, pg_temp
AS $$
DECLARE
    -- The tenant comes from the caller's transaction context only; without one this raises 42501.
    v_tenant_id uuid := {s}.current_tenant_id();
    v_count integer;
BEGIN
    IF p_staff_user_id IS NULL OR p_reason IS NULL
       OR p_reason NOT IN ('logout', 'idle', 'admin', 'mfa_reset', 'offboarded', 'tenant_suspended') THEN
        RAISE EXCEPTION USING ERRCODE = '22023', MESSAGE = 'staff user and a known reason are required';
    END IF;
    UPDATE {s}.staff_sessions s SET revoked_at = now(), revoke_reason = p_reason
     WHERE s.tenant_id = v_tenant_id AND s.staff_user_id = p_staff_user_id AND s.revoked_at IS NULL
       AND (p_session_id IS NULL OR s.id = p_session_id);
    GET DIAGNOSTICS v_count = ROW_COUNT;
    RETURN v_count;
END
$$""",
    ),
    "staff_tenants_for_sub(text)": (
        ("app",),
        """
CREATE FUNCTION {s}.staff_tenants_for_sub(p_cognito_sub text)
RETURNS TABLE (tenant_id uuid, staff_user_id uuid, display_name text, tenant_status text, db_cluster_id uuid)
    LANGUAGE sql STABLE SECURITY DEFINER SET search_path = pg_catalog, pg_temp
AS $$
    SELECT i.tenant_id, i.staff_user_id, t.display_name, t.status, t.db_cluster_id
      FROM {s}.staff_identity_index i
      JOIN {s}.tenants t ON t.id = i.tenant_id
     WHERE i.cognito_sub = p_cognito_sub AND i.status = 'active'
     ORDER BY t.display_name, i.tenant_id
$$""",
    ),
    "consume_oidc_login_state(text, bytea, bytea)": (
        ("app", "ops"),
        """
CREATE FUNCTION {s}.consume_oidc_login_state(p_client text, p_state_hash bytea, p_bind_hash bytea)
RETURNS TABLE (tenant_id uuid, nonce_hash bytea, pkce_verifier_ct bytea, redirect_path text)
    LANGUAGE plpgsql VOLATILE SECURITY DEFINER SET search_path = pg_catalog, pg_temp
AS $$
BEGIN
    IF p_client IS NULL OR octet_length(p_state_hash) IS DISTINCT FROM 32
       OR octet_length(p_bind_hash) IS DISTINCT FROM 32 THEN
        RAISE EXCEPTION USING ERRCODE = '22023', MESSAGE = 'client, state hash and binding hash are required';
    END IF;
    -- Single use: the first callback consumes the state; a replay, another browser or a late callback
    -- finds nothing.
    RETURN QUERY
        WITH consumed AS (
            UPDATE {s}.oidc_login_states o SET consumed_at = now()
             WHERE o.state_hash = p_state_hash AND o.client = p_client AND o.bind_hash = p_bind_hash
               AND o.consumed_at IS NULL AND o.expires_at > now()
            RETURNING o.tenant_id, o.nonce_hash, o.pkce_verifier_ct, o.redirect_path
        )
        SELECT c.tenant_id, c.nonce_hash, c.pkce_verifier_ct, c.redirect_path FROM consumed c;
END
$$""",
    ),
    "record_tenant_access_approval(uuid, bytea)": (
        ("app",),
        """
CREATE FUNCTION {s}.record_tenant_access_approval(p_grant_id uuid, p_session_token_hash bytea)
RETURNS integer
    LANGUAGE plpgsql VOLATILE SECURITY DEFINER SET search_path = pg_catalog, pg_temp
AS $$
DECLARE
    -- The tenant comes from the caller's transaction context only; without one this raises 42501.
    v_tenant_id uuid := {s}.current_tenant_id();
    v_staff_user_id uuid;
    v_count integer;
BEGIN
    IF p_grant_id IS NULL OR octet_length(p_session_token_hash) IS DISTINCT FROM 32 THEN
        RAISE EXCEPTION USING ERRCODE = '22023', MESSAGE = 'grant and session token hash are required';
    END IF;
    -- A tenant's approval is no operator's act: a setting the caller made must not name one in the audit.
    PERFORM pg_catalog.set_config('slotsense.acting_operator_id', '', true);
    -- P3-S08-AC5: the approver is the staff user signed in to a live session of this tenant.
    SELECT s.staff_user_id INTO v_staff_user_id
      FROM {s}.staff_sessions s
     WHERE s.token_hash = p_session_token_hash AND s.tenant_id = v_tenant_id AND s.revoked_at IS NULL
       AND s.expires_at > now() AND s.last_seen_at > now() - interval '60 minutes';
    IF v_staff_user_id IS NULL THEN
        RAISE EXCEPTION USING ERRCODE = '42501', MESSAGE = 'no live staff session in this tenant';
    END IF;
    UPDATE {s}.operator_access_grants g SET tenant_approved_by = v_staff_user_id, tenant_approved_at = now()
     WHERE g.id = p_grant_id AND g.tenant_id = v_tenant_id AND g.status IN ('requested', 'approved')
       AND g.tenant_approved_by IS NULL;
    GET DIAGNOSTICS v_count = ROW_COUNT;
    RETURN v_count;
END
$$""",
    ),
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
    runtime = {"app": app, "ops": ops}
    # The new foreign keys lock tenants briefly; a busy table makes this fail fast, not queue (rule M-3).
    op.execute("SET LOCAL lock_timeout = '3s'")
    for statement in TABLE_DDL:
        op.execute(statement)
    op.execute(f"ALTER TABLE platform_audit_log {AUDIT_IMAGE_COLUMNS}")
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
    op.execute(f"GRANT SELECT ON operator_access_grants, idp_connection_domains TO {app}")
    op.execute(f"GRANT SELECT ({IDP_TENANT_COLUMNS}) ON idp_connections TO {app}")
    readers = f"{app}, {roles.gateway_role}, {roles.maintenance_role}"
    for table in RUNTIME_READ_TABLES:
        op.execute(f"CREATE POLICY runtime_read ON {table} FOR SELECT TO {readers} USING (true)")
        op.execute(f"GRANT SELECT ON {table} TO {readers}")

    # Read-only, without the password hash (D-71). Grants are kept as evidence (retention RC-AUDIT).
    op.execute(f"GRANT SELECT ({OPERATOR_READ_COLUMNS}) ON operators TO {ops}")
    op.execute(f"GRANT SELECT ON operator_access_grants TO {ops}")
    op.execute(f"GRANT UPDATE (status) ON operator_access_grants TO {ops}")
    # Never the token hash: a role that could read hashes could present another operator's session.
    op.execute(f"GRANT SELECT ({OPERATOR_SESSION_READ_COLUMNS}) ON operator_sessions TO {ops}")
    op.execute(f"GRANT DELETE ON operator_sessions TO {ops}")
    op.execute(f"GRANT UPDATE (revoked_at) ON operator_sessions TO {ops}")
    op.execute(f"GRANT SELECT, INSERT, UPDATE, DELETE ON idp_connections, role_templates TO {ops}")
    op.execute(f"GRANT SELECT, INSERT, DELETE ON idp_connection_domains TO {ops}")
    # No INSERT and no update of the hash or the link: an operator cannot sign in as a staff member.
    op.execute(f"GRANT SELECT, DELETE ON staff_sessions, staff_identity_index TO {ops}")
    op.execute(f"GRANT UPDATE (revoked_at, revoke_reason) ON staff_sessions TO {ops}")
    op.execute(f"GRANT UPDATE (status, updated_at) ON staff_identity_index TO {ops}")

    for signature, (grantees, ddl) in FUNCTIONS.items():
        op.execute(ddl.format(s=schema))
        op.execute(f"REVOKE ALL ON FUNCTION {schema}.{signature} FROM PUBLIC")
        for grantee in grantees:
            op.execute(f"GRANT EXECUTE ON FUNCTION {schema}.{signature} TO {runtime[grantee]}")
    for lookup in P001_LOOKUPS:
        op.execute(f"ALTER FUNCTION {schema}.{lookup} SET search_path = pg_catalog, pg_temp")
    for ddl in TRIGGER_FUNCTIONS.values():
        op.execute(ddl.format(s=schema))
    for statement in TRIGGERS:
        op.execute(statement)


def _refuse_data_loss() -> None:
    """Rule M-12: the tables are dropped only while empty; sessions, operators and grants are evidence."""
    if context.get_x_argument(as_dictionary=True).get("allow_data_loss") == revision:
        return
    columns = ", ".join(f"(SELECT count(*) FROM {table}) AS {table}" for table in TABLES)  # noqa: S608  # fixed names
    counts = (
        op.get_bind()
        .execute(
            text(
                f"SELECT {columns}, (SELECT count(*) FROM platform_audit_log "  # noqa: S608  # fixed names
                "WHERE before_image IS NOT NULL OR after_image IS NOT NULL) AS audit_images"
            )
        )
        .one()
    )
    found = {name: value for name, value in counts._mapping.items() if value}
    if found:
        raise RuntimeError(
            f"p002 downgrade refused: rows exist {found}. Operators, sessions, access grants and audit "
            "values are evidence (data LLD 4.1 rule M-12); with an approved change record run again with "
            "-x allow_data_loss=p002."
        )


def downgrade() -> None:
    schema, _ = _target()
    _refuse_data_loss()
    op.execute("SET LOCAL lock_timeout = '3s'")
    for lookup in P001_LOOKUPS:
        op.execute(f"ALTER FUNCTION {schema}.{lookup} SET search_path = ''")
    for signature in FUNCTIONS:
        op.execute(f"DROP FUNCTION {schema}.{signature}")
    for table in TABLES:
        op.execute(f"DROP TABLE {table}")
    for signature in TRIGGER_FUNCTIONS:
        op.execute(f"DROP FUNCTION {schema}.{signature}")
    op.execute("ALTER TABLE platform_audit_log DROP COLUMN before_image, DROP COLUMN after_image")
    op.execute(f"DROP FUNCTION {schema}.current_tenant_id()")
