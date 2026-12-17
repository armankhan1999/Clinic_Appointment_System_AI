"""Engagement: surveys, complaints and corrective actions, enquiries, referral partners and the Phase 2
columns of reminders (data LLD 3.11, 4.1 rules M-3 to M-5, M-11 to M-13, M-15; epics E14, E18, E22).

Expand revision for release R1, run as clinic_migrator with search_path set to the tenant schema (env.py).

1. reminders holds rows, so its part runs step by step under the mark of clinic.db.unfinished: four nullable
   columns with their checks and the key to notifications, reminder steps in minutes as well as hours, and the
   index for a tenant's reminders by time. The key on (appointment_id, type), which a worker claims, stays.
2. The new tables are born final (rule M-11) in the transaction that writes the version row, with the foreign
   key of legal_holds.complaint_id (0022). survey_responses, survey_response_exclusions and complaint_events
   are append-only (template T5).

No table here has a place for money paid to a referral partner: the rules of the National Medical
Commission forbid it (E12-S08).

referrals.letter_document_id gets its foreign key in 0024, which creates documents (rule M-15).

Downgrade: refuses, with counts only, while the new tables or columns hold data (rule M-12; overridden with
-x allow_data_loss=0023), and always while a reminder has a step that Phase 1 does not know.

Revision ID: 0023
Revises: 0022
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
from steps import Steps, tenant_key

revision: str = "0023"
down_revision: str | None = "0022"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None
PHASE = "expand"

REMINDER_COLUMNS = (
    "ADD COLUMN IF NOT EXISTS channel text",
    "ADD COLUMN IF NOT EXISTS notification_id uuid",
    "ADD COLUMN IF NOT EXISTS patient_action text",
    "ADD COLUMN IF NOT EXISTS action_at timestamptz",
)
NEW_REMINDER_COLUMNS = tuple(clause.split()[5] for clause in REMINDER_COLUMNS)
REMINDER_COLUMNS_IN_USE = " OR ".join(f"{column} IS NOT NULL" for column in NEW_REMINDER_COLUMNS)
REMINDER_CHECKS = {
    "ck_reminders_channel": ("reminders", "CHECK (channel IN ('whatsapp', 'sms', 'voice'))"),
    "ck_reminders_patient_action": (
        "reminders",
        "CHECK (patient_action IN ('confirmed', 'reschedule_requested', 'cancelled') "
        "OR (type = 'call' AND patient_action IN ('rescheduled', 'unreachable', 'call_failed')))",
    ),
}
WIDER_TYPE = {
    "ck_reminders_type": (
        "reminders",
        "CHECK (type ~ '^([0-9]{1,3}h|[0-9]{1,5}m)$' OR type = 'call')",
    )
}
PHASE1_TYPE = {"ck_reminders_type": ("reminders", "CHECK (type IN ('24h', '2h'))")}
NOTIFICATION = tenant_key("reminders", "notification_id", "notifications")
COMPLAINT = tenant_key("legal_holds", "complaint_id", "complaints")

TABLES = (
    "surveys", "survey_invitations", "survey_responses", "survey_response_exclusions", "capa_actions",
    "complaints", "complaint_events", "complaint_tag_agreement", "enquiries", "enquiry_links",
    "referral_partners", "referrals",
)  # fmt: skip
APPEND_ONLY = ("survey_responses", "survey_response_exclusions", "complaint_events")
TABLE_DDL = (
    """
CREATE TABLE surveys (
    id uuid NOT NULL DEFAULT gen_random_uuid(),
    tenant_id uuid NOT NULL DEFAULT current_tenant_id(),
    kind text NOT NULL DEFAULT 'post_visit',
    version_no integer NOT NULL,
    questions_doc jsonb NOT NULL,
    delay_hours smallint NOT NULL DEFAULT 2,
    status text NOT NULL DEFAULT 'draft',
    created_at timestamptz NOT NULL DEFAULT now(),
    updated_at timestamptz NOT NULL DEFAULT now(),
    created_by uuid,
    updated_by uuid,
    version integer NOT NULL DEFAULT 1,
    CONSTRAINT pk_surveys PRIMARY KEY (id),
    CONSTRAINT uq_surveys_tenant_id_id UNIQUE (tenant_id, id),
    CONSTRAINT uq_surveys_version UNIQUE (tenant_id, kind, version_no),
    CONSTRAINT ck_surveys_kind CHECK (kind IN ('post_visit', 'post_teleconsult')),
    CONSTRAINT ck_surveys_questions_doc CHECK (octet_length(questions_doc::text) <= 65536),
    CONSTRAINT ck_surveys_status CHECK (status IN ('draft', 'active', 'retired')),
    CONSTRAINT ck_surveys_numbers CHECK (version_no >= 1 AND delay_hours >= 0),
    CONSTRAINT ck_surveys_version CHECK (version >= 1)
)""",
    "CREATE UNIQUE INDEX ux_surveys_active ON surveys (tenant_id, kind) WHERE status = 'active'",
    """
