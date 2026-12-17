"""Org: branches, departments, holidays, fees and the settings and onboarding tables; tenant 1's main branch
and the Phase 2 columns of doctors, rosters and leaves (E01-S01-T01, E01-S03-T01, P2-S06-T01, P4-S08-T06,
P6-S06-T07; data LLD 3.4, 3.8, 3.15, 4.1, 4.6).

Expand revision for release R0, run as clinic_migrator with search_path set to the tenant schema (env.py).

1. Refuse, with counts only: rosters, appointments, tickets or alerts of another tenant (the branch made here
   is tenant 1's), two overlapping roster blocks of one doctor, or settings that a branch cannot take.
2. In one transaction, which also leaves the unfinished-run mark (rule M-2): the new tables, born final
   (rule M-11); tenant 1's branch `main` under its fixed id, from its clinic_settings row, with every doctor
   linked to it; the new columns. branch_id is added with the main branch as its default, which Postgres
   stores once and not per row, and the default is dropped again (rule M-7): existing rows read `main`, new
   ones name a branch. It stays nullable until 0017, so the release before this one can go on writing. The
   tables are locked while this happens and their rows are counted before and after (E01-S01-AC1). A
   database without a clinic_settings row (a new one, before the seed) gets no branch.
3. Step by step (rules M-3 to M-5): indexes built concurrently, checks and keys added NOT VALID and then
   validated, the roster exclusion constraint, and the clinic_settings key moved from id to tenant_id. A run
   that stopped is run again and goes on.

Phase 1 has one free-text address, so `main` starts without a city, state and PIN code; every other branch
must have them (ck_branches_location).

Downgrade: refuses, with counts only, while a table or column holds data this revision did not write (rule
M-12; overridden with -x allow_data_loss=0011), and always while two tenants have settings or a doctor has
two leaves on one day, which the Phase 1 keys cannot hold.

Revision ID: 0011
Revises: 0010
Create Date: 2026-12-17
"""

import json
from collections.abc import Sequence

from alembic import op
from sqlalchemy import Connection, text

from clinic.db.unfinished import step_by_step
from newtables import (
    Target,
    as_tenant,
    count_rows,
    create_tables,
    drop_tables,
    existing_tables,
    lock_tables,
    refuse_data_loss,
    run_together,
    target,
)
from steps import ForeignKey, Steps, tenant_key

revision: str = "0011"
down_revision: str | None = "0010"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None
PHASE = "expand"

# As in 0004_tenant_foundation.py and clinic.shared.tenancy.
TENANT_1_ID = "00000000-0000-7000-8000-000000000001"
MAIN_BRANCH_ID = "00000000-0000-7000-8000-000000000002"
OTHER_TENANT = f"tenant_id <> '{TENANT_1_ID}'"
NO_UUID = "'00000000-0000-0000-0000-000000000000'::uuid"

