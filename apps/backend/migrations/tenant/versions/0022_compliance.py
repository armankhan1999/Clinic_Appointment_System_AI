"""Compliance: rights requests, legal holds, retention, erasure, breach incidents, the audit chain and the
Phase 2 columns of audit_log (data LLD 3.15, 5.7, 4.1 rules M-3 to M-5, M-11 to M-13, M-15; epic E02).

Expand revision for release R1, run as clinic_migrator with search_path set to the tenant schema (env.py).

1. audit_log holds rows, so its part runs step by step under the mark of clinic.db.unfinished: seven nullable
   columns, their checks, two more kinds of actor, and three indexes that lead with the tenant and replace
   Phase 1's two. No existing row is written; the append-only trigger stays.
2. The new tables are born final (rule M-11) in the transaction that writes the version row. audit_chain and
   rights_request_events are append-only (template T5), and only the sealer, which runs as the maintenance
   role, adds to the chain: it starts at each tenant's first audit row (section 5.7).

These columns get their foreign keys in the revisions that create the parents (rule M-15):
legal_holds.complaint_id in 0023, erasure_jobs.certificate_document_id in 0024, legal_holds.insurance_case_id
in 0025 and rights_requests.export_id in 0026.

Downgrade: refuses, with counts only, while the new tables or columns hold data (rule M-12; overridden with
-x allow_data_loss=0022), and always while a patient or an operator is an actor in audit_log: audit rows are
evidence and Phase 1's check does not know these two.

Revision ID: 0022
Revises: 0021
Create Date: 2026-12-17
"""

from collections.abc import Sequence

from alembic import op

from clinic.db.unfinished import step_by_step
from newtables import (
    LOCK_TIMEOUT,
    count_rows,
    create_tables,
    drop_tables,
    has_column,
    refuse_data_loss,
    target,
)
from steps import Steps

revision: str = "0022"
down_revision: str | None = "0021"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None
PHASE = "expand"

AUDIT_COLUMNS = (
    "ADD COLUMN IF NOT EXISTS entity_type text",
    "ADD COLUMN IF NOT EXISTS entity_id text",
    "ADD COLUMN IF NOT EXISTS branch_id uuid",
    "ADD COLUMN IF NOT EXISTS before_hash bytea",
    "ADD COLUMN IF NOT EXISTS after_hash bytea",
    "ADD COLUMN IF NOT EXISTS ip inet",
    "ADD COLUMN IF NOT EXISTS user_agent text",
)
NEW_AUDIT_COLUMNS = tuple(clause.split()[5] for clause in AUDIT_COLUMNS)
AUDIT_COLUMNS_IN_USE = " OR ".join(f"{column} IS NOT NULL" for column in NEW_AUDIT_COLUMNS)
AUDIT_CHECKS = {
    "ck_audit_log_hashes": (
        "audit_log",
        "CHECK (octet_length(before_hash) = 32 AND octet_length(after_hash) = 32)",
    ),
    "ck_audit_log_text": (
        "audit_log",
        "CHECK (char_length(entity_type) BETWEEN 1 AND 100 AND char_length(entity_id) BETWEEN 1 AND 255 "
        "AND char_length(user_agent) <= 300)",
    ),
}
WIDER_ACTOR = {
    "ck_audit_log_actor_type": (
        "audit_log",
        "CHECK (actor_type IN ('agent', 'staff', 'system', 'patient_button', 'patient', 'operator'))",
    )
}
PHASE1_ACTOR = {
    "ck_audit_log_actor_type": (
        "audit_log",
        "CHECK (actor_type IN ('agent', 'staff', 'system', 'patient_button'))",
    )
}
AUDIT_INDEXES = {
    "ix_audit_log_tenant_ts": "(tenant_id, ts DESC)",
    "ix_audit_log_tenant_patient_ts": "(tenant_id, patient_id, ts DESC)",
    "ix_audit_log_tenant_entity": "(tenant_id, entity_type, entity_id)",
}
PHASE1_AUDIT_INDEXES = {
    "ix_audit_log_ts": "(ts DESC)",
    "ix_audit_log_patient_id_ts": "(patient_id, ts DESC)",
}