CREATE TABLE survey_invitations (
    id uuid NOT NULL DEFAULT gen_random_uuid(),
    tenant_id uuid NOT NULL DEFAULT current_tenant_id(),
    survey_id uuid NOT NULL,
    appointment_id uuid NOT NULL,
    patient_id uuid NOT NULL,
    account_holder_id uuid NOT NULL,
    token_hash bytea NOT NULL,
    status text NOT NULL DEFAULT 'scheduled',
    sent_at timestamptz,
    reminder_sent_at timestamptz,
    expires_at timestamptz NOT NULL,
    created_at timestamptz NOT NULL DEFAULT now(),
    updated_at timestamptz NOT NULL DEFAULT now(),
    created_by uuid,
    updated_by uuid,
    version integer NOT NULL DEFAULT 1,
    CONSTRAINT pk_survey_invitations PRIMARY KEY (id),
    CONSTRAINT uq_survey_invitations_tenant_id_id UNIQUE (tenant_id, id),
    CONSTRAINT uq_survey_invitations_token_hash UNIQUE (token_hash),
    CONSTRAINT ck_survey_invitations_status CHECK (status IN ('scheduled', 'sent', 'responded', 'expired',
        'skipped')),
    CONSTRAINT ck_survey_invitations_token_hash CHECK (octet_length(token_hash) = 32),
    CONSTRAINT ck_survey_invitations_version CHECK (version >= 1),
    CONSTRAINT fk_survey_invitations_survey_id FOREIGN KEY (tenant_id, survey_id) REFERENCES surveys
        (tenant_id, id) ON DELETE RESTRICT,
    CONSTRAINT fk_survey_invitations_appointment_id FOREIGN KEY (tenant_id, appointment_id) REFERENCES
        appointments (tenant_id, id) ON DELETE RESTRICT,
    CONSTRAINT fk_survey_invitations_patient_id FOREIGN KEY (tenant_id, patient_id) REFERENCES patients
        (tenant_id, id) ON DELETE RESTRICT,
    CONSTRAINT fk_survey_invitations_account_holder_id FOREIGN KEY (tenant_id, account_holder_id) REFERENCES
        account_holders (tenant_id, id) ON DELETE RESTRICT
)""",
    "CREATE UNIQUE INDEX ux_survey_invitations_appointment ON survey_invitations (tenant_id, appointment_id)",
    """
CREATE TABLE survey_responses (
    id uuid NOT NULL DEFAULT gen_random_uuid(),
    tenant_id uuid NOT NULL DEFAULT current_tenant_id(),
    survey_invitation_id uuid NOT NULL,
    appointment_id uuid NOT NULL,
    branch_id uuid NOT NULL,
    department_id uuid,
    doctor_id uuid NOT NULL,
    nps smallint,
    doctor_rating smallint,
    answers_doc jsonb NOT NULL DEFAULT '{}',
    comment_ct bytea,
    enc_key_version smallint,
    created_at timestamptz NOT NULL DEFAULT now(),
    CONSTRAINT pk_survey_responses PRIMARY KEY (id),
    CONSTRAINT uq_survey_responses_tenant_id_id UNIQUE (tenant_id, id),
    CONSTRAINT ck_survey_responses_scales CHECK ((nps IS NULL OR nps BETWEEN 0 AND 10) AND (doctor_rating IS
        NULL OR doctor_rating BETWEEN 1 AND 5)),
    CONSTRAINT ck_survey_responses_answers_doc CHECK (octet_length(answers_doc::text) <= 65536),
    CONSTRAINT ck_survey_responses_enc_key_version CHECK (enc_key_version >= 1 AND (enc_key_version IS NOT
        NULL OR comment_ct IS NULL)),
    CONSTRAINT fk_survey_responses_survey_invitation_id FOREIGN KEY (tenant_id, survey_invitation_id)
        REFERENCES survey_invitations (tenant_id, id) ON DELETE RESTRICT,
    CONSTRAINT fk_survey_responses_appointment_id FOREIGN KEY (tenant_id, appointment_id) REFERENCES
        appointments (tenant_id, id) ON DELETE RESTRICT,
    CONSTRAINT fk_survey_responses_branch_id FOREIGN KEY (tenant_id, branch_id) REFERENCES branches
        (tenant_id, id) ON DELETE RESTRICT,
    CONSTRAINT fk_survey_responses_department_id FOREIGN KEY (tenant_id, department_id) REFERENCES
        departments (tenant_id, id) ON DELETE RESTRICT,
    CONSTRAINT fk_survey_responses_doctor_id FOREIGN KEY (tenant_id, doctor_id) REFERENCES doctors
        (tenant_id, id) ON DELETE RESTRICT
)""",
    "CREATE UNIQUE INDEX ux_survey_responses_invitation ON survey_responses (tenant_id, "
    "survey_invitation_id)",
    "CREATE INDEX ix_survey_responses_doctor ON survey_responses (tenant_id, doctor_id, created_at)",
    """