TABLES = (
    "branches", "departments", "branch_departments", "doctor_branches", "doctor_departments", "holidays",
    "fee_schedules", "branch_settings", "feature_switches", "tenant_branding", "translation_strings",
    "onboarding_checklists", "onboarding_imports", "tenant_identifier_patterns", "eval_cases",
)  # fmt: skip
TABLE_DDL = (
    f"""
CREATE TABLE branches (
    id uuid NOT NULL DEFAULT gen_random_uuid(),
    tenant_id uuid NOT NULL DEFAULT current_tenant_id(),
    code text NOT NULL,
    name text NOT NULL,
    kind text NOT NULL,
    hfr_id text,
    address text NOT NULL,
    city text,
    state_code char(2),
    pincode text,
    phone text NOT NULL,
    timezone text,
    status text NOT NULL DEFAULT 'setup',
    patient_channels_paused boolean NOT NULL DEFAULT false,
    legal_entity_code text NOT NULL DEFAULT 'default',
    slot_master text NOT NULL DEFAULT 'slotsense',
    price_master text NOT NULL DEFAULT 'slotsense',
    went_live_at timestamptz,
    latitude numeric(9,6),
    longitude numeric(9,6),
    map_url text,
    external_id text,
    created_at timestamptz NOT NULL DEFAULT now(),
    updated_at timestamptz NOT NULL DEFAULT now(),
    created_by uuid,
    updated_by uuid,
    version integer NOT NULL DEFAULT 1,
    CONSTRAINT pk_branches PRIMARY KEY (id),
    CONSTRAINT uq_branches_tenant_id_id UNIQUE (tenant_id, id),
    CONSTRAINT uq_branches_tenant_id_code UNIQUE (tenant_id, code),
    CONSTRAINT fk_branches_tenant_id FOREIGN KEY (tenant_id)
        REFERENCES organisations (tenant_id) ON DELETE RESTRICT,
    CONSTRAINT ck_branches_code CHECK (code ~ '^[a-z0-9_]{{2,20}}$'),
    CONSTRAINT ck_branches_kind CHECK (kind IN ('hospital', 'clinic', 'satellite', 'diagnostic_centre')),
    CONSTRAINT ck_branches_status CHECK (status IN ('setup', 'active', 'inactive')),
    CONSTRAINT ck_branches_slot_master CHECK (slot_master IN ('slotsense', 'his')),
    CONSTRAINT ck_branches_price_master CHECK (price_master IN ('slotsense', 'his')),
    CONSTRAINT ck_branches_location CHECK (
        (city IS NOT NULL AND state_code IS NOT NULL AND pincode IS NOT NULL) OR id = '{MAIN_BRANCH_ID}'
    ),
    CONSTRAINT ck_branches_state_code CHECK (state_code ~ '^[A-Z]{{2}}$'),
    CONSTRAINT ck_branches_pincode CHECK (pincode ~ '^[1-9][0-9]{{5}}$'),
    CONSTRAINT ck_branches_phone CHECK (phone ~ '^\\+[1-9][0-9]{{6,14}}$'),
    CONSTRAINT ck_branches_geo CHECK (
        (latitude IS NULL) = (longitude IS NULL)
        AND (latitude IS NULL OR (latitude BETWEEN -90 AND 90 AND longitude BETWEEN -180 AND 180))
    ),
    CONSTRAINT ck_branches_map_url CHECK (map_url LIKE 'https://%' AND char_length(map_url) <= 2048),
    CONSTRAINT ck_branches_lengths CHECK (
        char_length(name) BETWEEN 1 AND 120 AND char_length(address) BETWEEN 1 AND 500
        AND char_length(city) BETWEEN 1 AND 80 AND char_length(timezone) BETWEEN 1 AND 64
        AND char_length(hfr_id) BETWEEN 1 AND 64 AND char_length(external_id) BETWEEN 1 AND 100
        AND char_length(legal_entity_code) BETWEEN 1 AND 40
    ),
    CONSTRAINT ck_branches_version CHECK (version >= 1)
)
""",
    """
CREATE UNIQUE INDEX ux_branches_tenant_external ON branches (tenant_id, external_id)
    WHERE external_id IS NOT NULL
""",
    "CREATE UNIQUE INDEX ux_branches_tenant_hfr ON branches (tenant_id, hfr_id) WHERE hfr_id IS NOT NULL",
    """
CREATE TABLE departments (
    id uuid NOT NULL DEFAULT gen_random_uuid(),
    tenant_id uuid NOT NULL DEFAULT current_tenant_id(),
    code text NOT NULL,
    name text NOT NULL,
    specialty_code text,
    is_emergency boolean NOT NULL DEFAULT false,
    status text NOT NULL DEFAULT 'active',
    created_at timestamptz NOT NULL DEFAULT now(),
    updated_at timestamptz NOT NULL DEFAULT now(),
    created_by uuid,
    updated_by uuid,
    version integer NOT NULL DEFAULT 1,
    CONSTRAINT pk_departments PRIMARY KEY (id),
    CONSTRAINT uq_departments_tenant_id_id UNIQUE (tenant_id, id),
    CONSTRAINT uq_departments_tenant_id_code UNIQUE (tenant_id, code),
    CONSTRAINT fk_departments_tenant_id FOREIGN KEY (tenant_id)
        REFERENCES organisations (tenant_id) ON DELETE RESTRICT,
    CONSTRAINT ck_departments_code CHECK (code ~ '^[a-z0-9_]{2,40}$'),
    CONSTRAINT ck_departments_specialty_code CHECK (specialty_code ~ '^[a-z0-9_]{1,40}$'),
    CONSTRAINT ck_departments_name CHECK (char_length(name) BETWEEN 1 AND 120),
    CONSTRAINT ck_departments_status CHECK (status IN ('active', 'inactive')),
    CONSTRAINT ck_departments_version CHECK (version >= 1)
)
""",
    """
CREATE TABLE branch_departments (
    id uuid NOT NULL DEFAULT gen_random_uuid(),
    tenant_id uuid NOT NULL DEFAULT current_tenant_id(),
    branch_id uuid NOT NULL,
    department_id uuid NOT NULL,
    status text NOT NULL DEFAULT 'active',
    pay_to_confirm boolean NOT NULL DEFAULT false,
    video_enabled boolean NOT NULL DEFAULT false,
    payment_hold_minutes smallint,
    is_sensitive boolean NOT NULL DEFAULT false,
    created_at timestamptz NOT NULL DEFAULT now(),
    updated_at timestamptz NOT NULL DEFAULT now(),
    created_by uuid,
    updated_by uuid,
    version integer NOT NULL DEFAULT 1,
    CONSTRAINT pk_branch_departments PRIMARY KEY (id),
    CONSTRAINT uq_branch_departments_tenant_id_id UNIQUE (tenant_id, id),
    CONSTRAINT uq_branch_departments_tenant_id_branch_id_department_id
        UNIQUE (tenant_id, branch_id, department_id),
    CONSTRAINT fk_branch_departments_branch_id FOREIGN KEY (tenant_id, branch_id)
        REFERENCES branches (tenant_id, id) ON DELETE RESTRICT,
    CONSTRAINT fk_branch_departments_department_id FOREIGN KEY (tenant_id, department_id)
        REFERENCES departments (tenant_id, id) ON DELETE RESTRICT,
    CONSTRAINT ck_branch_departments_status CHECK (status IN ('active', 'inactive')),
    CONSTRAINT ck_branch_departments_hold CHECK (payment_hold_minutes BETWEEN 15 AND 30),
    CONSTRAINT ck_branch_departments_version CHECK (version >= 1)
)
""",
    """
CREATE TABLE doctor_branches (
    tenant_id uuid NOT NULL DEFAULT current_tenant_id(),
    doctor_id uuid NOT NULL,
    branch_id uuid NOT NULL,
    status text NOT NULL DEFAULT 'active',
    created_at timestamptz NOT NULL DEFAULT now(),
    CONSTRAINT pk_doctor_branches PRIMARY KEY (doctor_id, branch_id),
    CONSTRAINT uq_doctor_branches_tenant_id_doctor_id_branch_id UNIQUE (tenant_id, doctor_id, branch_id),
    CONSTRAINT fk_doctor_branches_doctor_id FOREIGN KEY (tenant_id, doctor_id)
        REFERENCES doctors (tenant_id, id) ON DELETE CASCADE,
    CONSTRAINT fk_doctor_branches_branch_id FOREIGN KEY (tenant_id, branch_id)
        REFERENCES branches (tenant_id, id) ON DELETE RESTRICT,
    CONSTRAINT ck_doctor_branches_status CHECK (status IN ('active', 'ended'))
)
""",
    "CREATE INDEX ix_doctor_branches_tenant_branch ON doctor_branches (tenant_id, branch_id)",
    """
CREATE TABLE doctor_departments (
    tenant_id uuid NOT NULL DEFAULT current_tenant_id(),
    doctor_id uuid NOT NULL,
    department_id uuid NOT NULL,
    is_primary boolean NOT NULL DEFAULT false,
    created_at timestamptz NOT NULL DEFAULT now(),
    CONSTRAINT pk_doctor_departments PRIMARY KEY (doctor_id, department_id),
    CONSTRAINT fk_doctor_departments_doctor_id FOREIGN KEY (tenant_id, doctor_id)
        REFERENCES doctors (tenant_id, id) ON DELETE CASCADE,
    CONSTRAINT fk_doctor_departments_department_id FOREIGN KEY (tenant_id, department_id)
        REFERENCES departments (tenant_id, id) ON DELETE CASCADE
)
""",
    """
CREATE UNIQUE INDEX ux_doctor_departments_primary ON doctor_departments (tenant_id, doctor_id)
    WHERE is_primary
""",
    "CREATE INDEX ix_doctor_departments_tenant_department ON doctor_departments (tenant_id, department_id)",
    """
CREATE TABLE holidays (
    id uuid NOT NULL DEFAULT gen_random_uuid(),
    tenant_id uuid NOT NULL DEFAULT current_tenant_id(),
    branch_id uuid,
    holiday_date date NOT NULL,
    name text NOT NULL,
    kind text NOT NULL DEFAULT 'closed',
    open_from time,
    open_to time,
    created_at timestamptz NOT NULL DEFAULT now(),
    updated_at timestamptz NOT NULL DEFAULT now(),
    created_by uuid,
    updated_by uuid,
    version integer NOT NULL DEFAULT 1,
    CONSTRAINT pk_holidays PRIMARY KEY (id),
    CONSTRAINT uq_holidays_tenant_id_id UNIQUE (tenant_id, id),
    CONSTRAINT uq_holidays_day UNIQUE NULLS NOT DISTINCT (tenant_id, branch_id, holiday_date),
    CONSTRAINT fk_holidays_tenant_id FOREIGN KEY (tenant_id)
        REFERENCES organisations (tenant_id) ON DELETE RESTRICT,
    CONSTRAINT fk_holidays_branch_id FOREIGN KEY (tenant_id, branch_id)
        REFERENCES branches (tenant_id, id) ON DELETE RESTRICT,
    CONSTRAINT ck_holidays_kind CHECK (kind IN ('closed', 'reduced_hours')),
    CONSTRAINT ck_holidays_hours CHECK (
        CASE WHEN kind = 'reduced_hours'
            THEN open_from IS NOT NULL AND open_to IS NOT NULL AND open_to > open_from
            ELSE open_from IS NULL AND open_to IS NULL END
    ),
    CONSTRAINT ck_holidays_name CHECK (char_length(name) BETWEEN 1 AND 120),
    CONSTRAINT ck_holidays_version CHECK (version >= 1)
)
""",
    f"""
CREATE TABLE fee_schedules (
    id uuid NOT NULL DEFAULT gen_random_uuid(),
    tenant_id uuid NOT NULL DEFAULT current_tenant_id(),
    branch_id uuid,
    department_id uuid,
    doctor_id uuid,
    visit_type text NOT NULL,
    fee_paise bigint NOT NULL,
    currency char(3) NOT NULL DEFAULT 'INR',
    tax_rate_bp smallint NOT NULL DEFAULT 0,
    follow_up_window_days smallint,
    effective_from date NOT NULL,
    effective_to date,
    source text NOT NULL DEFAULT 'local',
    synced_at timestamptz,
    created_at timestamptz NOT NULL DEFAULT now(),
    updated_at timestamptz NOT NULL DEFAULT now(),
    created_by uuid,
    updated_by uuid,
    version integer NOT NULL DEFAULT 1,
    CONSTRAINT pk_fee_schedules PRIMARY KEY (id),
    CONSTRAINT uq_fee_schedules_tenant_id_id UNIQUE (tenant_id, id),
    CONSTRAINT fk_fee_schedules_branch_id FOREIGN KEY (tenant_id, branch_id)
        REFERENCES branches (tenant_id, id) ON DELETE RESTRICT,
    CONSTRAINT fk_fee_schedules_department_id FOREIGN KEY (tenant_id, department_id)
        REFERENCES departments (tenant_id, id) ON DELETE RESTRICT,
    CONSTRAINT fk_fee_schedules_doctor_id FOREIGN KEY (tenant_id, doctor_id)
        REFERENCES doctors (tenant_id, id) ON DELETE RESTRICT,
    CONSTRAINT ck_fee_schedules_visit_type CHECK (
        visit_type IN ('new', 'follow_up', 'teleconsult', 'procedure')
    ),
    CONSTRAINT ck_fee_schedules_source CHECK (source IN ('local', 'his')),
    CONSTRAINT ck_fee_schedules_amounts CHECK (
        fee_paise >= 0 AND tax_rate_bp BETWEEN 0 AND 10000 AND follow_up_window_days BETWEEN 1 AND 365
    ),
    CONSTRAINT ck_fee_schedules_currency CHECK (currency ~ '^[A-Z]{{3}}$'),
    CONSTRAINT ck_fee_schedules_validity CHECK (effective_to > effective_from),
    CONSTRAINT ck_fee_schedules_version CHECK (version >= 1),
    CONSTRAINT ex_fee_schedules_no_overlap EXCLUDE USING gist (
        tenant_id WITH =, coalesce(branch_id, {NO_UUID}) WITH =, visit_type WITH =,
        coalesce(department_id, {NO_UUID}) WITH =, coalesce(doctor_id, {NO_UUID}) WITH =,
        daterange(effective_from, effective_to) WITH &&
    )
)
""",
    """
CREATE INDEX ix_fee_schedules_lookup ON fee_schedules
    (tenant_id, visit_type, branch_id, doctor_id, department_id, effective_from DESC)
""",
    """
CREATE TABLE branch_settings (
    id uuid NOT NULL DEFAULT gen_random_uuid(),
    tenant_id uuid NOT NULL DEFAULT current_tenant_id(),
    branch_id uuid NOT NULL,
    overrides_doc jsonb NOT NULL DEFAULT '{"schema_version": 1}',
    created_at timestamptz NOT NULL DEFAULT now(),
    updated_at timestamptz NOT NULL DEFAULT now(),
    created_by uuid,
    updated_by uuid,
    version integer NOT NULL DEFAULT 1,
    CONSTRAINT pk_branch_settings PRIMARY KEY (id),
    CONSTRAINT uq_branch_settings_tenant_id_id UNIQUE (tenant_id, id),
    CONSTRAINT uq_branch_settings_tenant_id_branch_id UNIQUE (tenant_id, branch_id),
    CONSTRAINT fk_branch_settings_branch_id FOREIGN KEY (tenant_id, branch_id)
        REFERENCES branches (tenant_id, id) ON DELETE CASCADE,
    CONSTRAINT ck_branch_settings_overrides_doc CHECK (
        jsonb_typeof(overrides_doc) = 'object' AND octet_length(overrides_doc::text) <= 65536
    ),
    CONSTRAINT ck_branch_settings_cutoff CHECK (
        CASE WHEN jsonb_typeof(overrides_doc -> 'cutoff_minutes') = 'number'
            THEN (overrides_doc ->> 'cutoff_minutes')::numeric BETWEEN 0 AND 1440
            ELSE (overrides_doc -> 'cutoff_minutes') IS NULL END
    ),
    CONSTRAINT ck_branch_settings_window CHECK (
        CASE WHEN jsonb_typeof(overrides_doc -> 'booking_window_days') = 'number'
            THEN (overrides_doc ->> 'booking_window_days')::numeric BETWEEN 1 AND 365
            ELSE (overrides_doc -> 'booking_window_days') IS NULL END
    ),
    CONSTRAINT ck_branch_settings_version CHECK (version >= 1)
)
""",
    """
CREATE TABLE feature_switches (
    id uuid NOT NULL DEFAULT gen_random_uuid(),
    tenant_id uuid NOT NULL DEFAULT current_tenant_id(),
    feature_code text NOT NULL,
    branch_id uuid,
    enabled boolean NOT NULL DEFAULT false,
    config_doc jsonb,
    created_at timestamptz NOT NULL DEFAULT now(),
    updated_at timestamptz NOT NULL DEFAULT now(),
    created_by uuid,
    updated_by uuid,
    version integer NOT NULL DEFAULT 1,
    CONSTRAINT pk_feature_switches PRIMARY KEY (id),
    CONSTRAINT uq_feature_switches_tenant_id_id UNIQUE (tenant_id, id),
    CONSTRAINT uq_feature_switches_scope UNIQUE NULLS NOT DISTINCT (tenant_id, feature_code, branch_id),
    CONSTRAINT fk_feature_switches_tenant_id FOREIGN KEY (tenant_id)
        REFERENCES organisations (tenant_id) ON DELETE RESTRICT,
    CONSTRAINT fk_feature_switches_branch_id FOREIGN KEY (tenant_id, branch_id)
        REFERENCES branches (tenant_id, id) ON DELETE RESTRICT,
    CONSTRAINT ck_feature_switches_feature_code CHECK (char_length(feature_code) BETWEEN 1 AND 80),
    CONSTRAINT ck_feature_switches_config_doc CHECK (octet_length(config_doc::text) <= 65536),
    CONSTRAINT ck_feature_switches_version CHECK (version >= 1)
)
""",
    """
CREATE TABLE tenant_branding (
    tenant_id uuid NOT NULL DEFAULT current_tenant_id(),
    logo_object_key text,
    logo_sha256 bytea,
    primary_colour text NOT NULL DEFAULT '#0b5cad',
    accent_colour text NOT NULL DEFAULT '#0f766e',
    contrast_checked_at timestamptz,
    status text NOT NULL DEFAULT 'draft',
    approved_by uuid,
    updated_at timestamptz NOT NULL DEFAULT now(),
    version integer NOT NULL DEFAULT 1,
    CONSTRAINT pk_tenant_branding PRIMARY KEY (tenant_id),
    CONSTRAINT fk_tenant_branding_tenant_id FOREIGN KEY (tenant_id)
        REFERENCES organisations (tenant_id) ON DELETE RESTRICT,
    CONSTRAINT ck_tenant_branding_status CHECK (status IN ('draft', 'approved')),
    CONSTRAINT ck_tenant_branding_primary_colour CHECK (primary_colour ~ '^#[0-9a-f]{6}$'),
    CONSTRAINT ck_tenant_branding_accent_colour CHECK (accent_colour ~ '^#[0-9a-f]{6}$'),
    CONSTRAINT ck_tenant_branding_logo CHECK (
        (logo_object_key IS NULL) = (logo_sha256 IS NULL) AND octet_length(logo_sha256) = 32
        AND char_length(logo_object_key) BETWEEN 1 AND 1024
    ),
    CONSTRAINT ck_tenant_branding_approval CHECK (
        status <> 'approved' OR (approved_by IS NOT NULL AND contrast_checked_at IS NOT NULL)
    ),
    CONSTRAINT ck_tenant_branding_version CHECK (version >= 1)
)
""",
    """
CREATE TABLE translation_strings (
    id uuid NOT NULL DEFAULT gen_random_uuid(),
    tenant_id uuid NOT NULL DEFAULT current_tenant_id(),
    kind text NOT NULL,
    message_key text NOT NULL,
    locale text NOT NULL,
    text_value text NOT NULL,
    status text NOT NULL DEFAULT 'draft',
    approved_by uuid,
    approved_at timestamptz,
    created_at timestamptz NOT NULL DEFAULT now(),
    updated_at timestamptz NOT NULL DEFAULT now(),
    created_by uuid,
    updated_by uuid,
    version integer NOT NULL DEFAULT 1,
    CONSTRAINT pk_translation_strings PRIMARY KEY (id),
    CONSTRAINT uq_translation_strings_tenant_id_id UNIQUE (tenant_id, id),
    CONSTRAINT fk_translation_strings_tenant_id FOREIGN KEY (tenant_id)
        REFERENCES organisations (tenant_id) ON DELETE RESTRICT,
    CONSTRAINT ck_translation_strings_kind CHECK (
        kind IN ('ui_override', 'message_phrase', 'medicine_phrase', 'answer')
    ),
    CONSTRAINT ck_translation_strings_status CHECK (
        status IN ('draft', 'machine_draft', 'approved', 'retired')
    ),
    CONSTRAINT ck_translation_strings_approval CHECK (status <> 'approved' OR approved_by IS NOT NULL),
    CONSTRAINT ck_translation_strings_lengths CHECK (
        char_length(message_key) BETWEEN 1 AND 200 AND char_length(locale) BETWEEN 2 AND 35
        AND char_length(text_value) BETWEEN 1 AND 2000
    ),
    CONSTRAINT ck_translation_strings_version CHECK (version >= 1)
)
""",
    """
CREATE UNIQUE INDEX ux_translation_strings_approved ON translation_strings
    (tenant_id, kind, message_key, locale) WHERE status = 'approved'
""",
    """
CREATE TABLE onboarding_checklists (
    id uuid NOT NULL DEFAULT gen_random_uuid(),
    tenant_id uuid NOT NULL DEFAULT current_tenant_id(),
    branch_id uuid,
    item_code text NOT NULL,
    status text NOT NULL DEFAULT 'pending',
    detail text,
    due_date date,
    checked_at timestamptz,
    created_at timestamptz NOT NULL DEFAULT now(),
    updated_at timestamptz NOT NULL DEFAULT now(),
    created_by uuid,
    updated_by uuid,
    version integer NOT NULL DEFAULT 1,
    CONSTRAINT pk_onboarding_checklists PRIMARY KEY (id),
    CONSTRAINT uq_onboarding_checklists_tenant_id_id UNIQUE (tenant_id, id),
    CONSTRAINT uq_onboarding_checklists_item UNIQUE NULLS NOT DISTINCT (tenant_id, branch_id, item_code),
    CONSTRAINT fk_onboarding_checklists_tenant_id FOREIGN KEY (tenant_id)
        REFERENCES organisations (tenant_id) ON DELETE RESTRICT,
    CONSTRAINT fk_onboarding_checklists_branch_id FOREIGN KEY (tenant_id, branch_id)
        REFERENCES branches (tenant_id, id) ON DELETE CASCADE,
    CONSTRAINT ck_onboarding_checklists_status CHECK (status IN ('pending', 'done', 'blocked', 'waived')),
    CONSTRAINT ck_onboarding_checklists_lengths CHECK (
        char_length(item_code) BETWEEN 1 AND 80 AND char_length(detail) <= 500
    ),
    CONSTRAINT ck_onboarding_checklists_version CHECK (version >= 1)
)
""",
    """
CREATE TABLE onboarding_imports (
    id uuid NOT NULL DEFAULT gen_random_uuid(),
    tenant_id uuid NOT NULL DEFAULT current_tenant_id(),
    kind text NOT NULL,
    source text NOT NULL,
    object_key text,
    sync_run_id uuid,
    status text NOT NULL DEFAULT 'uploaded',
    counts_doc jsonb NOT NULL DEFAULT '{}',
    errors_object_key text,
    applied_by uuid,
    applied_at timestamptz,
    created_at timestamptz NOT NULL DEFAULT now(),
    updated_at timestamptz NOT NULL DEFAULT now(),
    created_by uuid,
    updated_by uuid,
    version integer NOT NULL DEFAULT 1,
    CONSTRAINT pk_onboarding_imports PRIMARY KEY (id),
    CONSTRAINT uq_onboarding_imports_tenant_id_id UNIQUE (tenant_id, id),
    CONSTRAINT fk_onboarding_imports_tenant_id FOREIGN KEY (tenant_id)
        REFERENCES organisations (tenant_id) ON DELETE RESTRICT,
    CONSTRAINT ck_onboarding_imports_kind CHECK (
        kind IN ('branches', 'departments', 'doctors', 'schedules', 'fees', 'faq')
    ),
    CONSTRAINT ck_onboarding_imports_source CHECK (source IN ('csv', 'connector')),
    CONSTRAINT ck_onboarding_imports_status CHECK (
        status IN ('uploaded', 'validating', 'previewed', 'applied', 'failed', 'discarded')
    ),
    CONSTRAINT ck_onboarding_imports_counts_doc CHECK (octet_length(counts_doc::text) <= 65536),
    CONSTRAINT ck_onboarding_imports_object_keys CHECK (
        char_length(object_key) BETWEEN 1 AND 1024 AND char_length(errors_object_key) BETWEEN 1 AND 1024
    ),
    CONSTRAINT ck_onboarding_imports_version CHECK (version >= 1)
)
""",
    """
CREATE TABLE tenant_identifier_patterns (
    id uuid NOT NULL DEFAULT gen_random_uuid(),
    tenant_id uuid NOT NULL DEFAULT current_tenant_id(),
    name text NOT NULL,
    entity_label text NOT NULL,
    regex text NOT NULL,
    context_words text[] NOT NULL DEFAULT '{}',
    status text NOT NULL DEFAULT 'draft',
    tested_at timestamptz,
    created_at timestamptz NOT NULL DEFAULT now(),
    updated_at timestamptz NOT NULL DEFAULT now(),
    created_by uuid,
    updated_by uuid,
    version integer NOT NULL DEFAULT 1,
    CONSTRAINT pk_tenant_identifier_patterns PRIMARY KEY (id),
    CONSTRAINT uq_tenant_identifier_patterns_tenant_id_id UNIQUE (tenant_id, id),
    CONSTRAINT uq_tenant_identifier_patterns_tenant_id_entity_label UNIQUE (tenant_id, entity_label),
    CONSTRAINT ck_tenant_identifier_patterns_status CHECK (
        status IN ('draft', 'tested', 'active', 'disabled')
    ),
    CONSTRAINT ck_tenant_identifier_patterns_regex CHECK (char_length(regex) BETWEEN 1 AND 200),
    CONSTRAINT ck_tenant_identifier_patterns_active CHECK (status <> 'active' OR tested_at IS NOT NULL),
    CONSTRAINT ck_tenant_identifier_patterns_lengths CHECK (
        char_length(name) BETWEEN 1 AND 80 AND char_length(entity_label) BETWEEN 1 AND 60
        AND cardinality(context_words) <= 50
    ),
    CONSTRAINT ck_tenant_identifier_patterns_version CHECK (version >= 1)
)
""",
    """
CREATE TABLE eval_cases (
    id uuid NOT NULL DEFAULT gen_random_uuid(),
    tenant_id uuid NOT NULL DEFAULT current_tenant_id(),
    suite text NOT NULL,
    source_kind text NOT NULL,
    source_id uuid,
    source_ref text,
    patient_id uuid,
    input_redacted_ct bytea NOT NULL,
    expected_ct bytea NOT NULL,
    enc_key_version smallint NOT NULL,
    label_status text NOT NULL DEFAULT 'draft',
    approved_by uuid,
    created_at timestamptz NOT NULL DEFAULT now(),
    updated_at timestamptz NOT NULL DEFAULT now(),
    created_by uuid,
    updated_by uuid,
    version integer NOT NULL DEFAULT 1,
    CONSTRAINT pk_eval_cases PRIMARY KEY (id),
    CONSTRAINT uq_eval_cases_tenant_id_id UNIQUE (tenant_id, id),
    CONSTRAINT fk_eval_cases_patient_id FOREIGN KEY (tenant_id, patient_id)
        REFERENCES patients (tenant_id, id) ON DELETE RESTRICT,
    CONSTRAINT fk_eval_cases_approved_by FOREIGN KEY (tenant_id, approved_by)
        REFERENCES staff_users (tenant_id, id) ON DELETE RESTRICT,
    CONSTRAINT ck_eval_cases_label_status CHECK (label_status IN ('draft', 'approved', 'retired')),
    CONSTRAINT ck_eval_cases_suite CHECK (
        suite IN (
            'patient_assistant', 'hindi', 'family_booking', 'whatsapp', 'department_guide', 'emergency',
            'complaint_tags', 'knowledge_answers', 'summaries', 'intent_tags', 'matcher', 'bio_drafts'
        )
    ),
    CONSTRAINT ck_eval_cases_source CHECK (
        source_kind IN (
            'staff_correction', 'answer_feedback', 'interaction_summary', 'merge_decision',
            'emergency_phrase', 'manual'
        )
        AND (source_kind <> 'staff_correction' OR source_ref IS NOT NULL)
    ),
    CONSTRAINT ck_eval_cases_lengths CHECK (
        octet_length(input_redacted_ct) <= 65536 AND octet_length(expected_ct) <= 65536
        AND char_length(source_ref) BETWEEN 1 AND 200
    ),
    CONSTRAINT ck_eval_cases_version CHECK (version >= 1)
)
""",
    "CREATE INDEX ix_eval_cases_suite ON eval_cases (tenant_id, suite) WHERE label_status = 'approved'",
    """
CREATE UNIQUE INDEX ux_eval_cases_source_ref ON eval_cases (tenant_id, source_kind, source_ref)
    WHERE source_ref IS NOT NULL
""",
    "CREATE INDEX ix_eval_cases_patient ON eval_cases (tenant_id, patient_id) WHERE patient_id IS NOT NULL",
)

