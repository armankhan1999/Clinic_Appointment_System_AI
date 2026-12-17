"""Identity: roles, memberships, patient sessions and one-time codes, invitations, access reviews, and the
sign-in columns of staff_users (P3-S01-T03; data LLD 3.3, 4.1, 4.3).

Expand revision for release R0, run as clinic_migrator with search_path set to the tenant schema (env.py).

1. staff_users holds rows, so its part runs step by step (rules M-2, M-4, M-5) under a mark that only a
   finished run clears: the new columns, all nullable or with a constant default; NOT NULL taken from
   username, password_hash and role, which a Cognito account does not have; four unique indexes built
   concurrently; the checks and the key to doctors, NOT VALID and then validated. A run that stopped is run
   again and goes on.
2. The nine new tables are born final (rule M-11) in the transaction that writes the version row, together
   with reject_append_only_change(), the trigger function every later append-only table uses (template T5).

Phase 1 sign-in keeps working: it reads and writes the columns it did before. Its accounts move to Cognito
through the P3-S03 job, not through SQL.

Keys to tables that do not exist yet are added by the revision that creates them (rule M-15): branch_id and
department_id of memberships, idp_group_mappings and access_reviews in 0011, account_holder_id of
patient_sessions and otp_challenges in 0013.

Downgrade: refuses, with counts only, while the new tables or columns hold data (rule M-12; overridden with
-x allow_data_loss=0010), and always while an account exists without a username, password or role, because
Phase 1 requires them. Then NOT NULL returns by the CHECK route (rule M-6) and the rest is dropped.

Revision ID: 0010
Revises: 0009
Create Date: 2026-12-17
"""

from collections.abc import Sequence

from alembic import op

from clinic.db.unfinished import step_by_step
from newtables import (
    LOCK_TIMEOUT,
    count_rows,
    create_append_only_function,
    create_tables,
    drop_append_only_function,
    drop_tables,
    has_column,
    refuse_data_loss,
    target,
)
from steps import Steps, tenant_key

revision: str = "0010"
down_revision: str | None = "0009"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None
PHASE = "expand"

STAFF_COLUMNS = (
    "ADD COLUMN IF NOT EXISTS cognito_sub text",
    "ADD COLUMN IF NOT EXISTS email text",
    "ADD COLUMN IF NOT EXISTS doctor_id uuid",
    "ADD COLUMN IF NOT EXISTS preferred_locale text NOT NULL DEFAULT 'en'",
    "ADD COLUMN IF NOT EXISTS invited_at timestamptz",
    "ADD COLUMN IF NOT EXISTS mfa_factor text",
    "ADD COLUMN IF NOT EXISTS mfa_enrolled_at timestamptz",
    "ADD COLUMN IF NOT EXISTS work_phone text",
    "ADD COLUMN IF NOT EXISTS work_phone_verified_at timestamptz",
    "ADD COLUMN IF NOT EXISTS federated_provider text",
    "ADD COLUMN IF NOT EXISTS federated_subject text",
    "ADD COLUMN IF NOT EXISTS deprovisioned_at timestamptz",
    "ADD COLUMN IF NOT EXISTS created_by uuid",
    "ADD COLUMN IF NOT EXISTS updated_by uuid",
)
NEW_STAFF_COLUMNS = tuple(clause.split()[5] for clause in STAFF_COLUMNS)
PHASE1_REQUIRED = ("username", "password_hash", "role")
STAFF_CHANGES = (*STAFF_COLUMNS, *(f"ALTER COLUMN {column} DROP NOT NULL" for column in PHASE1_REQUIRED))
STAFF_REVERSAL = tuple(f"DROP COLUMN IF EXISTS {column}" for column in NEW_STAFF_COLUMNS)
STAFF_INDEXES = {
    "ux_staff_users_tenant_cognito_sub": "(tenant_id, cognito_sub) WHERE cognito_sub IS NOT NULL",
    "ux_staff_users_tenant_email": "(tenant_id, lower(email)) WHERE email IS NOT NULL",
    "ux_staff_users_tenant_doctor": "(tenant_id, doctor_id) WHERE doctor_id IS NOT NULL",
    "ux_staff_users_tenant_federated": (
        "(tenant_id, federated_provider, federated_subject) WHERE federated_subject IS NOT NULL"
    ),
}
STAFF_CHECKS = {
    "ck_staff_users_federated": "CHECK ((federated_provider IS NULL) = (federated_subject IS NULL))",
    "ck_staff_users_identity": (
        "CHECK (username IS NOT NULL OR cognito_sub IS NOT NULL OR email IS NOT NULL)"
    ),
    "ck_staff_users_work_phone": (
        r"CHECK ((work_phone IS NULL OR work_phone ~ '^\+[1-9][0-9]{7,14}$') "
        "AND (work_phone_verified_at IS NULL OR work_phone IS NOT NULL))"
    ),
    "ck_staff_users_mfa_factor": "CHECK (mfa_factor IN ('passkey', 'email_otp'))",
    "ck_staff_users_email": "CHECK (email = lower(email) AND char_length(email) BETWEEN 3 AND 254)",
    "ck_staff_users_lengths": (
        "CHECK (char_length(cognito_sub) BETWEEN 1 AND 128 "
        "AND char_length(preferred_locale) BETWEEN 2 AND 35 "
        "AND char_length(federated_provider) BETWEEN 1 AND 32 "
        "AND char_length(federated_subject) BETWEEN 1 AND 256)"
    ),
}
STAFF_DOCTOR = tenant_key("staff_users", "doctor_id", "doctors")