CREATE TABLE survey_response_exclusions (
    id uuid NOT NULL DEFAULT gen_random_uuid(),
    tenant_id uuid NOT NULL DEFAULT current_tenant_id(),
    survey_response_id uuid NOT NULL,
    reason text NOT NULL,
    excluded_by uuid NOT NULL,
    created_at timestamptz NOT NULL DEFAULT now(),
    CONSTRAINT pk_survey_response_exclusions PRIMARY KEY (id),
    CONSTRAINT uq_survey_response_exclusions_tenant_id_id UNIQUE (tenant_id, id),
    CONSTRAINT uq_survey_response_exclusions_response UNIQUE (tenant_id, survey_response_id),
    CONSTRAINT ck_survey_response_exclusions_reason CHECK (reason IN ('abuse', 'personal_data',
        'not_a_patient', 'other')),
    CONSTRAINT fk_survey_response_exclusions_survey_response_id FOREIGN KEY (tenant_id, survey_response_id)
        REFERENCES survey_responses (tenant_id, id) ON DELETE RESTRICT,
    CONSTRAINT fk_survey_response_exclusions_excluded_by FOREIGN KEY (tenant_id, excluded_by) REFERENCES
        staff_users (tenant_id, id) ON DELETE RESTRICT
)""",
    """
CREATE TABLE capa_actions (
    id uuid NOT NULL DEFAULT gen_random_uuid(),
    tenant_id uuid NOT NULL DEFAULT current_tenant_id(),
    reference text NOT NULL,
    title text NOT NULL,
    kind text NOT NULL,
    theme text,
    branch_id uuid,
    department_id uuid,
    owner_staff_user_id uuid NOT NULL,
    due_date date NOT NULL,
    status text NOT NULL DEFAULT 'open',
    effectiveness_check_date date,
    root_cause text,
    action_description text,
    effectiveness_note text,
    verified_by uuid,
    created_at timestamptz NOT NULL DEFAULT now(),
    updated_at timestamptz NOT NULL DEFAULT now(),
    created_by uuid,
    updated_by uuid,
    version integer NOT NULL DEFAULT 1,
    CONSTRAINT pk_capa_actions PRIMARY KEY (id),
    CONSTRAINT uq_capa_actions_tenant_id_id UNIQUE (tenant_id, id),
    CONSTRAINT uq_capa_actions_tenant_id_reference UNIQUE (tenant_id, reference),
    CONSTRAINT ck_capa_actions_verified CHECK (status <> 'verified' OR (verified_by IS NOT NULL AND
        effectiveness_note IS NOT NULL)),
    CONSTRAINT ck_capa_actions_kind CHECK (kind IN ('corrective', 'preventive')),
    CONSTRAINT ck_capa_actions_theme CHECK (theme ~ '^[a-z0-9_]{1,40}$'),
    CONSTRAINT ck_capa_actions_status CHECK (status IN ('open', 'in_progress', 'done', 'verified',
        'cancelled')),
    CONSTRAINT ck_capa_actions_version CHECK (version >= 1),
    CONSTRAINT ck_capa_actions_text CHECK (char_length(reference) BETWEEN 1 AND 40 AND char_length(title)
        BETWEEN 1 AND 200 AND char_length(root_cause) BETWEEN 1 AND 2000 AND char_length(action_description)
        BETWEEN 1 AND 2000 AND char_length(effectiveness_note) BETWEEN 1 AND 2000),
    CONSTRAINT fk_capa_actions_branch_id FOREIGN KEY (tenant_id, branch_id) REFERENCES branches (tenant_id,
        id) ON DELETE RESTRICT,
    CONSTRAINT fk_capa_actions_department_id FOREIGN KEY (tenant_id, department_id) REFERENCES departments
        (tenant_id, id) ON DELETE RESTRICT,
    CONSTRAINT fk_capa_actions_owner_staff_user_id FOREIGN KEY (tenant_id, owner_staff_user_id) REFERENCES
        staff_users (tenant_id, id) ON DELETE RESTRICT,
    CONSTRAINT fk_capa_actions_verified_by FOREIGN KEY (tenant_id, verified_by) REFERENCES staff_users
        (tenant_id, id) ON DELETE RESTRICT
)""",
    """