# An emergency department is never pay-to-confirm (E19-S02-AC6). The rule spans two tables, so each has a
# trigger; the first takes a share lock on the department, so two sessions cannot pass each other.
GUARDS = ("guard_branch_department", "guard_emergency_department")
GUARD_DDL = (
    """
CREATE FUNCTION {s}.guard_branch_department() RETURNS trigger LANGUAGE plpgsql SET search_path = '' AS $guard$
DECLARE
    emergency boolean;
BEGIN
    IF NEW.pay_to_confirm THEN
        SELECT d.is_emergency INTO emergency FROM {s}.departments d
            WHERE d.tenant_id = NEW.tenant_id AND d.id = NEW.department_id FOR SHARE;
        IF emergency THEN
            RAISE EXCEPTION USING ERRCODE = '23514', CONSTRAINT = 'branch_departments_emergency_guard',
                MESSAGE = 'an emergency department cannot ask for payment to confirm';
        END IF;
    END IF;
    RETURN NEW;
END $guard$
""",
    """
CREATE FUNCTION {s}.guard_emergency_department() RETURNS trigger LANGUAGE plpgsql SET search_path = ''
AS $guard$
BEGIN
    IF NEW.is_emergency AND EXISTS (
        SELECT FROM {s}.branch_departments b
        WHERE b.tenant_id = NEW.tenant_id AND b.department_id = NEW.id AND b.pay_to_confirm
    ) THEN
        RAISE EXCEPTION USING ERRCODE = '23514', CONSTRAINT = 'departments_emergency_guard',
            MESSAGE = 'a department that asks for payment to confirm cannot be an emergency department';
    END IF;
    RETURN NEW;
END $guard$
""",
    "REVOKE ALL ON FUNCTION {s}.guard_branch_department(), {s}.guard_emergency_department() FROM PUBLIC",
    "CREATE TRIGGER branch_departments_emergency_guard "
    "BEFORE INSERT OR UPDATE OF tenant_id, department_id, pay_to_confirm ON branch_departments "
    "FOR EACH ROW EXECUTE FUNCTION {s}.guard_branch_department()",
    "CREATE TRIGGER departments_emergency_guard BEFORE UPDATE OF is_emergency ON departments "
    "FOR EACH ROW EXECUTE FUNCTION {s}.guard_emergency_department()",
)