TABLES = (
    "privacy_contacts", "rights_requests", "rights_request_events", "legal_holds", "retention_policies",
    "retention_runs", "erasure_jobs", "erasure_steps", "breach_incidents", "audit_chain", "redaction_counts",
)  # fmt: skip
TABLE_DDL = (
    r"""
CREATE TABLE privacy_contacts (
    id uuid NOT NULL DEFAULT gen_random_uuid(),
    tenant_id uuid NOT NULL DEFAULT current_tenant_id(),
    role text NOT NULL,
    name text NOT NULL,
    email text NOT NULL,
    phone text,
    is_public boolean NOT NULL DEFAULT true,
    created_at timestamptz NOT NULL DEFAULT now(),
    updated_at timestamptz NOT NULL DEFAULT now(),
    created_by uuid,
    updated_by uuid,
    version integer NOT NULL DEFAULT 1,
    CONSTRAINT pk_privacy_contacts PRIMARY KEY (id),
    CONSTRAINT uq_privacy_contacts_tenant_id_id UNIQUE (tenant_id, id),
    CONSTRAINT uq_privacy_contacts_tenant_id_role_email UNIQUE (tenant_id, role, email),
    CONSTRAINT ck_privacy_contacts_role CHECK (role IN ('dpo', 'grievance_officer', 'breach_contact')),
    CONSTRAINT ck_privacy_contacts_phone CHECK (phone ~ '^\+[1-9][0-9]{6,14}$'),
    CONSTRAINT ck_privacy_contacts_email_lower CHECK (email = lower(email)),
    CONSTRAINT ck_privacy_contacts_version CHECK (version >= 1),
    CONSTRAINT ck_privacy_contacts_text CHECK (char_length(name) BETWEEN 1 AND 120 AND char_length(email)
        BETWEEN 3 AND 254)
)""",
    """
CREATE TABLE rights_requests (
    id uuid NOT NULL DEFAULT gen_random_uuid(),
    tenant_id uuid NOT NULL DEFAULT current_tenant_id(),
    reference text NOT NULL,
    kind text NOT NULL,
    patient_id uuid,
    account_holder_id uuid,
    channel text NOT NULL,
    received_at timestamptz NOT NULL DEFAULT now(),
    due_at timestamptz NOT NULL,
    target_at timestamptz NOT NULL,
    status text NOT NULL DEFAULT 'awaiting_verification',
    verified_at timestamptz,
    decided_by uuid,
    decision_reason text,
    export_id uuid,
    completed_at timestamptz,
    escalation_level smallint NOT NULL DEFAULT 0,
    created_at timestamptz NOT NULL DEFAULT now(),
    updated_at timestamptz NOT NULL DEFAULT now(),
    created_by uuid,
    updated_by uuid,
    version integer NOT NULL DEFAULT 1,
    CONSTRAINT pk_rights_requests PRIMARY KEY (id),
    CONSTRAINT uq_rights_requests_tenant_id_id UNIQUE (tenant_id, id),
    CONSTRAINT uq_rights_requests_tenant_id_reference UNIQUE (tenant_id, reference),
    CONSTRAINT ck_rights_requests_decided CHECK (status NOT IN ('approved', 'rejected') OR decided_by IS NOT
        NULL),
    CONSTRAINT ck_rights_requests_reason CHECK (status <> 'rejected' OR decision_reason IS NOT NULL),
    CONSTRAINT ck_rights_requests_kind CHECK (kind IN ('access', 'correction', 'erasure', 'grievance',
        'nomination', 'withdrawal')),
    CONSTRAINT ck_rights_requests_channel CHECK (channel ~ '^[a-z0-9_]{1,40}$'),
    CONSTRAINT ck_rights_requests_status CHECK (status IN ('awaiting_verification', 'verified',
        'in_progress', 'approved', 'rejected', 'completed', 'closed')),
    CONSTRAINT ck_rights_requests_escalation_level CHECK (escalation_level >= 0),
    CONSTRAINT ck_rights_requests_version CHECK (version >= 1),
    CONSTRAINT ck_rights_requests_text CHECK (char_length(reference) BETWEEN 1 AND 40 AND
        char_length(decision_reason) BETWEEN 1 AND 2000),
    CONSTRAINT fk_rights_requests_patient_id FOREIGN KEY (tenant_id, patient_id) REFERENCES patients
        (tenant_id, id) ON DELETE RESTRICT,
    CONSTRAINT fk_rights_requests_account_holder_id FOREIGN KEY (tenant_id, account_holder_id) REFERENCES
        account_holders (tenant_id, id) ON DELETE RESTRICT,
    CONSTRAINT fk_rights_requests_decided_by FOREIGN KEY (tenant_id, decided_by) REFERENCES staff_users
        (tenant_id, id) ON DELETE RESTRICT
)""",
    "CREATE INDEX ix_rights_requests_open ON rights_requests (tenant_id, due_at) WHERE status NOT IN "
    "('completed', 'closed', 'rejected')",
    """
CREATE TABLE rights_request_events (
    id uuid NOT NULL DEFAULT gen_random_uuid(),
    tenant_id uuid NOT NULL DEFAULT current_tenant_id(),
    rights_request_id uuid NOT NULL,
    event text NOT NULL,
    actor text NOT NULL,
    note text,
    created_at timestamptz NOT NULL DEFAULT now(),
    CONSTRAINT pk_rights_request_events PRIMARY KEY (id),
    CONSTRAINT uq_rights_request_events_tenant_id_id UNIQUE (tenant_id, id),
    CONSTRAINT ck_rights_request_events_event CHECK (event ~ '^[a-z0-9_]{1,40}$'),
    CONSTRAINT ck_rights_request_events_text CHECK (char_length(actor) BETWEEN 1 AND 100 AND
        char_length(note) BETWEEN 1 AND 2000),
    CONSTRAINT fk_rights_request_events_rights_request_id FOREIGN KEY (tenant_id, rights_request_id)
        REFERENCES rights_requests (tenant_id, id) ON DELETE RESTRICT
)""",
    "CREATE INDEX ix_rights_request_events_request ON rights_request_events (tenant_id, rights_request_id, "
    "created_at)",
    """
CREATE TABLE legal_holds (
    id uuid NOT NULL DEFAULT gen_random_uuid(),
    tenant_id uuid NOT NULL DEFAULT current_tenant_id(),
    scope text NOT NULL,
    patient_id uuid,
    insurance_case_id uuid,
    complaint_id uuid,
    reason text NOT NULL,
    placed_by uuid NOT NULL,
    status text NOT NULL DEFAULT 'active',
    released_by uuid,
    released_at timestamptz,
    created_at timestamptz NOT NULL DEFAULT now(),
    updated_at timestamptz NOT NULL DEFAULT now(),
    created_by uuid,
    updated_by uuid,
    version integer NOT NULL DEFAULT 1,
    CONSTRAINT pk_legal_holds PRIMARY KEY (id),
    CONSTRAINT uq_legal_holds_tenant_id_id UNIQUE (tenant_id, id),
    CONSTRAINT ck_legal_holds_one CHECK (num_nonnulls(patient_id, insurance_case_id, complaint_id) = 1),
    CONSTRAINT ck_legal_holds_scope CHECK (scope IN ('patient', 'insurance_case', 'complaint')),
    CONSTRAINT ck_legal_holds_status CHECK (status IN ('active', 'released')),
    CONSTRAINT ck_legal_holds_version CHECK (version >= 1),
    CONSTRAINT ck_legal_holds_text CHECK (char_length(reason) BETWEEN 1 AND 500),
    CONSTRAINT fk_legal_holds_patient_id FOREIGN KEY (tenant_id, patient_id) REFERENCES patients (tenant_id,
        id) ON DELETE RESTRICT,
    CONSTRAINT fk_legal_holds_placed_by FOREIGN KEY (tenant_id, placed_by) REFERENCES staff_users
        (tenant_id, id) ON DELETE RESTRICT,
    CONSTRAINT fk_legal_holds_released_by FOREIGN KEY (tenant_id, released_by) REFERENCES staff_users
        (tenant_id, id) ON DELETE RESTRICT
)""",
    "CREATE INDEX ix_legal_holds_patient ON legal_holds (tenant_id, patient_id) WHERE status = 'active'",
    """
CREATE TABLE retention_policies (
    id uuid NOT NULL DEFAULT gen_random_uuid(),
    tenant_id uuid NOT NULL DEFAULT current_tenant_id(),
    data_category text NOT NULL,
    retention_class_code text NOT NULL,
    period_days integer NOT NULL,
    action text NOT NULL DEFAULT 'delete',
    status text NOT NULL DEFAULT 'draft',
    dry_run_at timestamptz,
    dry_run_counts_doc jsonb,
    enabled_by uuid,
    enabled_at timestamptz,
    created_at timestamptz NOT NULL DEFAULT now(),
    updated_at timestamptz NOT NULL DEFAULT now(),
    created_by uuid,
    updated_by uuid,
    version integer NOT NULL DEFAULT 1,
    CONSTRAINT pk_retention_policies PRIMARY KEY (id),
    CONSTRAINT uq_retention_policies_tenant_id_id UNIQUE (tenant_id, id),
    CONSTRAINT uq_retention_policies_tenant_id_data_category UNIQUE (tenant_id, data_category),
    CONSTRAINT ck_retention_policies_enabled CHECK (status <> 'enabled' OR (dry_run_at IS NOT NULL AND
        enabled_by IS NOT NULL)),
    CONSTRAINT ck_retention_policies_data_category CHECK (data_category ~ '^[a-z0-9_]{1,40}$'),
    CONSTRAINT ck_retention_policies_action CHECK (action IN ('delete', 'anonymise')),
    CONSTRAINT ck_retention_policies_status CHECK (status IN ('draft', 'dry_run_done', 'enabled',
        'disabled')),
    CONSTRAINT ck_retention_policies_dry_run_counts_doc CHECK (octet_length(dry_run_counts_doc::text) <=
        65536),
    CONSTRAINT ck_retention_policies_period_days CHECK (period_days >= 1),
    CONSTRAINT ck_retention_policies_version CHECK (version >= 1),
    CONSTRAINT ck_retention_policies_text CHECK (char_length(retention_class_code) BETWEEN 1 AND 20),
    CONSTRAINT fk_retention_policies_enabled_by FOREIGN KEY (tenant_id, enabled_by) REFERENCES staff_users
        (tenant_id, id) ON DELETE RESTRICT
)""",
    """
CREATE TABLE retention_runs (
    id uuid NOT NULL DEFAULT gen_random_uuid(),
    tenant_id uuid NOT NULL DEFAULT current_tenant_id(),
    kind text NOT NULL,
    status text NOT NULL DEFAULT 'running',
    started_at timestamptz NOT NULL DEFAULT now(),
    finished_at timestamptz,
    counts_doc jsonb NOT NULL DEFAULT '{}',
    held_doc jsonb NOT NULL DEFAULT '{}',
    cursor_doc jsonb,
    job_run_id uuid,
    error_code text,
    created_at timestamptz NOT NULL DEFAULT now(),
    updated_at timestamptz NOT NULL DEFAULT now(),
    created_by uuid,
    updated_by uuid,
    version integer NOT NULL DEFAULT 1,
    CONSTRAINT pk_retention_runs PRIMARY KEY (id),
    CONSTRAINT uq_retention_runs_tenant_id_id UNIQUE (tenant_id, id),
    CONSTRAINT ck_retention_runs_kind CHECK (kind IN ('dry_run', 'apply')),
    CONSTRAINT ck_retention_runs_status CHECK (status IN ('running', 'completed', 'failed')),
    CONSTRAINT ck_retention_runs_counts_doc CHECK (octet_length(counts_doc::text) <= 65536),
    CONSTRAINT ck_retention_runs_held_doc CHECK (octet_length(held_doc::text) <= 65536),
    CONSTRAINT ck_retention_runs_cursor_doc CHECK (octet_length(cursor_doc::text) <= 65536),
    CONSTRAINT ck_retention_runs_version CHECK (version >= 1),
    CONSTRAINT ck_retention_runs_text CHECK (char_length(error_code) BETWEEN 1 AND 100)
)""",
    "CREATE INDEX ix_retention_runs_started ON retention_runs (tenant_id, started_at DESC)",
    """
CREATE TABLE erasure_jobs (
    id uuid NOT NULL DEFAULT gen_random_uuid(),
    tenant_id uuid NOT NULL DEFAULT current_tenant_id(),
    rights_request_id uuid NOT NULL,
    patient_id uuid,
    account_holder_id uuid,
    status text NOT NULL DEFAULT 'pending',
    approved_by uuid NOT NULL,
    started_at timestamptz,
    completed_at timestamptz,
    certificate_document_id uuid,
    certificate_sha256 bytea,
    created_at timestamptz NOT NULL DEFAULT now(),
    updated_at timestamptz NOT NULL DEFAULT now(),
    created_by uuid,
    updated_by uuid,
    version integer NOT NULL DEFAULT 1,
    CONSTRAINT pk_erasure_jobs PRIMARY KEY (id),
    CONSTRAINT uq_erasure_jobs_tenant_id_id UNIQUE (tenant_id, id),
    CONSTRAINT ck_erasure_jobs_subject CHECK (patient_id IS NOT NULL OR account_holder_id IS NOT NULL),
    CONSTRAINT ck_erasure_jobs_certificate CHECK (status <> 'completed' OR certificate_document_id IS NOT
        NULL),
    CONSTRAINT ck_erasure_jobs_status CHECK (status IN ('pending', 'running', 'completed', 'failed',
        'blocked_by_hold')),
    CONSTRAINT ck_erasure_jobs_certificate_sha256 CHECK (octet_length(certificate_sha256) = 32),
    CONSTRAINT ck_erasure_jobs_version CHECK (version >= 1),
    CONSTRAINT fk_erasure_jobs_rights_request_id FOREIGN KEY (tenant_id, rights_request_id) REFERENCES
        rights_requests (tenant_id, id) ON DELETE RESTRICT,
    CONSTRAINT fk_erasure_jobs_patient_id FOREIGN KEY (tenant_id, patient_id) REFERENCES patients
        (tenant_id, id) ON DELETE RESTRICT,
    CONSTRAINT fk_erasure_jobs_account_holder_id FOREIGN KEY (tenant_id, account_holder_id) REFERENCES
        account_holders (tenant_id, id) ON DELETE RESTRICT,
    CONSTRAINT fk_erasure_jobs_approved_by FOREIGN KEY (tenant_id, approved_by) REFERENCES staff_users
        (tenant_id, id) ON DELETE RESTRICT
)""",
    "CREATE UNIQUE INDEX ux_erasure_jobs_request ON erasure_jobs (tenant_id, rights_request_id)",
    """
CREATE TABLE erasure_steps (
    id uuid NOT NULL DEFAULT gen_random_uuid(),
    tenant_id uuid NOT NULL DEFAULT current_tenant_id(),
    erasure_job_id uuid NOT NULL,
    step text NOT NULL,
    status text NOT NULL DEFAULT 'pending',
    attempts smallint NOT NULL DEFAULT 0,
    items_affected integer,
    evidence_doc jsonb NOT NULL DEFAULT '{}',
    error_code text,
    started_at timestamptz,
    finished_at timestamptz,
    created_at timestamptz NOT NULL DEFAULT now(),
    updated_at timestamptz NOT NULL DEFAULT now(),
    created_by uuid,
    updated_by uuid,
    version integer NOT NULL DEFAULT 1,
    CONSTRAINT pk_erasure_steps PRIMARY KEY (id),
    CONSTRAINT uq_erasure_steps_tenant_id_id UNIQUE (tenant_id, id),
    CONSTRAINT uq_erasure_steps_once UNIQUE (tenant_id, erasure_job_id, step),
    CONSTRAINT ck_erasure_steps_step CHECK (step IN ('db_rows', 's3_objects', 'vectors', 'checkpoints',
        'langfuse_traces', 'eval_cases', 'recordings', 'transcripts', 'caches', 'his_notice')),
    CONSTRAINT ck_erasure_steps_status CHECK (status IN ('pending', 'running', 'done', 'failed',
        'skipped_legal_hold', 'not_applicable')),
    CONSTRAINT ck_erasure_steps_evidence_doc CHECK (octet_length(evidence_doc::text) <= 65536),
    CONSTRAINT ck_erasure_steps_numbers CHECK (attempts >= 0 AND items_affected >= 0),
    CONSTRAINT ck_erasure_steps_version CHECK (version >= 1),
    CONSTRAINT ck_erasure_steps_text CHECK (char_length(error_code) BETWEEN 1 AND 100),
    CONSTRAINT fk_erasure_steps_erasure_job_id FOREIGN KEY (tenant_id, erasure_job_id) REFERENCES
        erasure_jobs (tenant_id, id) ON DELETE CASCADE
)""",
    """
CREATE TABLE breach_incidents (
    id uuid NOT NULL DEFAULT gen_random_uuid(),
    tenant_id uuid NOT NULL DEFAULT current_tenant_id(),
    reference text NOT NULL,
    became_aware_at timestamptz NOT NULL,
    category text NOT NULL,
    description text NOT NULL,
    data_categories text[] NOT NULL DEFAULT '{}',
    affected_count_estimate integer,
    status text NOT NULL DEFAULT 'open',
    certin_due_at timestamptz NOT NULL,
    certin_reported_at timestamptz,
    board_due_at timestamptz NOT NULL,
    board_reported_at timestamptz,
    individuals_notified_at timestamptz,
    platform_incident_id uuid,
    owner_staff_user_id uuid NOT NULL,
    created_at timestamptz NOT NULL DEFAULT now(),
    updated_at timestamptz NOT NULL DEFAULT now(),
    created_by uuid,
    updated_by uuid,
    version integer NOT NULL DEFAULT 1,
    CONSTRAINT pk_breach_incidents PRIMARY KEY (id),
    CONSTRAINT uq_breach_incidents_tenant_id_id UNIQUE (tenant_id, id),
    CONSTRAINT uq_breach_incidents_tenant_id_reference UNIQUE (tenant_id, reference),
    CONSTRAINT ck_breach_incidents_clocks CHECK (certin_due_at = became_aware_at + interval '6 hours' AND
        board_due_at = became_aware_at + interval '72 hours'),
    CONSTRAINT ck_breach_incidents_category CHECK (category ~ '^[a-z0-9_]{1,40}$'),
    CONSTRAINT ck_breach_incidents_data_categories CHECK (cardinality(data_categories) <= 50),
    CONSTRAINT ck_breach_incidents_status CHECK (status IN ('open', 'assessing', 'reported', 'closed')),
    CONSTRAINT ck_breach_incidents_affected_count_estimate CHECK (affected_count_estimate >= 0),
    CONSTRAINT ck_breach_incidents_version CHECK (version >= 1),
    CONSTRAINT ck_breach_incidents_text CHECK (char_length(reference) BETWEEN 1 AND 40 AND
        char_length(description) BETWEEN 1 AND 4000),
    CONSTRAINT fk_breach_incidents_owner_staff_user_id FOREIGN KEY (tenant_id, owner_staff_user_id)
        REFERENCES staff_users (tenant_id, id) ON DELETE RESTRICT
)""",
    "CREATE INDEX ix_breach_incidents_open ON breach_incidents (tenant_id, status) WHERE status <> 'closed'",
    """
CREATE TABLE audit_chain (
    tenant_id uuid NOT NULL DEFAULT current_tenant_id(),
    chain_seq bigint NOT NULL,
    audit_log_id bigint NOT NULL,
    prev_hash bytea NOT NULL,
    row_hash bytea NOT NULL,
    sealed_at timestamptz NOT NULL DEFAULT now(),
    CONSTRAINT pk_audit_chain PRIMARY KEY (tenant_id, chain_seq),
    CONSTRAINT uq_audit_chain_audit_log_id UNIQUE (audit_log_id),
    CONSTRAINT ck_audit_chain_hashes CHECK (octet_length(prev_hash) = 32 AND octet_length(row_hash) = 32),
    CONSTRAINT ck_audit_chain_chain_seq CHECK (chain_seq >= 1),
    CONSTRAINT fk_audit_chain_audit_log_id FOREIGN KEY (tenant_id, audit_log_id)
        REFERENCES audit_log (tenant_id, id) ON DELETE RESTRICT
)""",
    """
CREATE TABLE redaction_counts (
    tenant_id uuid NOT NULL DEFAULT current_tenant_id(),
    count_date date NOT NULL,
    entity_type text NOT NULL,
    surface text NOT NULL,
    redacted bigint NOT NULL DEFAULT 0,
    CONSTRAINT pk_redaction_counts PRIMARY KEY (tenant_id, count_date, entity_type, surface),
    CONSTRAINT ck_redaction_counts_surface CHECK (surface IN ('llm_prompt', 'trace', 'log', 'transcript',
        'message_store')),
    CONSTRAINT ck_redaction_counts_redacted CHECK (redacted >= 0),
    CONSTRAINT ck_redaction_counts_text CHECK (char_length(entity_type) BETWEEN 1 AND 100)
)""",
)


