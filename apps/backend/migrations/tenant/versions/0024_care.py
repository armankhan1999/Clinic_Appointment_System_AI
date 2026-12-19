"""Care: documents, prescriptions signed line by line, held reports, teleconsults and journeys (data LLD 3.10,
4.1 rules M-5, M-11 to M-13, M-15; epics E08, E15, E16 and E17).

Expand revision for release R2, run as clinic_migrator with search_path set to the tenant schema (env.py).

1. Fifteen tables, born final (rule M-11) in the transaction that writes the version row.
   prescription_signatures and teleconsult_events are append-only (template T5).
2. prescriptions_sign_guard: a prescription is born a draft or ready to sign, and is signed or issued only
   when every line is checked and signed. From then on its content does not change and it is never deleted;
   it moves only from signed to issued, or to cancelled with its three cancellation columns. The HIS
   write-back state, the ABHA link time and the row bookkeeping stay writable: they change after issue
   (E15-S03, E15-S10). prescription_lines_sign_guard keeps the lines of a signed prescription as they were
   signed. It locks the prescription row, so a line written while the prescription is being signed is
   either seen by the signing or refused after it.
3. The keys of four earlier columns to documents (rule M-15): channel_accounts.dlt_evidence_document_id and
   messages.media_document_id (0014), erasure_jobs.certificate_document_id (0022) and
   referrals.letter_document_id (0023). documents is new and empty, so a value in any of those columns
   points nowhere and stops the upgrade at that key (the step and SQLSTATE only). Postgres 17 refuses a
   NOT VALID key on a partitioned table, so the key of messages is added valid: the owner reads every
   partition through its own SELECT policy for that one statement, as rule M-5's validation does.

drug_master, the platform's drug list (data LLD 3.10), comes with the platform revision of the first build
that needs it.

Downgrade: refuses, with counts only, while the new tables hold rows (rule M-12; -x allow_data_loss=0024
overrides it), then drops the four keys, the tables and the guard functions.

Revision ID: 0024
Revises: 0023
Create Date: 2026-12-19
"""

from collections.abc import Sequence

from alembic import op
from sqlalchemy import text

from newtables import LOCK_TIMEOUT, OWNER, Target, checked, create_tables, drop_tables, run_together, target
from steps import VALIDATION_POLICY, Steps, tenant_key

revision: str = "0024"
down_revision: str | None = "0023"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None
PHASE = "expand"