# The Phase 1 tables whose rows belong to a branch from here on.
BRANCH_TABLES = ("appointments", "doctor_schedules", "handoff_tickets", "emergency_alerts")
# Per table, (column, type, default): NOT NULL exactly where there is a default, so no row is rewritten.
COLUMNS: dict[str, tuple[tuple[str, str, str | None], ...]] = {
    "doctors": (
        ("specialty_code", "text", None),
        ("hpr_id", "text", None),
        ("registration_council", "text", None),
        ("registration_number", "text", None),
        ("qualifications", "text", None),
        ("languages", "text[]", "'{}'"),
        ("consult_modes", "text[]", "'{in_person}'"),
        ("bio", "text", None),
        ("bio_status", "text", "'draft'"),
        ("bio_approved_by", "uuid", None),
        ("bio_approved_at", "timestamptz", None),
        ("photo_object_key", "text", None),
        ("bio_ai_assisted", "boolean", "false"),
        ("profile_status", "text", "'draft'"),
        ("profile_submitted_by", "uuid", None),
        ("profile_submitted_at", "timestamptz", None),
        ("profile_published_by", "uuid", None),
        ("profile_published_at", "timestamptz", None),
        ("registration_checked_by", "uuid", None),
        ("registration_checked_at", "timestamptz", None),
        ("registration_check_register", "text", None),
        ("slug", "text", None),
        ("roster_role", "text", "'consultant'"),
        ("video_follow_up_window_days", "smallint", None),
        ("external_id", "text", None),
        ("created_by", "uuid", None),
        ("updated_by", "uuid", None),
    ),
    "doctor_schedules": (
        ("department_id", "uuid", None),
        ("consult_mode", "text", "'in_person'"),
        ("valid_from", "date", None),
        ("valid_to", "date", None),
        ("source", "text", "'local'"),
        ("synced_at", "timestamptz", None),
        ("overbook_limit", "smallint", "0"),
        ("external_id", "text", None),
    ),
    "doctor_leaves": (
        ("branch_id", "uuid", None),
        ("from_time", "time", None),
        ("to_time", "time", None),
    ),
    "clinic_settings": (
        ("default_locale", "text", "'en'"),
        ("enabled_locales", "text[]", "'{en}'"),
        ("settings_doc", "jsonb", """'{"schema_version": 1}'"""),
    ),
}
CHANGED_TABLES = tuple(dict.fromkeys((*COLUMNS, *BRANCH_TABLES)))
ADD_COLUMNS = {
    table: ", ".join(
        f"ADD COLUMN {name} {kind}" + (f" NOT NULL DEFAULT {default}" if default else "")
        for name, kind, default in columns
    )
    for table, columns in COLUMNS.items()
}
DROP_COLUMNS = {
    table: ", ".join(f"DROP COLUMN {name}" for name, _, _ in columns) for table, columns in COLUMNS.items()
}