def upgrade() -> None:
    where = target()
    with step_by_step(op.get_context(), where.schema, "upgrade", "0021", revision):
        steps = Steps(revision, "upgrade", where)
        steps.run("audit_log columns", "ALTER TABLE audit_log " + ", ".join(AUDIT_COLUMNS))
        steps.add_checks(AUDIT_CHECKS)
        steps.replace_checks(WIDER_ACTOR)
        for name, key in AUDIT_INDEXES.items():
            steps.build_index(name, "audit_log", key)
        for name in PHASE1_AUDIT_INDEXES:
            steps.drop_index(name)
    create_tables(where, TABLE_DDL, TABLES, append_only=("rights_request_events", "audit_chain"))
    op.execute(f"REVOKE INSERT ON audit_chain FROM {where.roles.app_role}")
    steps.report()


def downgrade() -> None:
    where = target()
    bind = op.get_bind()
    new_actors = count_rows(bind, {"audit_log": "actor_type IN ('patient', 'operator')"})
    if new_actors:
        raise RuntimeError(
            f"0022 downgrade refused: {new_actors['audit_log']} audit row(s) name a patient or an operator "
            "as the actor, which Phase 1's check does not allow. They are evidence; no flag overrides this."
        )
    in_use = {"audit_log": AUDIT_COLUMNS_IN_USE} if has_column(bind, "audit_log", "entity_type") else {}
    refuse_data_loss(revision, {**in_use, **dict.fromkeys(TABLES, "true")})
    with step_by_step(op.get_context(), where.schema, "downgrade", revision, "0021"):
        steps = Steps(revision, "downgrade", where)
        steps.replace_checks(PHASE1_ACTOR)
        for name, key in PHASE1_AUDIT_INDEXES.items():
            steps.build_index(name, "audit_log", key)
        for name in AUDIT_INDEXES:
            steps.drop_index(name)
    drop_tables(revision, TABLES, in_use=in_use)
    op.execute(f"SET LOCAL lock_timeout = '{LOCK_TIMEOUT}'")
    # The checks on these columns go with them.
    op.execute(
        "ALTER TABLE audit_log "
        + ", ".join(f"DROP COLUMN IF EXISTS {column}" for column in NEW_AUDIT_COLUMNS)
    )
    steps.report()