TABLES = (
    "documents", "prescription_templates", "partner_pharmacies", "result_hold_rules", "teleconsults",
    "teleconsult_events", "prescriptions", "prescription_lines", "prescription_signatures", "reports",
    "document_deliveries", "journey_templates", "journeys", "journey_steps", "journey_flags",
)  # fmt: skip
APPEND_ONLY = ("prescription_signatures", "teleconsult_events")
DOCUMENT_KEYS = (
    tenant_key("channel_accounts", "dlt_evidence_document_id", "documents"),
    tenant_key("erasure_jobs", "certificate_document_id", "documents"),
    tenant_key("referrals", "letter_document_id", "documents"),
)
MESSAGE_KEY = tenant_key("messages", "media_document_id", "documents")
GUARD_FUNCTIONS = ("guard_prescription", "guard_prescription_line")
TABLE_DDL = (
    """
CREATE TABLE documents (
    id uuid NOT NULL DEFAULT gen_random_uuid(),
    tenant_id uuid NOT NULL DEFAULT current_tenant_id(),
    patient_id uuid,
    branch_id uuid,
    appointment_id uuid,
    kind text NOT NULL,
    source text NOT NULL,
    object_key text NOT NULL,
    content_type text NOT NULL,
    size_bytes bigint NOT NULL,
    sha256 bytea NOT NULL,
    scan_status text NOT NULL DEFAULT 'pending',
    scanned_at timestamptz,
    deleted_at timestamptz,
    purge_after timestamptz,
    created_at timestamptz NOT NULL DEFAULT now(),
    updated_at timestamptz NOT NULL DEFAULT now(),
    created_by uuid,
    updated_by uuid,
    version integer NOT NULL DEFAULT 1,
    CONSTRAINT pk_documents PRIMARY KEY (id),
    CONSTRAINT uq_documents_tenant_id_id UNIQUE (tenant_id, id),
    CONSTRAINT uq_documents_object_key UNIQUE (object_key),
    CONSTRAINT ck_documents_key_prefix CHECK (starts_with(object_key, tenant_id::text || '/')),
    CONSTRAINT ck_documents_kind CHECK (kind IN ('prescription_pdf', 'report', 'referral_letter',
        'previous_report', 'insurance_card', 'policy_ecard', 'estimate_pdf', 'receipt', 'message_media',
        'letterhead', 'doctor_photo', 'erasure_certificate', 'export', 'support_attachment',
        'dlt_evidence')),
    CONSTRAINT ck_documents_source CHECK (source IN ('patient_upload', 'staff_upload', 'generated', 'his',
        'channel')),
    CONSTRAINT ck_documents_scan_status CHECK (scan_status IN ('pending', 'clean', 'infected', 'failed')),
    CONSTRAINT ck_documents_sha256 CHECK (octet_length(sha256) = 32),
    CONSTRAINT ck_documents_size_bytes CHECK (size_bytes >= 0),
    CONSTRAINT ck_documents_version CHECK (version >= 1),
    CONSTRAINT ck_documents_text CHECK (char_length(object_key) BETWEEN 1 AND 1024 AND
        char_length(content_type) BETWEEN 1 AND 255),
    CONSTRAINT fk_documents_patient_id FOREIGN KEY (tenant_id, patient_id) REFERENCES patients (tenant_id,
        id) ON DELETE RESTRICT,
    CONSTRAINT fk_documents_branch_id FOREIGN KEY (tenant_id, branch_id) REFERENCES branches (tenant_id, id)
        ON DELETE RESTRICT,
    CONSTRAINT fk_documents_appointment_id FOREIGN KEY (tenant_id, appointment_id) REFERENCES appointments
        (tenant_id, id) ON DELETE RESTRICT
)""",
    "CREATE INDEX ix_documents_patient ON documents (tenant_id, patient_id, created_at DESC) WHERE "
    "deleted_at IS NULL",
    "CREATE INDEX ix_documents_purge ON documents (purge_after) WHERE deleted_at IS NULL AND purge_after "
    "IS NOT NULL",
    "CREATE INDEX ix_documents_appointment ON documents (tenant_id, appointment_id) WHERE appointment_id "
    "IS NOT NULL AND deleted_at IS NULL",
    """
CREATE TABLE prescription_templates (
    id uuid NOT NULL DEFAULT gen_random_uuid(),
    tenant_id uuid NOT NULL DEFAULT current_tenant_id(),
    owner_kind text NOT NULL,
    department_id uuid,
    doctor_id uuid,
    name text NOT NULL,
    is_favourite boolean NOT NULL DEFAULT false,
    lines_doc jsonb NOT NULL DEFAULT '{"schema_version": 1, "lines": []}',
    letterhead_document_id uuid,
    status text NOT NULL DEFAULT 'active',
    created_at timestamptz NOT NULL DEFAULT now(),
    updated_at timestamptz NOT NULL DEFAULT now(),
    created_by uuid,
    updated_by uuid,
    version integer NOT NULL DEFAULT 1,
    CONSTRAINT pk_prescription_templates PRIMARY KEY (id),
    CONSTRAINT uq_prescription_templates_tenant_id_id UNIQUE (tenant_id, id),
    CONSTRAINT ck_prescription_templates_owner CHECK ((owner_kind = 'doctor') = (doctor_id IS NOT NULL) AND
        (owner_kind = 'department') = (department_id IS NOT NULL)),
    CONSTRAINT ck_prescription_templates_owner_kind CHECK (owner_kind IN ('tenant', 'department', 'doctor')),
    CONSTRAINT ck_prescription_templates_lines_doc CHECK (octet_length(lines_doc::text) <= 65536),
    CONSTRAINT ck_prescription_templates_status CHECK (status IN ('active', 'retired')),
    CONSTRAINT ck_prescription_templates_version CHECK (version >= 1),
    CONSTRAINT ck_prescription_templates_text CHECK (char_length(name) BETWEEN 1 AND 120),
    CONSTRAINT fk_prescription_templates_department_id FOREIGN KEY (tenant_id, department_id) REFERENCES
        departments (tenant_id, id) ON DELETE RESTRICT,
    CONSTRAINT fk_prescription_templates_doctor_id FOREIGN KEY (tenant_id, doctor_id) REFERENCES doctors
        (tenant_id, id) ON DELETE RESTRICT,
    CONSTRAINT fk_prescription_templates_letterhead_document_id FOREIGN KEY (tenant_id,
        letterhead_document_id) REFERENCES documents (tenant_id, id) ON DELETE RESTRICT
)""",
    """
CREATE TABLE partner_pharmacies (
    id uuid NOT NULL DEFAULT gen_random_uuid(),
    tenant_id uuid NOT NULL DEFAULT current_tenant_id(),
    branch_id uuid,
    name text NOT NULL,
    delivery_channel text NOT NULL,
    delivery_address text NOT NULL,
    source text NOT NULL DEFAULT 'tenant_partner',
    whatsapp_opt_in_at timestamptz,
    whatsapp_opt_in_evidence text,
    status text NOT NULL DEFAULT 'active',
    created_at timestamptz NOT NULL DEFAULT now(),
    updated_at timestamptz NOT NULL DEFAULT now(),
    created_by uuid,
    updated_by uuid,
    version integer NOT NULL DEFAULT 1,
    CONSTRAINT pk_partner_pharmacies PRIMARY KEY (id),
    CONSTRAINT uq_partner_pharmacies_tenant_id_id UNIQUE (tenant_id, id),
    CONSTRAINT ck_partner_pharmacies_source CHECK (source IN ('tenant_partner', 'patient_entered')),
    CONSTRAINT ck_partner_pharmacies_opt_in CHECK (whatsapp_opt_in_at IS NULL OR (delivery_channel =
        'whatsapp' AND source = 'tenant_partner' AND whatsapp_opt_in_evidence IS NOT NULL)),
    CONSTRAINT ck_partner_pharmacies_delivery_channel CHECK (delivery_channel IN ('whatsapp', 'email')),
    CONSTRAINT ck_partner_pharmacies_status CHECK (status IN ('active', 'inactive')),
    CONSTRAINT ck_partner_pharmacies_version CHECK (version >= 1),
    CONSTRAINT ck_partner_pharmacies_text CHECK (char_length(name) BETWEEN 1 AND 120 AND
        char_length(delivery_address) BETWEEN 3 AND 254 AND char_length(whatsapp_opt_in_evidence) BETWEEN 1
        AND 255),
    CONSTRAINT fk_partner_pharmacies_branch_id FOREIGN KEY (tenant_id, branch_id) REFERENCES branches
        (tenant_id, id) ON DELETE RESTRICT
)""",
    "CREATE INDEX ix_partner_pharmacies_list ON partner_pharmacies (tenant_id, branch_id) WHERE source = "
    "'tenant_partner' AND status = 'active'",
    """
CREATE TABLE result_hold_rules (
    id uuid NOT NULL DEFAULT gen_random_uuid(),
    tenant_id uuid NOT NULL DEFAULT current_tenant_id(),
    branch_id uuid,
    match_kind text NOT NULL,
    match_value text NOT NULL,
    notify_role_id uuid,
    status text NOT NULL DEFAULT 'active',
    created_at timestamptz NOT NULL DEFAULT now(),
    updated_at timestamptz NOT NULL DEFAULT now(),
    created_by uuid,
    updated_by uuid,
    version integer NOT NULL DEFAULT 1,
    CONSTRAINT pk_result_hold_rules PRIMARY KEY (id),
    CONSTRAINT uq_result_hold_rules_tenant_id_id UNIQUE (tenant_id, id),
    CONSTRAINT uq_result_hold_rules_match UNIQUE NULLS NOT DISTINCT (tenant_id, branch_id, match_kind,
        match_value),
    CONSTRAINT ck_result_hold_rules_match_kind CHECK (match_kind IN ('test_code', 'category')),
    CONSTRAINT ck_result_hold_rules_status CHECK (status IN ('active', 'inactive')),
    CONSTRAINT ck_result_hold_rules_version CHECK (version >= 1),
    CONSTRAINT ck_result_hold_rules_text CHECK (char_length(match_value) BETWEEN 1 AND 200),
    CONSTRAINT fk_result_hold_rules_branch_id FOREIGN KEY (tenant_id, branch_id) REFERENCES branches
        (tenant_id, id) ON DELETE RESTRICT,
    CONSTRAINT fk_result_hold_rules_notify_role_id FOREIGN KEY (tenant_id, notify_role_id) REFERENCES roles
        (tenant_id, id) ON DELETE RESTRICT
)""",
    """
CREATE TABLE teleconsults (
    id uuid NOT NULL DEFAULT gen_random_uuid(),
    tenant_id uuid NOT NULL DEFAULT current_tenant_id(),
    appointment_id uuid NOT NULL,
    patient_id uuid NOT NULL,
    doctor_id uuid NOT NULL,
    room_name text NOT NULL,
    status text NOT NULL DEFAULT 'scheduled',
    identity_confirmed_at timestamptz,
    age_confirmed_years smallint,
    consent_record_id uuid,
    accompanying_adult_ct bytea,
    enc_key_version smallint,
    checklist_completed_at timestamptz,
    doctor_joined_at timestamptz,
    patient_joined_at timestamptz,
    started_at timestamptz,
    ended_at timestamptz,
    duration_seconds integer,
    recording_enabled boolean NOT NULL DEFAULT false,
    recording_consent_record_id uuid,
    metered_at timestamptz,
    created_at timestamptz NOT NULL DEFAULT now(),
    updated_at timestamptz NOT NULL DEFAULT now(),
    created_by uuid,
    updated_by uuid,
    version integer NOT NULL DEFAULT 1,
    CONSTRAINT pk_teleconsults PRIMARY KEY (id),
    CONSTRAINT uq_teleconsults_tenant_id_id UNIQUE (tenant_id, id),
    CONSTRAINT ck_teleconsults_started CHECK (started_at IS NULL OR checklist_completed_at IS NOT NULL),
    CONSTRAINT ck_teleconsults_recording CHECK (NOT recording_enabled OR recording_consent_record_id IS NOT
        NULL),
    CONSTRAINT ck_teleconsults_status CHECK (status IN ('scheduled', 'checklist_pending', 'waiting',
        'in_progress', 'completed', 'doctor_no_show', 'patient_no_show', 'dropped', 'cancelled')),
    CONSTRAINT ck_teleconsults_numbers CHECK (age_confirmed_years BETWEEN 0 AND 150 AND duration_seconds >=
        0),
    CONSTRAINT ck_teleconsults_enc_key_version CHECK (enc_key_version >= 1 AND (enc_key_version IS NOT NULL
        OR accompanying_adult_ct IS NULL)),
    CONSTRAINT ck_teleconsults_version CHECK (version >= 1),
    CONSTRAINT ck_teleconsults_text CHECK (char_length(room_name) BETWEEN 1 AND 100),
    CONSTRAINT fk_teleconsults_appointment_id FOREIGN KEY (tenant_id, appointment_id) REFERENCES
        appointments (tenant_id, id) ON DELETE RESTRICT,
    CONSTRAINT fk_teleconsults_patient_id FOREIGN KEY (tenant_id, patient_id) REFERENCES patients
        (tenant_id, id) ON DELETE RESTRICT,
    CONSTRAINT fk_teleconsults_doctor_id FOREIGN KEY (tenant_id, doctor_id) REFERENCES doctors (tenant_id,
        id) ON DELETE RESTRICT,
    CONSTRAINT fk_teleconsults_consent_record_id FOREIGN KEY (tenant_id, consent_record_id) REFERENCES
        consent_records (tenant_id, id) ON DELETE RESTRICT,
    CONSTRAINT fk_teleconsults_recording_consent_record_id FOREIGN KEY (tenant_id,
        recording_consent_record_id) REFERENCES consent_records (tenant_id, id) ON DELETE RESTRICT
)""",
    "CREATE UNIQUE INDEX ux_teleconsults_appointment ON teleconsults (tenant_id, appointment_id)",
    "CREATE INDEX ix_teleconsults_doctor ON teleconsults (tenant_id, doctor_id, status)",
    """
CREATE TABLE teleconsult_events (
    id uuid NOT NULL DEFAULT gen_random_uuid(),
    tenant_id uuid NOT NULL DEFAULT current_tenant_id(),
    teleconsult_id uuid NOT NULL,
    event text NOT NULL,
    participant_kind text NOT NULL,
    staff_user_id uuid,
    mode text,
    consent_record_id uuid,
    occurred_at timestamptz NOT NULL,
    provider_event_id text,
    created_at timestamptz NOT NULL DEFAULT now(),
    CONSTRAINT pk_teleconsult_events PRIMARY KEY (id),
    CONSTRAINT uq_teleconsult_events_tenant_id_id UNIQUE (tenant_id, id),
    CONSTRAINT ck_teleconsult_events_event CHECK (event IN ('joined', 'left', 'reconnected',
        'mode_switched', 'consent_given', 'consent_declined', 'recording_started', 'recording_stopped')),
    CONSTRAINT ck_teleconsult_events_mode CHECK ((event = 'mode_switched') = (mode IS NOT NULL)),
    CONSTRAINT ck_teleconsult_events_participant_kind CHECK (participant_kind IN ('patient', 'doctor',
        'accompanying_adult', 'system')),
    CONSTRAINT ck_teleconsult_events_mode_value CHECK (mode IN ('video', 'audio')),
    CONSTRAINT ck_teleconsult_events_text CHECK (char_length(provider_event_id) BETWEEN 1 AND 255),
    CONSTRAINT fk_teleconsult_events_teleconsult_id FOREIGN KEY (tenant_id, teleconsult_id) REFERENCES
        teleconsults (tenant_id, id) ON DELETE RESTRICT,
    CONSTRAINT fk_teleconsult_events_staff_user_id FOREIGN KEY (tenant_id, staff_user_id) REFERENCES
        staff_users (tenant_id, id) ON DELETE RESTRICT,
    CONSTRAINT fk_teleconsult_events_consent_record_id FOREIGN KEY (tenant_id, consent_record_id) REFERENCES
        consent_records (tenant_id, id) ON DELETE RESTRICT
)""",
    "CREATE UNIQUE INDEX ux_teleconsult_events_provider ON teleconsult_events (tenant_id, "
    "provider_event_id) WHERE provider_event_id IS NOT NULL",
    "CREATE INDEX ix_teleconsult_events_tc ON teleconsult_events (tenant_id, teleconsult_id, occurred_at)",
    """
CREATE TABLE prescriptions (
    id uuid NOT NULL DEFAULT gen_random_uuid(),
    tenant_id uuid NOT NULL DEFAULT current_tenant_id(),
    reference text NOT NULL,
    patient_id uuid NOT NULL,
    doctor_id uuid NOT NULL,
    branch_id uuid NOT NULL,
    appointment_id uuid,
    teleconsult_id uuid,
    consult_mode text NOT NULL DEFAULT 'in_person',
    replaces_prescription_id uuid,
    status text NOT NULL DEFAULT 'draft',
    advice_ct bytea,
    enc_key_version smallint,
    signature_tier text NOT NULL,
    verification_code text,
    pdf_document_id uuid,
    issued_at timestamptz,
    cancelled_at timestamptz,
    cancelled_by uuid,
    cancelled_reason text,
    his_writeback_status text NOT NULL DEFAULT 'not_applicable',
    abha_linked_at timestamptz,
    created_at timestamptz NOT NULL DEFAULT now(),
    updated_at timestamptz NOT NULL DEFAULT now(),
    created_by uuid,
    updated_by uuid,
    version integer NOT NULL DEFAULT 1,
    CONSTRAINT pk_prescriptions PRIMARY KEY (id),
    CONSTRAINT uq_prescriptions_tenant_id_id UNIQUE (tenant_id, id),
    CONSTRAINT uq_prescriptions_tenant_id_reference UNIQUE (tenant_id, reference),
    CONSTRAINT ck_prescriptions_cancelled CHECK ((status = 'cancelled') = (cancelled_at IS NOT NULL) AND
        (status <> 'cancelled' OR (cancelled_by IS NOT NULL AND cancelled_reason IS NOT NULL))),
    CONSTRAINT ck_prescriptions_replaces CHECK (replaces_prescription_id IS DISTINCT FROM id),
    CONSTRAINT ck_prescriptions_issued CHECK (status NOT IN ('signed', 'issued') OR verification_code IS NOT
        NULL),
    CONSTRAINT ck_prescriptions_pdf CHECK (status <> 'issued' OR (pdf_document_id IS NOT NULL AND issued_at
        IS NOT NULL)),
    CONSTRAINT ck_prescriptions_consult_mode CHECK (consult_mode IN ('in_person', 'video')),
    CONSTRAINT ck_prescriptions_status CHECK (status IN ('draft', 'ready_to_sign', 'signed', 'issued',
        'cancelled')),
    CONSTRAINT ck_prescriptions_signature_tier CHECK (signature_tier IN ('image_signature', 'dsc', 'esign')),
    CONSTRAINT ck_prescriptions_his_writeback_status CHECK (his_writeback_status IN ('not_applicable',
        'pending', 'done', 'failed')),
    CONSTRAINT ck_prescriptions_enc_key_version CHECK (enc_key_version >= 1 AND (enc_key_version IS NOT NULL
        OR advice_ct IS NULL)),
    CONSTRAINT ck_prescriptions_version CHECK (version >= 1),
    CONSTRAINT ck_prescriptions_text CHECK (char_length(reference) BETWEEN 1 AND 40 AND
        char_length(verification_code) BETWEEN 8 AND 64 AND char_length(cancelled_reason) BETWEEN 1 AND 300),
    CONSTRAINT fk_prescriptions_patient_id FOREIGN KEY (tenant_id, patient_id) REFERENCES patients
        (tenant_id, id) ON DELETE RESTRICT,
    CONSTRAINT fk_prescriptions_doctor_id FOREIGN KEY (tenant_id, doctor_id) REFERENCES doctors (tenant_id,
        id) ON DELETE RESTRICT,
    CONSTRAINT fk_prescriptions_branch_id FOREIGN KEY (tenant_id, branch_id) REFERENCES branches (tenant_id,
        id) ON DELETE RESTRICT,
    CONSTRAINT fk_prescriptions_appointment_id FOREIGN KEY (tenant_id, appointment_id) REFERENCES
        appointments (tenant_id, id) ON DELETE RESTRICT,
    CONSTRAINT fk_prescriptions_teleconsult_id FOREIGN KEY (tenant_id, teleconsult_id) REFERENCES
        teleconsults (tenant_id, id) ON DELETE RESTRICT,
    CONSTRAINT fk_prescriptions_pdf_document_id FOREIGN KEY (tenant_id, pdf_document_id) REFERENCES
        documents (tenant_id, id) ON DELETE RESTRICT,
    CONSTRAINT fk_prescriptions_replaces_prescription_id FOREIGN KEY (tenant_id, replaces_prescription_id)
        REFERENCES prescriptions (tenant_id, id) ON DELETE RESTRICT,
    CONSTRAINT fk_prescriptions_cancelled_by FOREIGN KEY (tenant_id, cancelled_by) REFERENCES staff_users
        (tenant_id, id) ON DELETE RESTRICT
)""",
    "CREATE UNIQUE INDEX ux_prescriptions_replaces ON prescriptions (tenant_id, replaces_prescription_id) "
    "WHERE replaces_prescription_id IS NOT NULL",
    "CREATE UNIQUE INDEX ux_prescriptions_verification_code ON prescriptions (verification_code) WHERE "
    "verification_code IS NOT NULL",
    "CREATE INDEX ix_prescriptions_patient ON prescriptions (tenant_id, patient_id, created_at DESC)",
    """
CREATE TABLE prescription_lines (
    id uuid NOT NULL DEFAULT gen_random_uuid(),
    tenant_id uuid NOT NULL DEFAULT current_tenant_id(),
    prescription_id uuid NOT NULL,
    line_no smallint NOT NULL,
    generic_name text NOT NULL,
    brand_name text,
    strength text,
    dosage_form text,
    dose text NOT NULL,
    frequency_code text NOT NULL,
    duration_days smallint,
    route text,
    instruction_phrase_code text,
    note_ct bytea,
    enc_key_version smallint,
    source text NOT NULL DEFAULT 'manual',
    telemedicine_list text,
    checked_at timestamptz,
    signed_at timestamptz,
    guard_override_reason_ct bytea,
    created_at timestamptz NOT NULL DEFAULT now(),
    updated_at timestamptz NOT NULL DEFAULT now(),
    created_by uuid,
    updated_by uuid,
    version integer NOT NULL DEFAULT 1,
    CONSTRAINT pk_prescription_lines PRIMARY KEY (id),
    CONSTRAINT uq_prescription_lines_tenant_id_id UNIQUE (tenant_id, id),
    CONSTRAINT uq_prescription_lines_no UNIQUE (tenant_id, prescription_id, line_no),
    CONSTRAINT ck_prescription_lines_signed CHECK (signed_at IS NULL OR checked_at IS NOT NULL),
    CONSTRAINT ck_prescription_lines_source CHECK (source IN ('template', 'favourite', 'manual',
        'ai_draft')),
    CONSTRAINT ck_prescription_lines_telemedicine_list CHECK (telemedicine_list ~ '^[a-z0-9_]{1,40}$'),
    CONSTRAINT ck_prescription_lines_numbers CHECK (line_no >= 1 AND duration_days >= 1),
    CONSTRAINT ck_prescription_lines_enc_key_version CHECK (enc_key_version >= 1 AND (enc_key_version IS NOT
        NULL OR num_nonnulls(note_ct, guard_override_reason_ct) = 0)),
    CONSTRAINT ck_prescription_lines_version CHECK (version >= 1),
    CONSTRAINT ck_prescription_lines_text CHECK (char_length(generic_name) BETWEEN 1 AND 200 AND
        char_length(brand_name) BETWEEN 1 AND 200 AND char_length(strength) BETWEEN 1 AND 100 AND
        char_length(dosage_form) BETWEEN 1 AND 100 AND char_length(dose) BETWEEN 1 AND 100 AND
        char_length(frequency_code) BETWEEN 1 AND 40 AND char_length(route) BETWEEN 1 AND 40 AND
        char_length(instruction_phrase_code) BETWEEN 1 AND 200),
    CONSTRAINT fk_prescription_lines_prescription_id FOREIGN KEY (tenant_id, prescription_id) REFERENCES
        prescriptions (tenant_id, id) ON DELETE CASCADE
)""",
    """
CREATE TABLE prescription_signatures (
    id uuid NOT NULL DEFAULT gen_random_uuid(),
    tenant_id uuid NOT NULL DEFAULT current_tenant_id(),
    prescription_id uuid NOT NULL,
    signer_staff_user_id uuid NOT NULL,
    signer_doctor_id uuid NOT NULL,
    tier text NOT NULL,
    reauthenticated_at timestamptz NOT NULL,
    content_sha256 bytea NOT NULL,
    certificate_ref text,
    signature bytea NOT NULL,
    signed_at timestamptz NOT NULL DEFAULT now(),
    created_at timestamptz NOT NULL DEFAULT now(),
    CONSTRAINT pk_prescription_signatures PRIMARY KEY (id),
    CONSTRAINT uq_prescription_signatures_tenant_id_id UNIQUE (tenant_id, id),
    CONSTRAINT ck_prescription_signatures_tier CHECK (tier IN ('image_signature', 'dsc', 'esign')),
    CONSTRAINT ck_prescription_signatures_content_sha256 CHECK (octet_length(content_sha256) = 32),
    CONSTRAINT ck_prescription_signatures_signature CHECK (octet_length(signature) BETWEEN 1 AND 16384),
    CONSTRAINT ck_prescription_signatures_text CHECK (char_length(certificate_ref) BETWEEN 1 AND 255),
    CONSTRAINT fk_prescription_signatures_prescription_id FOREIGN KEY (tenant_id, prescription_id)
        REFERENCES prescriptions (tenant_id, id) ON DELETE RESTRICT,
    CONSTRAINT fk_prescription_signatures_signer_staff_user_id FOREIGN KEY (tenant_id, signer_staff_user_id)
        REFERENCES staff_users (tenant_id, id) ON DELETE RESTRICT,
    CONSTRAINT fk_prescription_signatures_signer_doctor_id FOREIGN KEY (tenant_id, signer_doctor_id)
        REFERENCES doctors (tenant_id, id) ON DELETE RESTRICT
)""",
    "CREATE INDEX ix_prescription_signatures_rx ON prescription_signatures (tenant_id, prescription_id)",
    """
CREATE TABLE reports (
    id uuid NOT NULL DEFAULT gen_random_uuid(),
    tenant_id uuid NOT NULL DEFAULT current_tenant_id(),
    patient_id uuid NOT NULL,
    branch_id uuid NOT NULL,
    appointment_id uuid,
    ordering_doctor_id uuid,
    source text NOT NULL,
    external_ref text,
    test_code text,
    category text NOT NULL,
    title_ct bytea NOT NULL,
    enc_key_version smallint NOT NULL,
    ordered_at timestamptz,
    diagnostic_started_at timestamptz,
    diagnostic_wait_started_at timestamptz,
    diagnostic_wait_basis text,
    encounter_class text NOT NULL DEFAULT 'unknown',
    is_critical boolean NOT NULL DEFAULT false,
    status text NOT NULL DEFAULT 'received',
    hold_rule_id uuid,
    released_by uuid,
    released_at timestamptz,
    document_id uuid NOT NULL,
    abha_linked_at timestamptz,
    created_at timestamptz NOT NULL DEFAULT now(),
    updated_at timestamptz NOT NULL DEFAULT now(),
    created_by uuid,
    updated_by uuid,
    version integer NOT NULL DEFAULT 1,
    CONSTRAINT pk_reports PRIMARY KEY (id),
    CONSTRAINT uq_reports_tenant_id_id UNIQUE (tenant_id, id),
    CONSTRAINT ck_reports_hold CHECK (status <> 'held' OR hold_rule_id IS NOT NULL OR is_critical),
    CONSTRAINT ck_reports_kpi23 CHECK ((diagnostic_wait_started_at IS NULL) = (diagnostic_wait_basis IS
        NULL) AND (diagnostic_wait_basis IS NULL OR diagnostic_wait_basis IN ('appointment', 'arrival')) AND
        encounter_class IN ('outpatient', 'inpatient', 'emergency', 'unknown')),
    CONSTRAINT ck_reports_release CHECK (status <> 'released' OR (hold_rule_id IS NULL AND NOT is_critical)
        OR released_by IS NOT NULL),
    CONSTRAINT ck_reports_source CHECK (source IN ('his', 'lis', 'ris', 'staff_upload')),
    CONSTRAINT ck_reports_category CHECK (category IN ('lab', 'radiology', 'other')),
    CONSTRAINT ck_reports_status CHECK (status IN ('received', 'held', 'released', 'withdrawn')),
    CONSTRAINT ck_reports_enc_key_version CHECK (enc_key_version >= 1),
    CONSTRAINT ck_reports_version CHECK (version >= 1),
    CONSTRAINT ck_reports_text CHECK (char_length(external_ref) BETWEEN 1 AND 255 AND char_length(test_code)
        BETWEEN 1 AND 100),
    CONSTRAINT fk_reports_patient_id FOREIGN KEY (tenant_id, patient_id) REFERENCES patients (tenant_id, id)
        ON DELETE RESTRICT,
    CONSTRAINT fk_reports_branch_id FOREIGN KEY (tenant_id, branch_id) REFERENCES branches (tenant_id, id)
        ON DELETE RESTRICT,
    CONSTRAINT fk_reports_appointment_id FOREIGN KEY (tenant_id, appointment_id) REFERENCES appointments
        (tenant_id, id) ON DELETE RESTRICT,
    CONSTRAINT fk_reports_hold_rule_id FOREIGN KEY (tenant_id, hold_rule_id) REFERENCES result_hold_rules
        (tenant_id, id) ON DELETE RESTRICT,
    CONSTRAINT fk_reports_released_by FOREIGN KEY (tenant_id, released_by) REFERENCES staff_users
        (tenant_id, id) ON DELETE RESTRICT,
    CONSTRAINT fk_reports_document_id FOREIGN KEY (tenant_id, document_id) REFERENCES documents (tenant_id,
        id) ON DELETE RESTRICT,
    CONSTRAINT fk_reports_ordering_doctor_id FOREIGN KEY (tenant_id, ordering_doctor_id) REFERENCES doctors
        (tenant_id, id) ON DELETE RESTRICT
)""",
    "CREATE UNIQUE INDEX ux_reports_external ON reports (tenant_id, source, external_ref) WHERE "
    "external_ref IS NOT NULL",
    "CREATE INDEX ix_reports_patient ON reports (tenant_id, patient_id, created_at DESC)",
    "CREATE INDEX ix_reports_held ON reports (tenant_id, branch_id, created_at) WHERE status = 'held'",
    "CREATE INDEX ix_reports_held_doctor ON reports (tenant_id, ordering_doctor_id, created_at) WHERE "
    "status = 'held'",
    """
CREATE TABLE document_deliveries (
    id uuid NOT NULL DEFAULT gen_random_uuid(),
    tenant_id uuid NOT NULL DEFAULT current_tenant_id(),
    document_id uuid NOT NULL,
    patient_id uuid NOT NULL,
    recipient_kind text NOT NULL,
    account_holder_id uuid,
    partner_pharmacy_id uuid,
    channel text NOT NULL,
    delivery_mode text NOT NULL DEFAULT 'otp_link',
    link_token_hash bytea,
    link_expires_at timestamptz,
    consent_record_id uuid,
    notification_id uuid,
    status text NOT NULL DEFAULT 'pending',
    first_opened_at timestamptz,
    open_count integer NOT NULL DEFAULT 0,
    error_code text,
    created_at timestamptz NOT NULL DEFAULT now(),
    updated_at timestamptz NOT NULL DEFAULT now(),
    created_by uuid,
    updated_by uuid,
    version integer NOT NULL DEFAULT 1,
    CONSTRAINT pk_document_deliveries PRIMARY KEY (id),
    CONSTRAINT uq_document_deliveries_tenant_id_id UNIQUE (tenant_id, id),
    CONSTRAINT ck_document_deliveries_recipient CHECK ((recipient_kind = 'account_holder') =
        (account_holder_id IS NOT NULL) AND (recipient_kind = 'pharmacy') = (partner_pharmacy_id IS NOT
        NULL)),
    CONSTRAINT ck_document_deliveries_pharmacy_consent CHECK (recipient_kind <> 'pharmacy' OR
        consent_record_id IS NOT NULL),
    CONSTRAINT ck_document_deliveries_link CHECK (delivery_mode <> 'otp_link' OR (link_token_hash IS NOT
        NULL AND link_expires_at IS NOT NULL)),
    CONSTRAINT ck_document_deliveries_recipient_kind CHECK (recipient_kind IN ('account_holder', 'pharmacy',
        'his', 'abha')),
    CONSTRAINT ck_document_deliveries_channel CHECK (channel IN ('whatsapp', 'sms', 'email', 'web', 'his',
        'abdm')),
    CONSTRAINT ck_document_deliveries_delivery_mode CHECK (delivery_mode IN ('otp_link', 'pdf')),
    CONSTRAINT ck_document_deliveries_status CHECK (status IN ('pending', 'sent', 'delivered', 'opened',
        'failed', 'expired', 'revoked')),
    CONSTRAINT ck_document_deliveries_link_token_hash CHECK (octet_length(link_token_hash) = 32),
    CONSTRAINT ck_document_deliveries_open_count CHECK (open_count >= 0),
    CONSTRAINT ck_document_deliveries_version CHECK (version >= 1),
    CONSTRAINT ck_document_deliveries_text CHECK (char_length(error_code) BETWEEN 1 AND 100),
    CONSTRAINT fk_document_deliveries_document_id FOREIGN KEY (tenant_id, document_id) REFERENCES documents
        (tenant_id, id) ON DELETE RESTRICT,
    CONSTRAINT fk_document_deliveries_patient_id FOREIGN KEY (tenant_id, patient_id) REFERENCES patients
        (tenant_id, id) ON DELETE RESTRICT,
    CONSTRAINT fk_document_deliveries_account_holder_id FOREIGN KEY (tenant_id, account_holder_id)
        REFERENCES account_holders (tenant_id, id) ON DELETE RESTRICT,
    CONSTRAINT fk_document_deliveries_partner_pharmacy_id FOREIGN KEY (tenant_id, partner_pharmacy_id)
        REFERENCES partner_pharmacies (tenant_id, id) ON DELETE RESTRICT,
    CONSTRAINT fk_document_deliveries_consent_record_id FOREIGN KEY (tenant_id, consent_record_id)
        REFERENCES consent_records (tenant_id, id) ON DELETE RESTRICT,
    CONSTRAINT fk_document_deliveries_notification_id FOREIGN KEY (tenant_id, notification_id) REFERENCES
        notifications (tenant_id, id) ON DELETE RESTRICT
)""",
    "CREATE UNIQUE INDEX ux_document_deliveries_link ON document_deliveries (link_token_hash) WHERE "
    "link_token_hash IS NOT NULL",
    "CREATE INDEX ix_document_deliveries_document ON document_deliveries (tenant_id, document_id)",
    """
CREATE TABLE journey_templates (
    id uuid NOT NULL DEFAULT gen_random_uuid(),
    tenant_id uuid NOT NULL DEFAULT current_tenant_id(),
    code text NOT NULL,
    name text NOT NULL,
    trigger text NOT NULL,
    department_id uuid,
    version_no integer NOT NULL,
    steps_doc jsonb NOT NULL,
    rules_doc jsonb NOT NULL,
    response_targets_doc jsonb NOT NULL,
    status text NOT NULL DEFAULT 'draft',
    approved_by uuid,
    approved_at timestamptz,
    created_at timestamptz NOT NULL DEFAULT now(),
    updated_at timestamptz NOT NULL DEFAULT now(),
    created_by uuid,
    updated_by uuid,
    version integer NOT NULL DEFAULT 1,
    CONSTRAINT pk_journey_templates PRIMARY KEY (id),
    CONSTRAINT uq_journey_templates_tenant_id_id UNIQUE (tenant_id, id),
    CONSTRAINT uq_journey_templates_version UNIQUE (tenant_id, code, version_no),
    CONSTRAINT ck_journey_templates_approval CHECK (status <> 'approved' OR (approved_by IS NOT NULL AND
        approved_at IS NOT NULL)),
    CONSTRAINT ck_journey_templates_targets CHECK (status <> 'approved' OR (response_targets_doc ? 'red' AND
        response_targets_doc ? 'amber')),
    CONSTRAINT ck_journey_templates_code CHECK (code ~ '^[a-z0-9_]{1,40}$'),
    CONSTRAINT ck_journey_templates_trigger CHECK (trigger IN ('discharge', 'opd_visit')),
    CONSTRAINT ck_journey_templates_steps_doc CHECK (octet_length(steps_doc::text) <= 65536),
    CONSTRAINT ck_journey_templates_rules_doc CHECK (octet_length(rules_doc::text) <= 65536),
    CONSTRAINT ck_journey_templates_response_targets_doc CHECK (octet_length(response_targets_doc::text) <=
        65536),
    CONSTRAINT ck_journey_templates_status CHECK (status IN ('draft', 'pending_approval', 'approved',
        'retired')),
    CONSTRAINT ck_journey_templates_version_no CHECK (version_no >= 1),
    CONSTRAINT ck_journey_templates_version CHECK (version >= 1),
    CONSTRAINT ck_journey_templates_text CHECK (char_length(name) BETWEEN 1 AND 120),
    CONSTRAINT fk_journey_templates_department_id FOREIGN KEY (tenant_id, department_id) REFERENCES
        departments (tenant_id, id) ON DELETE RESTRICT,
    CONSTRAINT fk_journey_templates_approved_by FOREIGN KEY (tenant_id, approved_by) REFERENCES staff_users
        (tenant_id, id) ON DELETE RESTRICT
)""",
    "CREATE UNIQUE INDEX ux_journey_templates_approved ON journey_templates (tenant_id, code) WHERE status "
    "= 'approved'",
    """
CREATE TABLE journeys (
    id uuid NOT NULL DEFAULT gen_random_uuid(),
    tenant_id uuid NOT NULL DEFAULT current_tenant_id(),
    journey_template_id uuid NOT NULL,
    patient_id uuid NOT NULL,
    account_holder_id uuid NOT NULL,
    appointment_id uuid,
    prescription_id uuid,
    med_reminder_times time[],
    source text NOT NULL,
    consent_record_id uuid NOT NULL,
    locale text NOT NULL,
    status text NOT NULL DEFAULT 'active',
    enrolled_by uuid,
    stopped_reason text,
    created_at timestamptz NOT NULL DEFAULT now(),
    updated_at timestamptz NOT NULL DEFAULT now(),
    created_by uuid,
    updated_by uuid,
    version integer NOT NULL DEFAULT 1,
    CONSTRAINT pk_journeys PRIMARY KEY (id),
    CONSTRAINT uq_journeys_tenant_id_id UNIQUE (tenant_id, id),
    CONSTRAINT ck_journeys_med_times CHECK (med_reminder_times IS NULL OR cardinality(med_reminder_times)
        BETWEEN 1 AND 6),
    CONSTRAINT ck_journeys_source CHECK (source IN ('discharge', 'opd_visit', 'staff')),
    CONSTRAINT ck_journeys_status CHECK (status IN ('active', 'completed', 'stopped', 'opted_out')),
    CONSTRAINT ck_journeys_version CHECK (version >= 1),
    CONSTRAINT ck_journeys_text CHECK (char_length(locale) BETWEEN 2 AND 35 AND char_length(stopped_reason)
        BETWEEN 1 AND 500),
    CONSTRAINT fk_journeys_journey_template_id FOREIGN KEY (tenant_id, journey_template_id) REFERENCES
        journey_templates (tenant_id, id) ON DELETE RESTRICT,
    CONSTRAINT fk_journeys_patient_id FOREIGN KEY (tenant_id, patient_id) REFERENCES patients (tenant_id,
        id) ON DELETE RESTRICT,
    CONSTRAINT fk_journeys_account_holder_id FOREIGN KEY (tenant_id, account_holder_id) REFERENCES
        account_holders (tenant_id, id) ON DELETE RESTRICT,
    CONSTRAINT fk_journeys_appointment_id FOREIGN KEY (tenant_id, appointment_id) REFERENCES appointments
        (tenant_id, id) ON DELETE RESTRICT,
    CONSTRAINT fk_journeys_prescription_id FOREIGN KEY (tenant_id, prescription_id) REFERENCES prescriptions
        (tenant_id, id) ON DELETE RESTRICT,
    CONSTRAINT fk_journeys_consent_record_id FOREIGN KEY (tenant_id, consent_record_id) REFERENCES
        consent_records (tenant_id, id) ON DELETE RESTRICT
)""",
    "CREATE INDEX ix_journeys_patient ON journeys (tenant_id, patient_id, status)",
    """
CREATE TABLE journey_steps (
    id uuid NOT NULL DEFAULT gen_random_uuid(),
    tenant_id uuid NOT NULL DEFAULT current_tenant_id(),
    journey_id uuid NOT NULL,
    step_no smallint NOT NULL,
    kind text NOT NULL,
    due_at timestamptz NOT NULL,
    status text NOT NULL DEFAULT 'scheduled',
    notification_id uuid,
    response_ct bytea,
    enc_key_version smallint,
    responded_at timestamptz,
    rule_outcome text,
    created_at timestamptz NOT NULL DEFAULT now(),
    updated_at timestamptz NOT NULL DEFAULT now(),
    created_by uuid,
    updated_by uuid,
    version integer NOT NULL DEFAULT 1,
    CONSTRAINT pk_journey_steps PRIMARY KEY (id),
    CONSTRAINT uq_journey_steps_tenant_id_id UNIQUE (tenant_id, id),
    CONSTRAINT uq_journey_steps_no UNIQUE (tenant_id, journey_id, step_no),
    CONSTRAINT ck_journey_steps_kind CHECK (kind IN ('instruction', 'follow_up_offer', 'medicine_reminder',
        'check_in')),
    CONSTRAINT ck_journey_steps_status CHECK (status IN ('scheduled', 'sent', 'answered', 'skipped',
        'failed', 'cancelled')),
    CONSTRAINT ck_journey_steps_rule_outcome CHECK (rule_outcome IN ('ok', 'amber', 'red')),
    CONSTRAINT ck_journey_steps_step_no CHECK (step_no >= 1),
    CONSTRAINT ck_journey_steps_enc_key_version CHECK (enc_key_version >= 1 AND (enc_key_version IS NOT NULL
        OR response_ct IS NULL)),
    CONSTRAINT ck_journey_steps_version CHECK (version >= 1),
    CONSTRAINT fk_journey_steps_journey_id FOREIGN KEY (tenant_id, journey_id) REFERENCES journeys
        (tenant_id, id) ON DELETE CASCADE,
    CONSTRAINT fk_journey_steps_notification_id FOREIGN KEY (tenant_id, notification_id) REFERENCES
        notifications (tenant_id, id) ON DELETE RESTRICT
)""",
    "CREATE INDEX ix_journey_steps_due ON journey_steps (due_at) WHERE status = 'scheduled'",
    """
CREATE TABLE journey_flags (
    id uuid NOT NULL DEFAULT gen_random_uuid(),
    tenant_id uuid NOT NULL DEFAULT current_tenant_id(),
    kind text NOT NULL DEFAULT 'warning_sign',
    source text NOT NULL DEFAULT 'rule',
    model_version text,
    journey_id uuid,
    journey_step_id uuid,
    patient_id uuid NOT NULL,
    severity text NOT NULL,
    rule_code text,
    status text NOT NULL DEFAULT 'open',
    respond_by timestamptz NOT NULL,
    assigned_staff_user_id uuid,
    escalation_level smallint NOT NULL DEFAULT 0,
    acknowledged_at timestamptz,
    closed_at timestamptz,
    outcome_ct bytea,
    enc_key_version smallint,
    created_at timestamptz NOT NULL DEFAULT now(),
    updated_at timestamptz NOT NULL DEFAULT now(),
    created_by uuid,
    updated_by uuid,
    version integer NOT NULL DEFAULT 1,
    CONSTRAINT pk_journey_flags PRIMARY KEY (id),
    CONSTRAINT uq_journey_flags_tenant_id_id UNIQUE (tenant_id, id),
    CONSTRAINT ck_journey_flags_kind CHECK (kind IN ('warning_sign', 'unreachable', 'consent_needed',
        'incomplete_discharge_data', 'patient_question') AND source IN ('rule', 'ai', 'system')),
    CONSTRAINT ck_journey_flags_links CHECK ((kind = 'consent_needed' OR journey_id IS NOT NULL) AND (kind
        <> 'warning_sign' OR journey_step_id IS NOT NULL)),
    CONSTRAINT ck_journey_flags_source CHECK ((source <> 'rule' OR rule_code IS NOT NULL) AND (source <>
        'ai' OR model_version IS NOT NULL)),
    CONSTRAINT ck_journey_flags_severity CHECK (severity IN ('red', 'amber')),
    CONSTRAINT ck_journey_flags_rule_code CHECK (rule_code ~ '^[a-z0-9_]{1,40}$'),
    CONSTRAINT ck_journey_flags_status CHECK (status IN ('open', 'acknowledged', 'contacted', 'escalated',
        'closed')),
    CONSTRAINT ck_journey_flags_escalation_level CHECK (escalation_level >= 0),
    CONSTRAINT ck_journey_flags_enc_key_version CHECK (enc_key_version >= 1 AND (enc_key_version IS NOT NULL
        OR outcome_ct IS NULL)),
    CONSTRAINT ck_journey_flags_version CHECK (version >= 1),
    CONSTRAINT ck_journey_flags_text CHECK (char_length(model_version) BETWEEN 1 AND 100),
    CONSTRAINT fk_journey_flags_journey_id FOREIGN KEY (tenant_id, journey_id) REFERENCES journeys
        (tenant_id, id) ON DELETE RESTRICT,
    CONSTRAINT fk_journey_flags_journey_step_id FOREIGN KEY (tenant_id, journey_step_id) REFERENCES
        journey_steps (tenant_id, id) ON DELETE RESTRICT,
    CONSTRAINT fk_journey_flags_patient_id FOREIGN KEY (tenant_id, patient_id) REFERENCES patients
        (tenant_id, id) ON DELETE RESTRICT,
    CONSTRAINT fk_journey_flags_assigned_staff_user_id FOREIGN KEY (tenant_id, assigned_staff_user_id)
        REFERENCES staff_users (tenant_id, id) ON DELETE RESTRICT
)""",
    "CREATE INDEX ix_journey_flags_queue ON journey_flags (tenant_id, status, severity, respond_by) WHERE "
    "status IN ('open', 'acknowledged', 'escalated')",
)