INDEXES = {
    "ux_doctors_tenant_hpr": ("doctors", True, "(tenant_id, hpr_id) WHERE hpr_id IS NOT NULL"),
    "ux_doctors_tenant_slug": ("doctors", True, "(tenant_id, slug) WHERE slug IS NOT NULL"),
    "ux_doctors_tenant_external": (
        "doctors",
        True,
        "(tenant_id, external_id) WHERE external_id IS NOT NULL",
    ),
    "ix_doctors_tenant_id_active": ("doctors", False, "(tenant_id, active)"),
    "ix_doctor_schedules_tenant_doctor_weekday": (
        "doctor_schedules",
        False,
        "(tenant_id, doctor_id, weekday)",
    ),
    "ux_doctor_schedules_tenant_external": (
        "doctor_schedules",
        True,
        "(tenant_id, external_id) WHERE external_id IS NOT NULL",
    ),
    "ux_doctor_leaves_full_day": (
        "doctor_leaves",
        True,
        "(tenant_id, doctor_id, leave_date) WHERE from_time IS NULL",
    ),
}
PHASE1_INDEXES = {
    "ix_doctors_active": ("doctors", "(active)"),
    "ix_doctor_schedules_doctor_id_weekday": ("doctor_schedules", "(doctor_id, weekday)"),
}
CHECKS = {
    "ck_doctors_bio_approval": (
        "doctors",
        "CHECK (bio_status <> 'approved' OR (bio_approved_by IS NOT NULL AND bio_approved_at IS NOT NULL))",
    ),
    "ck_doctors_bio_status": ("doctors", "CHECK (bio_status IN ('draft', 'pending_approval', 'approved'))"),
    "ck_doctors_profile_status": (
        "doctors",
        "CHECK (profile_status IN ('draft', 'pending_approval', 'published', 'unpublished'))",
    ),
    "ck_doctors_profile_published": (
        "doctors",
        "CHECK (profile_status <> 'published' OR (profile_published_by IS NOT NULL "
        "AND profile_published_at IS NOT NULL AND slug IS NOT NULL "
        "AND profile_published_by IS DISTINCT FROM profile_submitted_by))",
    ),
    "ck_doctors_slug": ("doctors", "CHECK (slug ~ '^[a-z0-9-]{3,80}$')"),
    "ck_doctors_registration_check": (
        "doctors",
        "CHECK ((registration_checked_by IS NULL) = (registration_checked_at IS NULL) "
        "AND (registration_checked_by IS NULL) = (registration_check_register IS NULL) "
        "AND (registration_checked_by IS NULL "
        "OR registration_checked_by IS DISTINCT FROM profile_submitted_by))",
    ),
    "ck_doctors_roster_role": (
        "doctors",
        "CHECK (roster_role IN ('consultant', 'resident', 'junior_doctor'))",
    ),
    "ck_doctors_video_window": ("doctors", "CHECK (video_follow_up_window_days BETWEEN 1 AND 180)"),
    "ck_doctors_consult_modes": (
        "doctors",
        "CHECK (consult_modes <@ ARRAY['in_person', 'video'] AND cardinality(consult_modes) BETWEEN 1 AND 2)",
    ),
    "ck_doctors_lengths": (
        "doctors",
        "CHECK (char_length(specialty_code) BETWEEN 1 AND 40 AND char_length(hpr_id) BETWEEN 1 AND 64 "
        "AND char_length(registration_council) <= 120 AND char_length(registration_number) <= 60 "
        "AND char_length(qualifications) <= 300 AND cardinality(languages) <= 20 "
        "AND char_length(bio) <= 1500 AND char_length(photo_object_key) BETWEEN 1 AND 1024 "
        "AND char_length(registration_check_register) BETWEEN 1 AND 200 "
        "AND char_length(external_id) BETWEEN 1 AND 100)",
    ),
    "ck_doctor_schedules_validity": ("doctor_schedules", "CHECK (valid_to >= valid_from)"),
    "ck_doctor_schedules_overbook": ("doctor_schedules", "CHECK (overbook_limit BETWEEN 0 AND 10)"),
    "ck_doctor_schedules_consult_mode": (
        "doctor_schedules",
        "CHECK (consult_mode IN ('in_person', 'video'))",
    ),
    "ck_doctor_schedules_source": ("doctor_schedules", "CHECK (source IN ('local', 'his', 'import'))"),
    "ck_doctor_schedules_external_id": (
        "doctor_schedules",
        "CHECK (char_length(external_id) BETWEEN 1 AND 100)",
    ),
    "ck_doctor_leaves_part_day": (
        "doctor_leaves",
        "CHECK ((from_time IS NULL) = (to_time IS NULL) AND (to_time IS NULL OR to_time > from_time))",
    ),
    "ck_clinic_settings_locales": (
        "clinic_settings",
        "CHECK (default_locale = ANY (enabled_locales) AND cardinality(enabled_locales) BETWEEN 1 AND 30 "
        "AND char_length(default_locale) BETWEEN 2 AND 35)",
    ),
    "ck_clinic_settings_settings_doc": (
        "clinic_settings",
        "CHECK (jsonb_typeof(settings_doc) = 'object' AND octet_length(settings_doc::text) <= 65536)",
    ),
}
FOREIGN_KEYS = (
    tenant_key("doctors", "bio_approved_by", "staff_users"),
    tenant_key("doctors", "profile_submitted_by", "staff_users"),
    tenant_key("doctors", "profile_published_by", "staff_users"),
    tenant_key("doctors", "registration_checked_by", "staff_users"),
    *(tenant_key(table, "branch_id", "branches") for table in (*BRANCH_TABLES, "doctor_leaves")),
    tenant_key("doctor_schedules", "department_id", "departments"),
    # A roster row only at a branch the doctor is linked to.
    ForeignKey(
        "fk_doctor_schedules_doctor_branch",
        "doctor_schedules",
        ("tenant_id", "doctor_id", "branch_id"),
        "doctor_branches",
        ("tenant_id", "doctor_id", "branch_id"),
    ),
)
# Keys of 0010's tables to the tables made here (rule M-15).
IDENTITY_KEYS = (
    tenant_key("memberships", "branch_id", "branches"),
    tenant_key("memberships", "department_id", "departments"),
    tenant_key("idp_group_mappings", "branch_id", "branches"),
    tenant_key("idp_group_mappings", "department_id", "departments"),
    tenant_key("access_reviews", "branch_id", "branches"),
)
ROSTER_EXCLUSION = "ex_doctor_schedules_no_overlap"
# The date only turns two local times into a range; every function here is immutable.
ROSTER_EXCLUSION_DDL = (
    "ALTER TABLE doctor_schedules ADD CONSTRAINT ex_doctor_schedules_no_overlap EXCLUDE USING gist ("
    "tenant_id WITH =, doctor_id WITH =, weekday WITH =, "
    "tsrange(date '2000-01-03' + start_time, date '2000-01-03' + end_time) WITH &&, "
    "daterange(valid_from, valid_to, '[]') WITH &&)"
)
SINGLE_ROW = "ck_clinic_settings_single_row"
SETTINGS_KEY_INDEX = "pk_clinic_settings_next"  # renamed to pk_clinic_settings as it becomes the key
LEAVES_KEY = "uq_doctor_leaves_doctor_id_leave_date"