TABLES = (
    "roles", "role_permissions", "idp_group_mappings", "memberships", "patient_sessions", "otp_challenges",
    "staff_invitations", "access_reviews", "access_review_items",
)  # fmt: skip
TABLE_DDL = (
    """
CREATE TABLE roles (
    id uuid NOT NULL DEFAULT gen_random_uuid(),
    tenant_id uuid NOT NULL DEFAULT current_tenant_id(),
    code text NOT NULL,
    name text NOT NULL,
    description text NOT NULL DEFAULT '',
    is_system boolean NOT NULL DEFAULT false,
    template_code text,
    created_at timestamptz NOT NULL DEFAULT now(),
    updated_at timestamptz NOT NULL DEFAULT now(),
    created_by uuid,
    updated_by uuid,
    version integer NOT NULL DEFAULT 1,
    CONSTRAINT pk_roles PRIMARY KEY (id),
    CONSTRAINT uq_roles_tenant_id_id UNIQUE (tenant_id, id),
    CONSTRAINT uq_roles_tenant_id_code UNIQUE (tenant_id, code),
    CONSTRAINT fk_roles_tenant_id FOREIGN KEY (tenant_id)
        REFERENCES organisations (tenant_id) ON DELETE RESTRICT,
    CONSTRAINT ck_roles_code CHECK (code ~ '^[a-z0-9_]{2,40}$'),
    CONSTRAINT ck_roles_lengths CHECK (
        char_length(name) BETWEEN 1 AND 80 AND char_length(description) <= 500
        AND char_length(template_code) BETWEEN 1 AND 40
    ),
    CONSTRAINT ck_roles_version CHECK (version >= 1)
)
""",
    """
CREATE TABLE role_permissions (
    tenant_id uuid NOT NULL DEFAULT current_tenant_id(),
    role_id uuid NOT NULL,
    permission_code text NOT NULL,
    created_at timestamptz NOT NULL DEFAULT now(),
    CONSTRAINT pk_role_permissions PRIMARY KEY (role_id, permission_code),
    CONSTRAINT fk_role_permissions_role_id FOREIGN KEY (tenant_id, role_id)
        REFERENCES roles (tenant_id, id) ON DELETE CASCADE,
    CONSTRAINT ck_role_permissions_permission_code CHECK (
        permission_code ~ '^[a-z][a-z0-9_]*([.][a-z][a-z0-9_]*)+$' AND char_length(permission_code) <= 100
    )
)
""",
    """
CREATE TABLE idp_group_mappings (
    id uuid NOT NULL DEFAULT gen_random_uuid(),
    tenant_id uuid NOT NULL DEFAULT current_tenant_id(),
    idp_connection_id uuid NOT NULL,
    group_name text NOT NULL,
    role_id uuid NOT NULL,
    branch_id uuid,
    department_id uuid,
    status text NOT NULL DEFAULT 'active',
    created_at timestamptz NOT NULL DEFAULT now(),
    updated_at timestamptz NOT NULL DEFAULT now(),
    created_by uuid,
    updated_by uuid,
    version integer NOT NULL DEFAULT 1,
    CONSTRAINT pk_idp_group_mappings PRIMARY KEY (id),
    CONSTRAINT uq_idp_group_mappings_tenant_id_id UNIQUE (tenant_id, id),
    CONSTRAINT uq_idp_group_mappings_scope UNIQUE NULLS NOT DISTINCT
        (tenant_id, idp_connection_id, group_name, role_id, branch_id, department_id),
    CONSTRAINT fk_idp_group_mappings_role_id FOREIGN KEY (tenant_id, role_id)
        REFERENCES roles (tenant_id, id) ON DELETE RESTRICT,
    CONSTRAINT ck_idp_group_mappings_status CHECK (status IN ('active', 'disabled')),
    CONSTRAINT ck_idp_group_mappings_group_name CHECK (char_length(group_name) BETWEEN 1 AND 256),
    CONSTRAINT ck_idp_group_mappings_version CHECK (version >= 1)
)
""",
    """
CREATE INDEX ix_idp_group_mappings_lookup ON idp_group_mappings (tenant_id, idp_connection_id, group_name)
    WHERE status = 'active'
""",
    """
CREATE TABLE memberships (
    id uuid NOT NULL DEFAULT gen_random_uuid(),
    tenant_id uuid NOT NULL DEFAULT current_tenant_id(),
    staff_user_id uuid NOT NULL,
    role_id uuid NOT NULL,
    branch_id uuid,
    department_id uuid,
    status text NOT NULL DEFAULT 'active',
    valid_from timestamptz NOT NULL DEFAULT now(),
    valid_to timestamptz,
    idp_group_mapping_id uuid,
    created_at timestamptz NOT NULL DEFAULT now(),
    updated_at timestamptz NOT NULL DEFAULT now(),
    created_by uuid,
    updated_by uuid,
    version integer NOT NULL DEFAULT 1,
    CONSTRAINT pk_memberships PRIMARY KEY (id),
    CONSTRAINT uq_memberships_tenant_id_id UNIQUE (tenant_id, id),
    CONSTRAINT uq_memberships_scope UNIQUE NULLS NOT DISTINCT
        (tenant_id, staff_user_id, role_id, branch_id, department_id),
    CONSTRAINT fk_memberships_staff_user_id FOREIGN KEY (tenant_id, staff_user_id)
        REFERENCES staff_users (tenant_id, id) ON DELETE RESTRICT,
    CONSTRAINT fk_memberships_role_id FOREIGN KEY (tenant_id, role_id)
        REFERENCES roles (tenant_id, id) ON DELETE RESTRICT,
    CONSTRAINT fk_memberships_idp_group_mapping_id FOREIGN KEY (tenant_id, idp_group_mapping_id)
        REFERENCES idp_group_mappings (tenant_id, id) ON DELETE RESTRICT,
    CONSTRAINT ck_memberships_status CHECK (status IN ('active', 'suspended', 'ended')),
    CONSTRAINT ck_memberships_version CHECK (version >= 1)
)
""",
    """
CREATE INDEX ix_memberships_tenant_id_staff_user_id ON memberships (tenant_id, staff_user_id)
    WHERE status = 'active'
""",
    """
CREATE TABLE patient_sessions (
    id uuid NOT NULL DEFAULT gen_random_uuid(),
    tenant_id uuid NOT NULL DEFAULT current_tenant_id(),
    account_holder_id uuid NOT NULL,
    token_hash bytea NOT NULL,
    verified_by text NOT NULL,
    created_at timestamptz NOT NULL DEFAULT now(),
    expires_at timestamptz NOT NULL,
    last_seen_at timestamptz NOT NULL DEFAULT now(),
    step_up_at timestamptz,
    step_up_expires_at timestamptz,
    created_ip inet,
    user_agent text,
    revoked_at timestamptz,
    CONSTRAINT pk_patient_sessions PRIMARY KEY (id),
    CONSTRAINT uq_patient_sessions_tenant_id_id UNIQUE (tenant_id, id),
    CONSTRAINT uq_patient_sessions_token_hash UNIQUE (token_hash),
    CONSTRAINT ck_patient_sessions_verified_by CHECK (
        verified_by IN ('otp_sms', 'otp_whatsapp', 'channel_link')
    ),
    CONSTRAINT ck_patient_sessions_token_hash CHECK (octet_length(token_hash) = 32),
    CONSTRAINT ck_patient_sessions_user_agent CHECK (char_length(user_agent) <= 300)
)
""",
    "CREATE INDEX ix_patient_sessions_expires_at ON patient_sessions (expires_at)",
    """
CREATE TABLE otp_challenges (
    id uuid NOT NULL DEFAULT gen_random_uuid(),
    tenant_id uuid NOT NULL DEFAULT current_tenant_id(),
    account_holder_id uuid,
    destination_bidx bytea NOT NULL,
    destination_last4 text NOT NULL,
    channel text NOT NULL,
    purpose text NOT NULL,
    code_hash bytea NOT NULL,
    salt bytea NOT NULL,
    attempts smallint NOT NULL DEFAULT 0,
    max_attempts smallint NOT NULL DEFAULT 3,
    expires_at timestamptz NOT NULL,
    locked_until timestamptz,
    consumed_at timestamptz,
    created_ip inet,
    created_at timestamptz NOT NULL DEFAULT now(),
    CONSTRAINT pk_otp_challenges PRIMARY KEY (id),
    CONSTRAINT ck_otp_challenges_attempts CHECK (attempts BETWEEN 0 AND max_attempts),
    CONSTRAINT ck_otp_challenges_channel CHECK (channel IN ('sms', 'whatsapp')),
    CONSTRAINT ck_otp_challenges_purpose CHECK (
        purpose IN (
            'patient_login', 'document_access', 'abha_link', 'erasure_confirm', 'payment_step_up',
            'profile_claim', 'family_consent', 'family_change'
        )
    ),
    CONSTRAINT ck_otp_challenges_hashes CHECK (
        octet_length(destination_bidx) = 32 AND octet_length(code_hash) = 32 AND octet_length(salt) = 16
    ),
    CONSTRAINT ck_otp_challenges_destination_last4 CHECK (destination_last4 ~ '^[0-9]{4}$')
)
""",
    """
CREATE INDEX ix_otp_challenges_destination ON otp_challenges (tenant_id, destination_bidx, created_at DESC)
""",
    """
CREATE TABLE staff_invitations (
    id uuid NOT NULL DEFAULT gen_random_uuid(),
    tenant_id uuid NOT NULL DEFAULT current_tenant_id(),
    staff_user_id uuid NOT NULL,
    token_hash bytea NOT NULL,
    email text NOT NULL,
    expires_at timestamptz NOT NULL,
    consumed_at timestamptz,
    revoked_at timestamptz,
    created_at timestamptz NOT NULL DEFAULT now(),
    updated_at timestamptz NOT NULL DEFAULT now(),
    created_by uuid,
    updated_by uuid,
    version integer NOT NULL DEFAULT 1,
    CONSTRAINT pk_staff_invitations PRIMARY KEY (id),
    CONSTRAINT uq_staff_invitations_tenant_id_id UNIQUE (tenant_id, id),
    CONSTRAINT uq_staff_invitations_token_hash UNIQUE (token_hash),
    CONSTRAINT fk_staff_invitations_staff_user_id FOREIGN KEY (tenant_id, staff_user_id)
        REFERENCES staff_users (tenant_id, id) ON DELETE CASCADE,
    CONSTRAINT ck_staff_invitations_token_hash CHECK (octet_length(token_hash) = 32),
    CONSTRAINT ck_staff_invitations_email CHECK (
        email = lower(email) AND char_length(email) BETWEEN 3 AND 254
    ),
    CONSTRAINT ck_staff_invitations_version CHECK (version >= 1)
)
""",
    """
CREATE TABLE access_reviews (
    id uuid NOT NULL DEFAULT gen_random_uuid(),
    tenant_id uuid NOT NULL DEFAULT current_tenant_id(),
    branch_id uuid,
    period_label text NOT NULL,
    status text NOT NULL DEFAULT 'open',
    due_date date NOT NULL,
    completed_by uuid,
    completed_at timestamptz,
    created_at timestamptz NOT NULL DEFAULT now(),
    updated_at timestamptz NOT NULL DEFAULT now(),
    created_by uuid,
    updated_by uuid,
    version integer NOT NULL DEFAULT 1,
    CONSTRAINT pk_access_reviews PRIMARY KEY (id),
    CONSTRAINT uq_access_reviews_tenant_id_id UNIQUE (tenant_id, id),
    CONSTRAINT uq_access_reviews_scope UNIQUE NULLS NOT DISTINCT (tenant_id, branch_id, period_label),
    CONSTRAINT fk_access_reviews_completed_by FOREIGN KEY (tenant_id, completed_by)
        REFERENCES staff_users (tenant_id, id) ON DELETE RESTRICT,
    CONSTRAINT ck_access_reviews_status CHECK (status IN ('open', 'completed', 'overdue')),
    CONSTRAINT ck_access_reviews_period_label CHECK (char_length(period_label) BETWEEN 1 AND 40),
    CONSTRAINT ck_access_reviews_version CHECK (version >= 1)
)
""",
    """
CREATE TABLE access_review_items (
    id uuid NOT NULL DEFAULT gen_random_uuid(),
    tenant_id uuid NOT NULL DEFAULT current_tenant_id(),
    access_review_id uuid NOT NULL,
    staff_user_id uuid NOT NULL,
    snapshot_doc jsonb NOT NULL,
    decision text NOT NULL DEFAULT 'pending',
    decided_by uuid,
    decided_at timestamptz,
    created_at timestamptz NOT NULL DEFAULT now(),
    updated_at timestamptz NOT NULL DEFAULT now(),
    created_by uuid,
    updated_by uuid,
    version integer NOT NULL DEFAULT 1,
    CONSTRAINT pk_access_review_items PRIMARY KEY (id),
    CONSTRAINT uq_access_review_items_tenant_id_id UNIQUE (tenant_id, id),
    CONSTRAINT uq_access_review_items_once UNIQUE (tenant_id, access_review_id, staff_user_id),
    CONSTRAINT fk_access_review_items_access_review_id FOREIGN KEY (tenant_id, access_review_id)
        REFERENCES access_reviews (tenant_id, id) ON DELETE CASCADE,
    CONSTRAINT fk_access_review_items_staff_user_id FOREIGN KEY (tenant_id, staff_user_id)
        REFERENCES staff_users (tenant_id, id) ON DELETE RESTRICT,
    CONSTRAINT fk_access_review_items_decided_by FOREIGN KEY (tenant_id, decided_by)
        REFERENCES staff_users (tenant_id, id) ON DELETE RESTRICT,
    CONSTRAINT ck_access_review_items_decision CHECK (
        decision IN ('pending', 'confirmed', 'revoked', 'changed')
    ),
    CONSTRAINT ck_access_review_items_not_self CHECK (decided_by IS NULL OR decided_by <> staff_user_id),
    CONSTRAINT ck_access_review_items_snapshot_doc CHECK (octet_length(snapshot_doc::text) <= 65536),
    CONSTRAINT ck_access_review_items_version CHECK (version >= 1)
)
""",
)