CREATE TABLE complaints (
    id uuid NOT NULL DEFAULT gen_random_uuid(),
    tenant_id uuid NOT NULL DEFAULT current_tenant_id(),
    reference text NOT NULL,
    patient_id uuid,
    account_holder_id uuid,
    branch_id uuid,
    department_id uuid,
    doctor_id uuid,
    channel text NOT NULL,
    category text NOT NULL,
    theme_tags text[] NOT NULL DEFAULT '{}',
    suggested_tags text[] NOT NULL DEFAULT '{}',
    tags_model text,
    tags_prompt_version text,
    tags_confirmed_by uuid,
    severity text,
    harm text,
    preferred_contact text,
    is_red_flag boolean NOT NULL DEFAULT false,
    description_ct bytea NOT NULL,
    enc_key_version smallint NOT NULL,
    status text NOT NULL DEFAULT 'open',
    owner_staff_user_id uuid,
    acknowledge_by timestamptz NOT NULL,
    resolve_by timestamptz NOT NULL,
    escalation_level smallint NOT NULL DEFAULT 0,
    acknowledged_at timestamptz,
    resolved_at timestamptz,
    closure_note_ct bytea,
    capa_action_id uuid,
    conversation_id uuid,
    survey_response_id uuid,
    created_at timestamptz NOT NULL DEFAULT now(),
    updated_at timestamptz NOT NULL DEFAULT now(),
    created_by uuid,
    updated_by uuid,
    version integer NOT NULL DEFAULT 1,
    CONSTRAINT pk_complaints PRIMARY KEY (id),
    CONSTRAINT uq_complaints_tenant_id_id UNIQUE (tenant_id, id),
    CONSTRAINT uq_complaints_tenant_id_reference UNIQUE (tenant_id, reference),
    CONSTRAINT ck_complaints_closed CHECK (status NOT IN ('resolved', 'closed') OR (resolved_at IS NOT NULL
        AND closure_note_ct IS NOT NULL)),
    CONSTRAINT ck_complaints_triage CHECK ((severity IS NULL OR severity IN ('low', 'medium', 'high',
        'critical')) AND (harm IS NULL OR harm IN ('none', 'mild', 'moderate', 'severe', 'death')) AND
        (preferred_contact IS NULL OR preferred_contact IN ('whatsapp', 'sms', 'voice', 'email', 'none'))),
    CONSTRAINT ck_complaints_tags_source CHECK (cardinality(suggested_tags) = 0 OR (tags_model IS NOT NULL
        AND tags_prompt_version IS NOT NULL)),
    CONSTRAINT ck_complaints_channel CHECK (channel IN ('whatsapp', 'voice', 'desk', 'web', 'email',
        'survey')),
    CONSTRAINT ck_complaints_category CHECK (category ~ '^[a-z0-9_]{1,40}$'),
    CONSTRAINT ck_complaints_theme_tags CHECK (cardinality(theme_tags) <= 20),
    CONSTRAINT ck_complaints_suggested_tags CHECK (cardinality(suggested_tags) <= 20),
    CONSTRAINT ck_complaints_status CHECK (status IN ('open', 'acknowledged', 'investigating', 'resolved',
        'closed', 'reopened')),
    CONSTRAINT ck_complaints_escalation_level CHECK (escalation_level >= 0),
    CONSTRAINT ck_complaints_enc_key_version CHECK (enc_key_version >= 1),
    CONSTRAINT ck_complaints_version CHECK (version >= 1),
    CONSTRAINT ck_complaints_text CHECK (char_length(reference) BETWEEN 1 AND 40 AND char_length(tags_model)
        BETWEEN 1 AND 100 AND char_length(tags_prompt_version) BETWEEN 1 AND 100),
    CONSTRAINT fk_complaints_patient_id FOREIGN KEY (tenant_id, patient_id) REFERENCES patients (tenant_id,
        id) ON DELETE RESTRICT,
    CONSTRAINT fk_complaints_account_holder_id FOREIGN KEY (tenant_id, account_holder_id) REFERENCES
        account_holders (tenant_id, id) ON DELETE RESTRICT,
    CONSTRAINT fk_complaints_branch_id FOREIGN KEY (tenant_id, branch_id) REFERENCES branches (tenant_id,
        id) ON DELETE RESTRICT,
    CONSTRAINT fk_complaints_department_id FOREIGN KEY (tenant_id, department_id) REFERENCES departments
        (tenant_id, id) ON DELETE RESTRICT,
    CONSTRAINT fk_complaints_doctor_id FOREIGN KEY (tenant_id, doctor_id) REFERENCES doctors (tenant_id, id)
        ON DELETE RESTRICT,
    CONSTRAINT fk_complaints_owner_staff_user_id FOREIGN KEY (tenant_id, owner_staff_user_id) REFERENCES
        staff_users (tenant_id, id) ON DELETE RESTRICT,
    CONSTRAINT fk_complaints_tags_confirmed_by FOREIGN KEY (tenant_id, tags_confirmed_by) REFERENCES
        staff_users (tenant_id, id) ON DELETE RESTRICT,
    CONSTRAINT fk_complaints_capa_action_id FOREIGN KEY (tenant_id, capa_action_id) REFERENCES capa_actions
        (tenant_id, id) ON DELETE RESTRICT,
    CONSTRAINT fk_complaints_conversation_id FOREIGN KEY (tenant_id, conversation_id) REFERENCES
        conversations (tenant_id, id) ON DELETE RESTRICT,
    CONSTRAINT fk_complaints_survey_response_id FOREIGN KEY (tenant_id, survey_response_id) REFERENCES
        survey_responses (tenant_id, id) ON DELETE RESTRICT
)""",
    "CREATE INDEX ix_complaints_open ON complaints (tenant_id, branch_id, status, resolve_by) WHERE status "
    "NOT IN ('resolved', 'closed')",
    """