OVERLAPPING_BLOCKS = text(
    "SELECT count(*) FROM doctor_schedules a JOIN doctor_schedules b ON a.doctor_id = b.doctor_id "
    "AND a.weekday = b.weekday AND a.id < b.id AND a.start_time < b.end_time AND b.start_time < a.end_time"
)
UNUSABLE_SETTINGS = text(
    "SELECT count(*) FROM clinic_settings WHERE phone !~ '^\\+[1-9][0-9]{6,14}$' "
    "OR char_length(address) NOT BETWEEN 1 AND 500 OR char_length(clinic_name) = 0"
)
INSERT_MAIN_BRANCH = text(
    "INSERT INTO branches (id, tenant_id, code, name, kind, address, phone, status) "
    "SELECT CAST(:branch AS uuid), s.tenant_id, 'main', left(s.clinic_name, 120), o.kind, s.address, "
    "s.phone, 'active' FROM clinic_settings s JOIN organisations o USING (tenant_id) RETURNING id"
)
LINK_DOCTORS = text(
    "INSERT INTO doctor_branches (tenant_id, doctor_id, branch_id) "
    "SELECT tenant_id, id, CAST(:branch AS uuid) FROM doctors"
)


def _refuse_upgrade(bind: Connection) -> None:
    others = count_rows(bind, dict.fromkeys(BRANCH_TABLES, OTHER_TENANT))
    with as_tenant(bind, TENANT_1_ID):
        overlaps = bind.execute(OVERLAPPING_BLOCKS).scalar_one()
        unusable = bind.execute(UNUSABLE_SETTINGS).scalar_one()
    if others:
        raise RuntimeError(
            f"0011 upgrade refused: rows of tenants other than tenant 1 exist {others}. The branch this "
            "revision makes is tenant 1's; their rows would have none."
        )
    if overlaps:
        raise RuntimeError(
            f"0011 upgrade refused: {overlaps} pair(s) of roster blocks of one doctor overlap. Correct them "
            "in the schedule screen, then upgrade again."
        )
    if unusable:
        raise RuntimeError(
            "0011 upgrade refused: the clinic settings have no name or address, an address over 500 "
            "characters, or a phone number that is not in international form (+, country code, digits). "
            "Correct them in the settings screen, then upgrade again."
        )