# Rows a downgrade would lose: preferred_locale counts only where it is not the default.
STAFF_IDENTITY_IN_USE = " OR ".join(
    "preferred_locale <> 'en'" if column == "preferred_locale" else f"{column} IS NOT NULL"
    for column in NEW_STAFF_COLUMNS
)


def upgrade() -> None:
    where = target()
    with step_by_step(op.get_context(), where.schema, "upgrade", "0009", revision):
        steps = Steps(revision, "upgrade", where)
        steps.run("staff_users columns", f"ALTER TABLE staff_users {', '.join(STAFF_CHANGES)}")
        for name, key in STAFF_INDEXES.items():
            steps.build_index(name, "staff_users", key, unique=True)
        steps.add_checks({name: ("staff_users", check) for name, check in STAFF_CHECKS.items()})
        steps.add_foreign_keys([STAFF_DOCTOR])
    create_append_only_function(where)
    create_tables(where, TABLE_DDL, TABLES)
    steps.report()


def downgrade() -> None:
    where = target()
    incomplete = count_rows(
        op.get_bind(),
        {"staff_users": " OR ".join(f"{column} IS NULL" for column in PHASE1_REQUIRED)},
    )
    if incomplete:
        raise RuntimeError(
            f"0010 downgrade refused: {incomplete['staff_users']} staff account(s) have no username, "
            "password or role, which Phase 1 requires. No flag overrides this."
        )
    in_use = {"staff_users": STAFF_IDENTITY_IN_USE, **dict.fromkeys(TABLES, "true")}
    if not has_column(op.get_bind(), "staff_users", NEW_STAFF_COLUMNS[0]):
        del in_use["staff_users"]
    refuse_data_loss(revision, in_use)
    with step_by_step(op.get_context(), where.schema, "downgrade", revision, "0009"):
        steps = Steps(revision, "downgrade", where)
        for column in PHASE1_REQUIRED:
            steps.set_not_null("staff_users", column)
    drop_tables(revision, TABLES, in_use=in_use)
    drop_append_only_function(where)
    op.execute(f"SET LOCAL lock_timeout = '{LOCK_TIMEOUT}'")
    # Every index, check and key on these columns goes with them.
    op.execute(f"ALTER TABLE staff_users {', '.join(STAFF_REVERSAL)}")
    steps.report()