CREATE TABLE complaint_events (
    id uuid NOT NULL DEFAULT gen_random_uuid(),
    tenant_id uuid NOT NULL DEFAULT current_tenant_id(),
    complaint_id uuid NOT NULL,
    event text NOT NULL,
    actor text NOT NULL,
    note_ct bytea,
    enc_key_version smallint,
    created_at timestamptz NOT NULL DEFAULT now(),
    CONSTRAINT pk_complaint_events PRIMARY KEY (id),
    CONSTRAINT uq_complaint_events_tenant_id_id UNIQUE (tenant_id, id),
    CONSTRAINT ck_complaint_events_event CHECK (event IN ('created', 'acknowledged', 'assigned',
        'escalated', 'note', 'status_change', 'patient_informed', 'reopened')),
    CONSTRAINT ck_complaint_events_enc_key_version CHECK (enc_key_version >= 1 AND (enc_key_version IS NOT
        NULL OR note_ct IS NULL)),
    CONSTRAINT ck_complaint_events_text CHECK (char_length(actor) BETWEEN 1 AND 100),
    CONSTRAINT fk_complaint_events_complaint_id FOREIGN KEY (tenant_id, complaint_id) REFERENCES complaints
        (tenant_id, id) ON DELETE RESTRICT
)""",
    "CREATE INDEX ix_complaint_events_complaint ON complaint_events (tenant_id, complaint_id, created_at)",
    """
CREATE TABLE complaint_tag_agreement (
    id uuid NOT NULL DEFAULT gen_random_uuid(),
    tenant_id uuid NOT NULL DEFAULT current_tenant_id(),
    period_month date NOT NULL,
    model text NOT NULL,
    prompt_version text NOT NULL,
    n integer NOT NULL,
    kappa numeric(5,4),
    computed_at timestamptz NOT NULL DEFAULT now(),
    created_at timestamptz NOT NULL DEFAULT now(),
    updated_at timestamptz NOT NULL DEFAULT now(),
    created_by uuid,
    updated_by uuid,
    version integer NOT NULL DEFAULT 1,
    CONSTRAINT pk_complaint_tag_agreement PRIMARY KEY (id),
    CONSTRAINT uq_complaint_tag_agreement_tenant_id_id UNIQUE (tenant_id, id),
    CONSTRAINT uq_complaint_tag_agreement_cell UNIQUE (tenant_id, period_month, model, prompt_version),
    CONSTRAINT ck_complaint_tag_agreement_values CHECK (extract(day from period_month) = 1 AND n >= 0 AND
        (kappa IS NULL OR kappa BETWEEN -1 AND 1)),
    CONSTRAINT ck_complaint_tag_agreement_version CHECK (version >= 1),
    CONSTRAINT ck_complaint_tag_agreement_text CHECK (char_length(model) BETWEEN 1 AND 100 AND
        char_length(prompt_version) BETWEEN 1 AND 100)
)""",
    """