GUARD_DDL = (
    """
CREATE FUNCTION {s}.guard_prescription() RETURNS trigger LANGUAGE plpgsql SET search_path = '' AS $guard$
DECLARE
    free text[] := ARRAY['status', 'cancelled_at', 'cancelled_by', 'cancelled_reason', 'his_writeback_status',
        'abha_linked_at', 'updated_at', 'updated_by', 'version'];
BEGIN
    IF TG_OP = 'INSERT' THEN
        IF NEW.status NOT IN ('draft', 'ready_to_sign') THEN
            RAISE EXCEPTION USING ERRCODE = '23514', CONSTRAINT = 'prescriptions_sign_guard',
                MESSAGE = 'a prescription is written as a draft and signed afterwards';
        END IF;
        RETURN NEW;
    END IF;
    IF TG_OP = 'DELETE' THEN
        IF OLD.status IN ('signed', 'issued', 'cancelled') THEN
            RAISE EXCEPTION USING ERRCODE = '23514', CONSTRAINT = 'prescriptions_sign_guard',
                MESSAGE = 'a signed or cancelled prescription is kept';
        END IF;
        RETURN OLD;
    END IF;
    IF OLD.status IN ('signed', 'issued', 'cancelled') THEN
        IF OLD.status = 'signed' THEN
            free := free || ARRAY['pdf_document_id', 'issued_at'];
        END IF;
        IF (to_jsonb(NEW) - free) IS DISTINCT FROM (to_jsonb(OLD) - free)
            OR NOT (NEW.status = OLD.status OR NEW.status = 'cancelled'
                OR (OLD.status = 'signed' AND NEW.status = 'issued'))
            OR (OLD.status = 'cancelled' AND (NEW.cancelled_at, NEW.cancelled_by, NEW.cancelled_reason)
                IS DISTINCT FROM (OLD.cancelled_at, OLD.cancelled_by, OLD.cancelled_reason)) THEN
            RAISE EXCEPTION USING ERRCODE = '23514', CONSTRAINT = 'prescriptions_sign_guard',
                MESSAGE = 'a signed prescription only moves on to issued or cancelled';
        END IF;
    ELSIF NEW.status IN ('signed', 'issued') AND EXISTS (
        SELECT FROM {s}.prescription_lines l
        WHERE l.tenant_id = NEW.tenant_id AND l.prescription_id = NEW.id
            AND (l.checked_at IS NULL OR l.signed_at IS NULL)
    ) THEN
        RAISE EXCEPTION USING ERRCODE = '23514', CONSTRAINT = 'prescriptions_sign_guard',
            MESSAGE = 'every line is checked and signed before the prescription';
    END IF;
    RETURN NEW;
END $guard$
""",
    """
CREATE FUNCTION {s}.guard_prescription_line() RETURNS trigger LANGUAGE plpgsql SET search_path = ''
AS $guard$
DECLARE
    state text;
BEGIN
    IF TG_OP <> 'DELETE' THEN
        SELECT p.status INTO state FROM {s}.prescriptions p
            WHERE p.tenant_id = NEW.tenant_id AND p.id = NEW.prescription_id FOR SHARE;
        IF state IN ('signed', 'issued', 'cancelled') THEN
            RAISE EXCEPTION USING ERRCODE = '23514', CONSTRAINT = 'prescription_lines_sign_guard',
                MESSAGE = 'the lines of a signed or cancelled prescription do not change';
        END IF;
    END IF;
    IF TG_OP <> 'INSERT' THEN
        SELECT p.status INTO state FROM {s}.prescriptions p
            WHERE p.tenant_id = OLD.tenant_id AND p.id = OLD.prescription_id FOR SHARE;
        IF state IN ('signed', 'issued', 'cancelled') THEN
            RAISE EXCEPTION USING ERRCODE = '23514', CONSTRAINT = 'prescription_lines_sign_guard',
                MESSAGE = 'the lines of a signed or cancelled prescription do not change';
        END IF;
        IF TG_OP = 'DELETE' THEN
            RETURN OLD;
        END IF;
    END IF;
    RETURN NEW;
END $guard$
""",
    "REVOKE ALL ON FUNCTION {s}.guard_prescription(), {s}.guard_prescription_line() FROM PUBLIC",
    "CREATE TRIGGER prescriptions_sign_guard BEFORE INSERT OR UPDATE OR DELETE ON prescriptions "
    "FOR EACH ROW EXECUTE FUNCTION {s}.guard_prescription()",
    "CREATE TRIGGER prescription_lines_sign_guard BEFORE INSERT OR UPDATE OR DELETE ON prescription_lines "
    "FOR EACH ROW EXECUTE FUNCTION {s}.guard_prescription_line()",
)