def _count(bind: Connection, column: str) -> dict[str, int]:
    """Rows of each branch table with a value in `column`; `*` counts every row."""
    counts = " UNION ALL ".join(
        f"SELECT '{table}' AS table_name, count({column}) AS found FROM {table}"  # noqa: S608  # fixed names
        for table in BRANCH_TABLES
    )
    return {row.table_name: row.found for row in bind.execute(text(counts)).all()}


def _create_org(where: Target, bind: Connection) -> None:
    """Everything that must appear together; it commits with the unfinished-run mark."""
    create_tables(where, TABLE_DDL, TABLES)
    run_together(statement.format(s=where.schema) for statement in GUARD_DDL)
    lock_tables(CHANGED_TABLES)  # before the links, so no doctor is added without one
    with as_tenant(bind, TENANT_1_ID):
        main = bind.execute(INSERT_MAIN_BRANCH, {"branch": MAIN_BRANCH_ID}).scalar_one_or_none()
        if main is not None:
            bind.execute(LINK_DOCTORS, {"branch": MAIN_BRANCH_ID})
        default = f"DEFAULT '{MAIN_BRANCH_ID}'" if main is not None else ""
        before = _count(bind, "*")
        run_together(
            [f"ALTER TABLE {table} {columns}" for table, columns in ADD_COLUMNS.items()]
            + [f"ALTER TABLE {table} ADD COLUMN branch_id uuid {default}" for table in BRANCH_TABLES]
            + [f"ALTER TABLE {table} ALTER COLUMN branch_id DROP DEFAULT" for table in BRANCH_TABLES]
        )
        after = _count(bind, "branch_id" if main is not None else "*")
    if before != after:
        raise RuntimeError(f"0011 upgrade stopped: rows before {before}, at the main branch {after}")
    print(json.dumps({"report": "main_branch", "created": main is not None, "rows": after}), flush=True)