CREATE TABLE enquiries (
    id uuid NOT NULL DEFAULT gen_random_uuid(),
    tenant_id uuid NOT NULL DEFAULT current_tenant_id(),
    reference text NOT NULL,
    account_holder_id uuid NOT NULL,
    patient_id uuid,
    branch_id uuid,
    department_id uuid,
    source text NOT NULL,
    service_interest text,
    owner_staff_user_id uuid,
    status text NOT NULL DEFAULT 'new',
    lost_reason text,
    converted_appointment_id uuid,
    billed_amount_paise bigint,
    created_at timestamptz NOT NULL DEFAULT now(),
    updated_at timestamptz NOT NULL DEFAULT now(),
    created_by uuid,
    updated_by uuid,
    version integer NOT NULL DEFAULT 1,
    CONSTRAINT pk_enquiries PRIMARY KEY (id),
    CONSTRAINT uq_enquiries_tenant_id_id UNIQUE (tenant_id, id),
    CONSTRAINT uq_enquiries_tenant_id_reference UNIQUE (tenant_id, reference),
    CONSTRAINT ck_enquiries_outcome CHECK ((status = 'lost') = (lost_reason IS NOT NULL) AND (status <>
        'converted' OR converted_appointment_id IS NOT NULL)),
    CONSTRAINT ck_enquiries_source CHECK (source ~ '^[a-z0-9_]{1,40}$'),
    CONSTRAINT ck_enquiries_status CHECK (status IN ('new', 'contacted', 'qualified', 'converted', 'lost')),
    CONSTRAINT ck_enquiries_lost_reason CHECK (lost_reason ~ '^[a-z0-9_]{1,40}$'),
    CONSTRAINT ck_enquiries_billed_amount_paise CHECK (billed_amount_paise >= 0),
    CONSTRAINT ck_enquiries_version CHECK (version >= 1),
    CONSTRAINT ck_enquiries_text CHECK (char_length(reference) BETWEEN 1 AND 40 AND
        char_length(service_interest) BETWEEN 1 AND 100),
    CONSTRAINT fk_enquiries_account_holder_id FOREIGN KEY (tenant_id, account_holder_id) REFERENCES
        account_holders (tenant_id, id) ON DELETE RESTRICT,
    CONSTRAINT fk_enquiries_patient_id FOREIGN KEY (tenant_id, patient_id) REFERENCES patients (tenant_id,
        id) ON DELETE RESTRICT,
    CONSTRAINT fk_enquiries_branch_id FOREIGN KEY (tenant_id, branch_id) REFERENCES branches (tenant_id, id)
        ON DELETE RESTRICT,
    CONSTRAINT fk_enquiries_department_id FOREIGN KEY (tenant_id, department_id) REFERENCES departments
        (tenant_id, id) ON DELETE RESTRICT,
    CONSTRAINT fk_enquiries_owner_staff_user_id FOREIGN KEY (tenant_id, owner_staff_user_id) REFERENCES
        staff_users (tenant_id, id) ON DELETE RESTRICT,
    CONSTRAINT fk_enquiries_converted_appointment_id FOREIGN KEY (tenant_id, converted_appointment_id)
        REFERENCES appointments (tenant_id, id) ON DELETE RESTRICT
)""",
    "CREATE INDEX ix_enquiries_funnel ON enquiries (tenant_id, source, status, created_at)",
    """
CREATE TABLE enquiry_links (
    id uuid NOT NULL DEFAULT gen_random_uuid(),
    tenant_id uuid NOT NULL DEFAULT current_tenant_id(),
    enquiry_id uuid NOT NULL,
    call_id uuid,
    conversation_id uuid,
    appointment_id uuid,
    created_at timestamptz NOT NULL DEFAULT now(),
    updated_at timestamptz NOT NULL DEFAULT now(),
    created_by uuid,
    updated_by uuid,
    version integer NOT NULL DEFAULT 1,
    CONSTRAINT pk_enquiry_links PRIMARY KEY (id),
    CONSTRAINT uq_enquiry_links_tenant_id_id UNIQUE (tenant_id, id),
    CONSTRAINT ck_enquiry_links_one CHECK (num_nonnulls(call_id, conversation_id, appointment_id) = 1),
    CONSTRAINT ck_enquiry_links_version CHECK (version >= 1),
    CONSTRAINT fk_enquiry_links_enquiry_id FOREIGN KEY (tenant_id, enquiry_id) REFERENCES enquiries
        (tenant_id, id) ON DELETE CASCADE,
    CONSTRAINT fk_enquiry_links_call_id FOREIGN KEY (tenant_id, call_id) REFERENCES calls (tenant_id, id) ON
        DELETE RESTRICT,
    CONSTRAINT fk_enquiry_links_conversation_id FOREIGN KEY (tenant_id, conversation_id) REFERENCES
        conversations (tenant_id, id) ON DELETE RESTRICT,
    CONSTRAINT fk_enquiry_links_appointment_id FOREIGN KEY (tenant_id, appointment_id) REFERENCES
        appointments (tenant_id, id) ON DELETE RESTRICT
)""",
    "CREATE INDEX ix_enquiry_links_enquiry ON enquiry_links (tenant_id, enquiry_id)",
    r"""