def _add_message_key(steps: Steps, where: Target) -> None:
    key = MESSAGE_KEY
    partitions = list(
        op.get_bind()
        .execute(
            text(
                "SELECT c.relname FROM pg_inherits i JOIN pg_class c ON c.oid = i.inhrelid "
                "WHERE i.inhparent = to_regclass(:parent) ORDER BY 1"
            ),
            {"parent": f"{where.schema}.{key.table}"},
        )
        .scalars()
    )
    readers = (key.table, key.parent, *partitions)
    checked(*readers)
    steps.run(
        f"added {key.name}",
        *(
            f"CREATE POLICY {VALIDATION_POLICY} ON {table} AS PERMISSIVE FOR SELECT TO {OWNER} USING (true)"
            for table in readers
        ),
        f"ALTER TABLE {key.table} ADD CONSTRAINT {key.name} FOREIGN KEY ({', '.join(key.columns)}) "
        f"REFERENCES {key.parent} ({', '.join(key.parent_columns)}) ON DELETE {key.on_delete}",
        *(f"DROP POLICY {VALIDATION_POLICY} ON {table}" for table in readers),
    )


def upgrade() -> None:
    where = target()
    create_tables(where, TABLE_DDL, TABLES, append_only=APPEND_ONLY)
    run_together(statement.format(s=where.schema) for statement in GUARD_DDL)
    steps = Steps(revision, "upgrade", where)
    steps.add_foreign_keys(DOCUMENT_KEYS)
    _add_message_key(steps, where)
    steps.report()


def downgrade() -> None:
    where = target()
    op.execute(f"SET LOCAL lock_timeout = '{LOCK_TIMEOUT}'")
    run_together(
        f"ALTER TABLE {key.table} DROP CONSTRAINT IF EXISTS {key.name}"
        for key in (*DOCUMENT_KEYS, MESSAGE_KEY)
    )
    drop_tables(revision, TABLES)
    run_together(f"DROP FUNCTION IF EXISTS {where.schema}.{name}()" for name in GUARD_FUNCTIONS)