def upgrade() -> None:
    where = target()
    bind = op.get_bind()
    if not existing_tables(bind, ("branches",)):  # else a run that stopped in the steps below goes on
        _refuse_upgrade(bind)
        _create_org(where, bind)
    with step_by_step(op.get_context(), where.schema, "upgrade", "0010", revision):
        steps = Steps(revision, "upgrade", where)
        for name, (table, unique, key) in INDEXES.items():
            steps.build_index(name, table, key, unique=unique)
        steps.add_checks(CHECKS)
        steps.add_foreign_keys((*FOREIGN_KEYS, *IDENTITY_KEYS))
        if ROSTER_EXCLUSION not in steps.constraints():
            steps.run(f"added {ROSTER_EXCLUSION}", ROSTER_EXCLUSION_DDL)
        if SINGLE_ROW in steps.constraints():
            steps.build_index(SETTINGS_KEY_INDEX, "clinic_settings", "(tenant_id)", unique=True)
            steps.run(
                "moved pk_clinic_settings to tenant_id",
                "ALTER TABLE clinic_settings DROP CONSTRAINT ck_clinic_settings_single_row, "
                "DROP CONSTRAINT pk_clinic_settings, "
                "ADD CONSTRAINT pk_clinic_settings PRIMARY KEY USING INDEX pk_clinic_settings_next",
            )
        steps.drop_constraint("doctor_leaves", LEAVES_KEY)
        for name in PHASE1_INDEXES:
            steps.drop_index(name)
    steps.report()


def _written_since() -> dict[str, str]:
    """Per table, the condition of the rows that hold something this revision did not write."""
    conditions = dict.fromkeys(TABLES, "true")
    conditions["branches"] = f"id <> '{MAIN_BRANCH_ID}' OR version > 1"
    conditions["doctor_branches"] = f"branch_id <> '{MAIN_BRANCH_ID}' OR status <> 'active'"
    for table, columns in COLUMNS.items():
        conditions[table] = " OR ".join(
            f"{name} <> {default}" if default else f"{name} IS NOT NULL" for name, _, default in columns
        )
    return conditions


def _refuse_downgrade(bind: Connection) -> None:
    settings = count_rows(bind, {"clinic_settings": "true"}).get("clinic_settings", 0)
    leaves = count_rows(
        bind,
        {
            "doctor_leaves": "(doctor_id, leave_date) IN (SELECT l.doctor_id, l.leave_date "
            "FROM doctor_leaves l GROUP BY 1, 2 HAVING count(*) > 1)"
        },
    ).get("doctor_leaves", 0)
    if settings > 1 or leaves:
        raise RuntimeError(
            f"0011 downgrade refused: {settings} settings row(s), and {leaves} leave(s) that share a doctor "
            "and a day. Phase 1 holds one settings row, and one leave per doctor and day; no flag overrides "
            "this."
        )


def downgrade() -> None:
    where = target()
    bind = op.get_bind()
    written = _written_since()
    _refuse_downgrade(bind)
    refuse_data_loss(revision, written)
    with step_by_step(op.get_context(), where.schema, "downgrade", revision, "0010"):
        steps = Steps(revision, "downgrade", where)
        for name, (table, key) in PHASE1_INDEXES.items():
            steps.build_index(name, table, key)
        if LEAVES_KEY not in steps.constraints():
            steps.build_index(LEAVES_KEY, "doctor_leaves", "(doctor_id, leave_date)", unique=True)
            steps.run(
                f"attached {LEAVES_KEY}",
                "ALTER TABLE doctor_leaves ADD CONSTRAINT uq_doctor_leaves_doctor_id_leave_date "
                "UNIQUE USING INDEX uq_doctor_leaves_doctor_id_leave_date",
            )
        steps.drop_index("ix_doctors_tenant_id_active")
        steps.drop_index("ix_doctor_schedules_tenant_doctor_weekday")
        if SINGLE_ROW in steps.constraints():  # an upgrade that stopped before it moved the key
            steps.drop_index(SETTINGS_KEY_INDEX)
        else:
            steps.build_index(SETTINGS_KEY_INDEX, "clinic_settings", "(id)", unique=True)
            steps.run(
                "moved pk_clinic_settings to id",
                "ALTER TABLE clinic_settings DROP CONSTRAINT pk_clinic_settings, "
                "ADD CONSTRAINT pk_clinic_settings PRIMARY KEY USING INDEX pk_clinic_settings_next, "
                "ADD CONSTRAINT ck_clinic_settings_single_row CHECK (id = 1)",
            )
    lock_tables((*CHANGED_TABLES, *TABLES))
    refuse_data_loss(revision, written)  # again, now that nothing can be written any more
    # The other indexes, checks and keys of the new columns go with the columns; this one uses them in an
    # expression, so it holds them.
    op.execute("ALTER TABLE doctor_schedules DROP CONSTRAINT IF EXISTS ex_doctor_schedules_no_overlap")
    run_together(
        [f"ALTER TABLE {key.table} DROP CONSTRAINT IF EXISTS {key.name}" for key in IDENTITY_KEYS]
        + [f"ALTER TABLE {table} DROP COLUMN branch_id" for table in BRANCH_TABLES]
        + [f"ALTER TABLE {table} {columns}" for table, columns in DROP_COLUMNS.items()]
    )
    drop_tables(revision, TABLES, in_use={table: written[table] for table in TABLES})
    run_together(f"DROP FUNCTION {where.schema}.{guard}()" for guard in GUARDS)
    steps.report()