CREATE TABLE referral_partners (
    id uuid NOT NULL DEFAULT gen_random_uuid(),
    tenant_id uuid NOT NULL DEFAULT current_tenant_id(),
    kind text NOT NULL,
    name text NOT NULL,
    registration_number text,
    phone text,
    email text,
    branch_id uuid,
    link_token_hash bytea,
    link_issued_at timestamptz,
    link_revoked_at timestamptz,
    status text NOT NULL DEFAULT 'active',
    created_at timestamptz NOT NULL DEFAULT now(),
    updated_at timestamptz NOT NULL DEFAULT now(),
    created_by uuid,
    updated_by uuid,
    version integer NOT NULL DEFAULT 1,
    CONSTRAINT pk_referral_partners PRIMARY KEY (id),
    CONSTRAINT uq_referral_partners_tenant_id_id UNIQUE (tenant_id, id),
    CONSTRAINT ck_referral_partners_internal CHECK ((kind = 'internal_branch') = (branch_id IS NOT NULL)),
    CONSTRAINT ck_referral_partners_kind CHECK (kind IN ('doctor', 'clinic', 'hospital', 'internal_branch')),
    CONSTRAINT ck_referral_partners_phone CHECK (phone ~ '^\+[1-9][0-9]{6,14}$'),
    CONSTRAINT ck_referral_partners_status CHECK (status IN ('active', 'inactive')),
    CONSTRAINT ck_referral_partners_link_token_hash CHECK (octet_length(link_token_hash) = 32),
    CONSTRAINT ck_referral_partners_email_lower CHECK (email = lower(email)),
    CONSTRAINT ck_referral_partners_version CHECK (version >= 1),
    CONSTRAINT ck_referral_partners_text CHECK (char_length(name) BETWEEN 1 AND 120 AND
        char_length(registration_number) BETWEEN 1 AND 100 AND char_length(email) BETWEEN 3 AND 254),
    CONSTRAINT fk_referral_partners_branch_id FOREIGN KEY (tenant_id, branch_id) REFERENCES branches
        (tenant_id, id) ON DELETE RESTRICT
)""",
    "CREATE UNIQUE INDEX ux_referral_partners_link ON referral_partners (link_token_hash) WHERE "
    "link_token_hash IS NOT NULL",
    """
CREATE TABLE referrals (
    id uuid NOT NULL DEFAULT gen_random_uuid(),
    tenant_id uuid NOT NULL DEFAULT current_tenant_id(),
    reference text NOT NULL,
    referral_partner_id uuid NOT NULL,
    patient_id uuid,
    account_holder_id uuid,
    to_branch_id uuid NOT NULL,
    department_id uuid,
    doctor_id uuid,
    reason_ct bytea,
    enc_key_version smallint,
    letter_document_id uuid,
    status text NOT NULL DEFAULT 'received',
    appointment_id uuid,
    enquiry_id uuid,
    consent_record_id uuid,
    consent_requested_at timestamptz,
    consent_deadline_at timestamptz,
    referrer_updated_at timestamptz,
    created_at timestamptz NOT NULL DEFAULT now(),
    updated_at timestamptz NOT NULL DEFAULT now(),
    created_by uuid,
    updated_by uuid,
    version integer NOT NULL DEFAULT 1,
    CONSTRAINT pk_referrals PRIMARY KEY (id),
    CONSTRAINT uq_referrals_tenant_id_id UNIQUE (tenant_id, id),
    CONSTRAINT uq_referrals_tenant_id_reference UNIQUE (tenant_id, reference),
    CONSTRAINT ck_referrals_update CHECK (referrer_updated_at IS NULL OR consent_record_id IS NOT NULL),
    CONSTRAINT ck_referrals_consent_window CHECK ((consent_requested_at IS NULL) = (consent_deadline_at IS
        NULL) AND (consent_deadline_at IS NULL OR consent_deadline_at > consent_requested_at)),
    CONSTRAINT ck_referrals_status CHECK (status IN ('received', 'contacted', 'booked', 'seen', 'closed',
        'declined')),
    CONSTRAINT ck_referrals_enc_key_version CHECK (enc_key_version >= 1 AND (enc_key_version IS NOT NULL OR
        reason_ct IS NULL)),
    CONSTRAINT ck_referrals_version CHECK (version >= 1),
    CONSTRAINT ck_referrals_text CHECK (char_length(reference) BETWEEN 1 AND 40),
    CONSTRAINT fk_referrals_referral_partner_id FOREIGN KEY (tenant_id, referral_partner_id) REFERENCES
        referral_partners (tenant_id, id) ON DELETE RESTRICT,
    CONSTRAINT fk_referrals_patient_id FOREIGN KEY (tenant_id, patient_id) REFERENCES patients (tenant_id,
        id) ON DELETE RESTRICT,
    CONSTRAINT fk_referrals_account_holder_id FOREIGN KEY (tenant_id, account_holder_id) REFERENCES
        account_holders (tenant_id, id) ON DELETE RESTRICT,
    CONSTRAINT fk_referrals_to_branch_id FOREIGN KEY (tenant_id, to_branch_id) REFERENCES branches
        (tenant_id, id) ON DELETE RESTRICT,
    CONSTRAINT fk_referrals_department_id FOREIGN KEY (tenant_id, department_id) REFERENCES departments
        (tenant_id, id) ON DELETE RESTRICT,
    CONSTRAINT fk_referrals_doctor_id FOREIGN KEY (tenant_id, doctor_id) REFERENCES doctors (tenant_id, id)
        ON DELETE RESTRICT,
    CONSTRAINT fk_referrals_appointment_id FOREIGN KEY (tenant_id, appointment_id) REFERENCES appointments
        (tenant_id, id) ON DELETE RESTRICT,
    CONSTRAINT fk_referrals_consent_record_id FOREIGN KEY (tenant_id, consent_record_id) REFERENCES
        consent_records (tenant_id, id) ON DELETE RESTRICT,
    CONSTRAINT fk_referrals_enquiry_id FOREIGN KEY (tenant_id, enquiry_id) REFERENCES enquiries (tenant_id,
        id) ON DELETE RESTRICT
)""",
    "CREATE INDEX ix_referrals_partner ON referrals (tenant_id, referral_partner_id, created_at)",
)


def upgrade() -> None:
    where = target()
    with step_by_step(op.get_context(), where.schema, "upgrade", "0022", revision):
        steps = Steps(revision, "upgrade", where)
        steps.run("reminders columns", "ALTER TABLE reminders " + ", ".join(REMINDER_COLUMNS))
        steps.add_checks(REMINDER_CHECKS)
        steps.replace_checks(WIDER_TYPE)
        steps.build_index("ix_reminders_tenant_created", "reminders", "(tenant_id, created_at)")
        steps.add_foreign_keys([NOTIFICATION])
    create_tables(where, TABLE_DDL, TABLES, append_only=APPEND_ONLY)
    steps.add_foreign_keys([COMPLAINT])
    steps.report()


def downgrade() -> None:
    where = target()
    bind = op.get_bind()
    new_steps = count_rows(bind, {"reminders": "type NOT IN ('24h', '2h')"})
    if new_steps:
        raise RuntimeError(
            f"0023 downgrade refused: {new_steps['reminders']} reminder(s) have a step that Phase 1 does not "
            "know. No flag overrides this."
        )
    in_use = {"reminders": REMINDER_COLUMNS_IN_USE} if has_column(bind, "reminders", "channel") else {}
    refuse_data_loss(revision, {**in_use, **dict.fromkeys(TABLES, "true")})
    with step_by_step(op.get_context(), where.schema, "downgrade", revision, "0022"):
        steps = Steps(revision, "downgrade", where)
        steps.replace_checks(PHASE1_TYPE)
        steps.drop_index("ix_reminders_tenant_created")
    op.execute(f"SET LOCAL lock_timeout = '{LOCK_TIMEOUT}'")
    op.execute("ALTER TABLE legal_holds DROP CONSTRAINT IF EXISTS fk_legal_holds_complaint_id")
    drop_tables(revision, TABLES, in_use=in_use)
    # The checks and the key on these columns go with them.
    op.execute(
        "ALTER TABLE reminders "
        + ", ".join(f"DROP COLUMN IF EXISTS {column}" for column in NEW_REMINDER_COLUMNS)
    )
    steps.report()
