"""Integration and analytics: connectors with rotating credentials, mappings and sync runs, signed outbound
webhooks, KPI targets, branch groups, scheduled exports and the analytics roll-ups (data LLD 3.14, 3.16, 4.1
rules M-5, M-11 to M-13, M-15; epics E04, E12, E13 and E22).

Expand revision for release R2, run as clinic_migrator with search_path set to the tenant schema (env.py).

1. Twelve tables of the tenant schema, born final (rule M-11) in the transaction that writes the version row.
2. Five roll-up tables in the analytics schema of the run (data LLD 3.16; `analytics` for the dev schemas,
   `analytics_test_<set>` for a test set): kpi_daily, fact_opd_visits, fact_bookings, fact_conversations
   and fact_enquiries. They are ordinary tables under template T1, because a materialized view cannot carry
   a policy. The scheduler's maintenance role rebuilds them, so it alone writes them; the app role and the
   analytics role read them (E22-S01, E22-S11). Only kpi_daily and fact_enquiries have the key to
   organisations that the data LLD lists; no roll-up has a key to a branch or doctor, so a roll-up never
   blocks a deactivation.
3. The keys of four earlier columns (rule M-15): onboarding_imports.sync_run_id (0011),
   his_slots.connector_id (0017), dead_letters.connector_id (0010) and rights_requests.export_id (0022).
   The parents are new and empty, so a value in any of those columns points nowhere and stops the upgrade at
   that key (the step and SQLSTATE only).

connector_types, code_system_versions and code_system_concepts are platform tables (data LLD 3.14); they come
with the platform revision of the first build that needs them.

Downgrade: refuses, with counts only, while the new tables hold rows (rule M-12; -x allow_data_loss=0026
overrides it), then drops the four keys and the tables.

Revision ID: 0026
Revises: 0025
Create Date: 2026-12-20
"""

from collections.abc import Iterator, Sequence
from contextlib import contextmanager

from alembic import op

from newtables import LOCK_TIMEOUT, Target, checked, create_tables, drop_tables, run_together, target
from steps import Steps, tenant_key

revision: str = "0026"
down_revision: str | None = "0025"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None
PHASE = "expand"

TABLES = (
    "connectors", "connector_credentials", "connector_mappings", "sync_runs",
    "outbound_webhook_subscriptions", "outbound_webhook_deliveries", "kpi_targets", "branch_groups",
    "branch_group_members", "export_schedules", "export_recipients", "export_jobs",
)  # fmt: skip
ROLLUPS = ("kpi_daily", "fact_opd_visits", "fact_bookings", "fact_conversations", "fact_enquiries")
EARLIER_KEYS = (
    tenant_key("onboarding_imports", "sync_run_id", "sync_runs"),
    tenant_key("his_slots", "connector_id", "connectors"),
    tenant_key("dead_letters", "connector_id", "connectors"),
    tenant_key("rights_requests", "export_id", "export_jobs"),
)

TABLE_DDL = (
    """
CREATE TABLE connectors (
    id uuid NOT NULL DEFAULT gen_random_uuid(),
    tenant_id uuid NOT NULL DEFAULT current_tenant_id(),
    connector_type_code text NOT NULL,
    adapter_version text NOT NULL,
    mapping_version integer NOT NULL DEFAULT 1,
    name text NOT NULL,
    environment text NOT NULL,
    branch_id uuid,
    endpoint_url text,
    settings_doc jsonb NOT NULL DEFAULT '{"schema_version": 1}',
    masters_doc jsonb NOT NULL DEFAULT '{"schema_version": 1}',
    schedule_doc jsonb NOT NULL DEFAULT '{"schema_version": 1}',
    status text NOT NULL DEFAULT 'draft',
    circuit_state text NOT NULL DEFAULT 'closed',
    last_success_at timestamptz,
    last_error_at timestamptz,
    last_error_code text,
    activated_at timestamptz,
    created_at timestamptz NOT NULL DEFAULT now(),
    updated_at timestamptz NOT NULL DEFAULT now(),
    created_by uuid,
    updated_by uuid,
    version integer NOT NULL DEFAULT 1,
    CONSTRAINT pk_connectors PRIMARY KEY (id),
    CONSTRAINT uq_connectors_tenant_id_id UNIQUE (tenant_id, id),
    CONSTRAINT uq_connectors_tenant_id_name UNIQUE (tenant_id, name),
    CONSTRAINT ck_connectors_https CHECK (endpoint_url IS NULL OR endpoint_url LIKE 'https://%'),
    CONSTRAINT ck_connectors_connector_type_code CHECK (connector_type_code ~ '^[a-z0-9_]{1,40}$'),
    CONSTRAINT ck_connectors_environment CHECK (environment IN ('sandbox', 'production')),
    CONSTRAINT ck_connectors_settings_doc CHECK (octet_length(settings_doc::text) <= 65536),
    CONSTRAINT ck_connectors_masters_doc CHECK (octet_length(masters_doc::text) <= 65536),
    CONSTRAINT ck_connectors_schedule_doc CHECK (octet_length(schedule_doc::text) <= 65536),
    CONSTRAINT ck_connectors_status CHECK (status IN ('draft', 'testing', 'active', 'paused', 'disabled',
        'error')),
    CONSTRAINT ck_connectors_circuit_state CHECK (circuit_state IN ('closed', 'open', 'half_open')),
    CONSTRAINT ck_connectors_mapping_version CHECK (mapping_version >= 1),
    CONSTRAINT ck_connectors_version CHECK (version >= 1),
    CONSTRAINT ck_connectors_text CHECK (char_length(adapter_version) BETWEEN 1 AND 40 AND char_length(name)
        BETWEEN 1 AND 120 AND char_length(endpoint_url) BETWEEN 9 AND 2048 AND char_length(last_error_code)
        BETWEEN 1 AND 100),
    CONSTRAINT fk_connectors_branch_id FOREIGN KEY (tenant_id, branch_id) REFERENCES branches (tenant_id,
        id) ON DELETE RESTRICT,
    CONSTRAINT fk_connectors_tenant_id FOREIGN KEY (tenant_id) REFERENCES organisations (tenant_id) ON
        DELETE RESTRICT
)""",
    "CREATE INDEX ix_connectors_status ON connectors (tenant_id, status)",
    """
CREATE TABLE connector_credentials (
    id uuid NOT NULL DEFAULT gen_random_uuid(),
    tenant_id uuid NOT NULL DEFAULT current_tenant_id(),
    connector_id uuid NOT NULL,
    version_no integer NOT NULL,
    kind text NOT NULL,
    secret_ct bytea NOT NULL,
    enc_key_version smallint NOT NULL,
    fingerprint text NOT NULL,
    status text NOT NULL DEFAULT 'active',
    retire_after timestamptz,
    tested_at timestamptz,
    rotated_by uuid,
    created_at timestamptz NOT NULL DEFAULT now(),
    updated_at timestamptz NOT NULL DEFAULT now(),
    created_by uuid,
    updated_by uuid,
    version integer NOT NULL DEFAULT 1,
    CONSTRAINT pk_connector_credentials PRIMARY KEY (id),
    CONSTRAINT uq_connector_credentials_tenant_id_id UNIQUE (tenant_id, id),
    CONSTRAINT uq_connector_credentials_version UNIQUE (tenant_id, connector_id, version_no),
    CONSTRAINT ck_connector_credentials_kind CHECK (kind IN ('client_secret', 'api_key', 'basic',
        'certificate', 'db_password', 'sftp_key')),
    CONSTRAINT ck_connector_credentials_status CHECK (status IN ('active', 'previous', 'retired')),
    CONSTRAINT ck_connector_credentials_version_no CHECK (version_no >= 1),
    CONSTRAINT ck_connector_credentials_enc_key_version CHECK (enc_key_version >= 1),
    CONSTRAINT ck_connector_credentials_version CHECK (version >= 1),
    CONSTRAINT ck_connector_credentials_text CHECK (char_length(fingerprint) BETWEEN 1 AND 100),
    CONSTRAINT fk_connector_credentials_connector_id FOREIGN KEY (tenant_id, connector_id) REFERENCES
        connectors (tenant_id, id) ON DELETE CASCADE,
    CONSTRAINT fk_connector_credentials_rotated_by FOREIGN KEY (tenant_id, rotated_by) REFERENCES
        staff_users (tenant_id, id) ON DELETE RESTRICT
)""",
    "CREATE UNIQUE INDEX ux_connector_credentials_active ON connector_credentials (tenant_id, "
    "connector_id, kind) WHERE status = 'active'",
    """
CREATE TABLE connector_mappings (
    id uuid NOT NULL DEFAULT gen_random_uuid(),
    tenant_id uuid NOT NULL DEFAULT current_tenant_id(),
    connector_id uuid NOT NULL,
    entity text NOT NULL,
    external_system text NOT NULL,
    external_code text NOT NULL,
    internal_id uuid,
    internal_code text,
    direction text NOT NULL DEFAULT 'both',
    status text NOT NULL DEFAULT 'active',
    validated_at timestamptz,
    content_hash bytea,
    validation_status text NOT NULL DEFAULT 'not_applicable',
    code_system_version text,
    last_synced_at timestamptz,
    created_at timestamptz NOT NULL DEFAULT now(),
    updated_at timestamptz NOT NULL DEFAULT now(),
    created_by uuid,
    updated_by uuid,
    version integer NOT NULL DEFAULT 1,
    CONSTRAINT pk_connector_mappings PRIMARY KEY (id),
    CONSTRAINT uq_connector_mappings_tenant_id_id UNIQUE (tenant_id, id),
    CONSTRAINT uq_connector_mappings_external UNIQUE (tenant_id, connector_id, entity, external_system,
        external_code),
    CONSTRAINT ck_connector_mappings_validation CHECK (validation_status IN ('not_applicable', 'validated',
        'unvalidated') AND (validation_status = 'validated') = (code_system_version IS NOT NULL)),
    CONSTRAINT ck_connector_mappings_target CHECK (internal_id IS NOT NULL OR internal_code IS NOT NULL),
    CONSTRAINT ck_connector_mappings_entity CHECK (entity IN ('doctor', 'department', 'branch', 'schedule',
        'visit_type', 'test', 'tariff', 'payer', 'field')),
    CONSTRAINT ck_connector_mappings_direction CHECK (direction IN ('inbound', 'outbound', 'both')),
    CONSTRAINT ck_connector_mappings_status CHECK (status IN ('active', 'retired')),
    CONSTRAINT ck_connector_mappings_content_hash CHECK (octet_length(content_hash) = 32),
    CONSTRAINT ck_connector_mappings_version CHECK (version >= 1),
    CONSTRAINT ck_connector_mappings_text CHECK (char_length(external_system) BETWEEN 1 AND 200 AND
        char_length(external_code) BETWEEN 1 AND 255 AND char_length(internal_code) BETWEEN 1 AND 255 AND
        char_length(code_system_version) BETWEEN 1 AND 100),
    CONSTRAINT fk_connector_mappings_connector_id FOREIGN KEY (tenant_id, connector_id) REFERENCES
        connectors (tenant_id, id) ON DELETE CASCADE
)""",
    "CREATE INDEX ix_connector_mappings_internal ON connector_mappings (tenant_id, connector_id, entity, "
    "internal_id) WHERE internal_id IS NOT NULL",
    """
CREATE TABLE sync_runs (
    id uuid NOT NULL DEFAULT gen_random_uuid(),
    tenant_id uuid NOT NULL DEFAULT current_tenant_id(),
    connector_id uuid NOT NULL,
    entity text NOT NULL,
    trigger text NOT NULL,
    dry_run boolean NOT NULL DEFAULT false,
    status text NOT NULL DEFAULT 'queued',
    started_at timestamptz,
    finished_at timestamptz,
    counts_doc jsonb NOT NULL DEFAULT '{}',
    cursor_doc jsonb,
    lag_seconds integer,
    error_code text,
    errors_object_key text,
    source_object_key text,
    file_sha256 bytea,
    created_at timestamptz NOT NULL DEFAULT now(),
    updated_at timestamptz NOT NULL DEFAULT now(),
    created_by uuid,
    updated_by uuid,
    version integer NOT NULL DEFAULT 1,
    CONSTRAINT pk_sync_runs PRIMARY KEY (id),
    CONSTRAINT uq_sync_runs_tenant_id_id UNIQUE (tenant_id, id),
    CONSTRAINT ck_sync_runs_file CHECK ((source_object_key IS NULL) = (file_sha256 IS NULL)),
    CONSTRAINT ck_sync_runs_entity CHECK (entity IN ('doctors', 'schedules', 'slots', 'patients', 'tariffs',
        'reports')),
    CONSTRAINT ck_sync_runs_trigger CHECK (trigger IN ('schedule', 'manual', 'inbound', 'import')),
    CONSTRAINT ck_sync_runs_status CHECK (status IN ('queued', 'running', 'succeeded', 'partial', 'failed',
        'cancelled')),
    CONSTRAINT ck_sync_runs_counts_doc CHECK (octet_length(counts_doc::text) <= 65536),
    CONSTRAINT ck_sync_runs_cursor_doc CHECK (octet_length(cursor_doc::text) <= 65536),
    CONSTRAINT ck_sync_runs_file_sha256 CHECK (octet_length(file_sha256) = 32),
    CONSTRAINT ck_sync_runs_lag_seconds CHECK (lag_seconds >= 0),
    CONSTRAINT ck_sync_runs_version CHECK (version >= 1),
    CONSTRAINT ck_sync_runs_text CHECK (char_length(error_code) BETWEEN 1 AND 100 AND
        char_length(errors_object_key) BETWEEN 1 AND 1024 AND char_length(source_object_key) BETWEEN 1 AND
        1024),
    CONSTRAINT fk_sync_runs_connector_id FOREIGN KEY (tenant_id, connector_id) REFERENCES connectors
        (tenant_id, id) ON DELETE RESTRICT
)""",
    "CREATE INDEX ix_sync_runs_file ON sync_runs (tenant_id, connector_id, file_sha256) WHERE file_sha256 "
    "IS NOT NULL",
    "CREATE INDEX ix_sync_runs_connector ON sync_runs (tenant_id, connector_id, started_at DESC)",
    """
CREATE TABLE outbound_webhook_subscriptions (
    id uuid NOT NULL DEFAULT gen_random_uuid(),
    tenant_id uuid NOT NULL DEFAULT current_tenant_id(),
    name text NOT NULL,
    url text NOT NULL,
    event_types text[] NOT NULL,
    secret_ct bytea NOT NULL,
    previous_secret_ct bytea,
    previous_secret_expires_at timestamptz,
    enc_key_version smallint NOT NULL,
    approved_fields_doc jsonb,
    fields_approved_by uuid,
    fields_approved_at timestamptz,
    status text NOT NULL DEFAULT 'active',
    consecutive_failures integer NOT NULL DEFAULT 0,
    disabled_reason text,
    created_at timestamptz NOT NULL DEFAULT now(),
    updated_at timestamptz NOT NULL DEFAULT now(),
    created_by uuid,
    updated_by uuid,
    version integer NOT NULL DEFAULT 1,
    CONSTRAINT pk_outbound_webhook_subscriptions PRIMARY KEY (id),
    CONSTRAINT uq_outbound_webhook_subscriptions_tenant_id_id UNIQUE (tenant_id, id),
    CONSTRAINT ck_outbound_webhook_subscriptions_https CHECK (url LIKE 'https://%'),
    CONSTRAINT ck_outbound_webhook_subscriptions_rotation CHECK ((previous_secret_ct IS NULL) =
        (previous_secret_expires_at IS NULL)),
    CONSTRAINT ck_outbound_webhook_subscriptions_fields CHECK (approved_fields_doc IS NULL OR
        (fields_approved_by IS NOT NULL AND fields_approved_at IS NOT NULL)),
    CONSTRAINT ck_outbound_webhook_subscriptions_event_types CHECK (cardinality(event_types) BETWEEN 1 AND
        50),
    CONSTRAINT ck_outbound_webhook_subscriptions_approved_fields_doc CHECK
        (octet_length(approved_fields_doc::text) <= 65536),
    CONSTRAINT ck_outbound_webhook_subscriptions_status CHECK (status IN ('active', 'paused', 'disabled')),
    CONSTRAINT ck_outbound_webhook_subscriptions_consecutive_failures CHECK (consecutive_failures >= 0),
    CONSTRAINT ck_outbound_webhook_subscriptions_enc_key_version CHECK (enc_key_version >= 1),
    CONSTRAINT ck_outbound_webhook_subscriptions_version CHECK (version >= 1),
    CONSTRAINT ck_outbound_webhook_subscriptions_text CHECK (char_length(name) BETWEEN 1 AND 120 AND
        char_length(url) BETWEEN 9 AND 2048 AND char_length(disabled_reason) BETWEEN 1 AND 500),
    CONSTRAINT fk_outbound_webhook_subscriptions_fields_approved_by FOREIGN KEY (tenant_id,
        fields_approved_by) REFERENCES staff_users (tenant_id, id) ON DELETE RESTRICT,
    CONSTRAINT fk_outbound_webhook_subscriptions_tenant_id FOREIGN KEY (tenant_id) REFERENCES organisations
        (tenant_id) ON DELETE RESTRICT
)""",
    """
CREATE TABLE outbound_webhook_deliveries (
    id uuid NOT NULL DEFAULT gen_random_uuid(),
    tenant_id uuid NOT NULL DEFAULT current_tenant_id(),
    subscription_id uuid NOT NULL,
    outbox_event_id uuid NOT NULL,
    event_type text NOT NULL,
    status text NOT NULL DEFAULT 'pending',
    attempts smallint NOT NULL DEFAULT 0,
    next_attempt_at timestamptz NOT NULL DEFAULT now(),
    last_status_code smallint,
    last_error text,
    delivered_at timestamptz,
    created_at timestamptz NOT NULL DEFAULT now(),
    updated_at timestamptz NOT NULL DEFAULT now(),
    created_by uuid,
    updated_by uuid,
    version integer NOT NULL DEFAULT 1,
    CONSTRAINT pk_outbound_webhook_deliveries PRIMARY KEY (id),
    CONSTRAINT uq_outbound_webhook_deliveries_tenant_id_id UNIQUE (tenant_id, id),
    CONSTRAINT uq_outbound_webhook_deliveries_once UNIQUE (tenant_id, subscription_id, outbox_event_id),
    CONSTRAINT ck_outbound_webhook_deliveries_status CHECK (status IN ('pending', 'delivered', 'failed',
        'dead')),
    CONSTRAINT ck_outbound_webhook_deliveries_numbers CHECK (attempts >= 0 AND last_status_code BETWEEN 100
        AND 599),
    CONSTRAINT ck_outbound_webhook_deliveries_version CHECK (version >= 1),
    CONSTRAINT ck_outbound_webhook_deliveries_text CHECK (char_length(event_type) BETWEEN 1 AND 100 AND
        char_length(last_error) BETWEEN 1 AND 200),
    CONSTRAINT fk_outbound_webhook_deliveries_subscription_id FOREIGN KEY (tenant_id, subscription_id)
        REFERENCES outbound_webhook_subscriptions (tenant_id, id) ON DELETE RESTRICT,
    CONSTRAINT fk_outbound_webhook_deliveries_outbox_event_id FOREIGN KEY (tenant_id, outbox_event_id)
        REFERENCES outbox_events (tenant_id, id) ON DELETE RESTRICT
)""",
    "CREATE INDEX ix_outbound_webhook_deliveries_due ON outbound_webhook_deliveries (next_attempt_at) "
    "WHERE status = 'pending'",
    """
CREATE TABLE kpi_targets (
    id uuid NOT NULL DEFAULT gen_random_uuid(),
    tenant_id uuid NOT NULL DEFAULT current_tenant_id(),
    kpi_code text NOT NULL,
    branch_id uuid,
    target_value numeric(12,4) NOT NULL,
    direction text NOT NULL,
    effective_from date NOT NULL,
    created_at timestamptz NOT NULL DEFAULT now(),
    updated_at timestamptz NOT NULL DEFAULT now(),
    created_by uuid,
    updated_by uuid,
    version integer NOT NULL DEFAULT 1,
    CONSTRAINT pk_kpi_targets PRIMARY KEY (id),
    CONSTRAINT uq_kpi_targets_tenant_id_id UNIQUE (tenant_id, id),
    CONSTRAINT uq_kpi_targets_scope UNIQUE NULLS NOT DISTINCT (tenant_id, kpi_code, branch_id,
        effective_from),
    CONSTRAINT ck_kpi_targets_kpi_code CHECK (kpi_code ~ '^[a-z0-9_]{1,40}$'),
    CONSTRAINT ck_kpi_targets_direction CHECK (direction IN ('higher_is_better', 'lower_is_better')),
    CONSTRAINT ck_kpi_targets_version CHECK (version >= 1),
    CONSTRAINT fk_kpi_targets_branch_id FOREIGN KEY (tenant_id, branch_id) REFERENCES branches (tenant_id,
        id) ON DELETE RESTRICT
)""",
    """
CREATE TABLE branch_groups (
    id uuid NOT NULL DEFAULT gen_random_uuid(),
    tenant_id uuid NOT NULL DEFAULT current_tenant_id(),
    name text NOT NULL,
    kind text NOT NULL,
    created_at timestamptz NOT NULL DEFAULT now(),
    updated_at timestamptz NOT NULL DEFAULT now(),
    created_by uuid,
    updated_by uuid,
    version integer NOT NULL DEFAULT 1,
    CONSTRAINT pk_branch_groups PRIMARY KEY (id),
    CONSTRAINT uq_branch_groups_tenant_id_id UNIQUE (tenant_id, id),
    CONSTRAINT uq_branch_groups_tenant_id_name UNIQUE (tenant_id, name),
    CONSTRAINT ck_branch_groups_kind CHECK (kind IN ('region', 'cluster', 'legal_entity', 'custom')),
    CONSTRAINT ck_branch_groups_version CHECK (version >= 1),
    CONSTRAINT ck_branch_groups_text CHECK (char_length(name) BETWEEN 1 AND 120),
    CONSTRAINT fk_branch_groups_tenant_id FOREIGN KEY (tenant_id) REFERENCES organisations (tenant_id) ON
        DELETE RESTRICT
)""",
    """
CREATE TABLE branch_group_members (
    tenant_id uuid NOT NULL DEFAULT current_tenant_id(),
    branch_group_id uuid NOT NULL,
    branch_id uuid NOT NULL,
    created_at timestamptz NOT NULL DEFAULT now(),
    CONSTRAINT pk_branch_group_members PRIMARY KEY (branch_group_id, branch_id),
    CONSTRAINT fk_branch_group_members_branch_group_id FOREIGN KEY (tenant_id, branch_group_id) REFERENCES
        branch_groups (tenant_id, id) ON DELETE CASCADE,
    CONSTRAINT fk_branch_group_members_branch_id FOREIGN KEY (tenant_id, branch_id) REFERENCES branches
        (tenant_id, id) ON DELETE CASCADE
)""",
    """
CREATE TABLE export_schedules (
    id uuid NOT NULL DEFAULT gen_random_uuid(),
    tenant_id uuid NOT NULL DEFAULT current_tenant_id(),
    name text NOT NULL,
    report_code text NOT NULL,
    params_doc jsonb NOT NULL DEFAULT '{"schema_version": 1}',
    format text NOT NULL DEFAULT 'csv',
    frequency text NOT NULL,
    run_at_local time NOT NULL DEFAULT '07:00',
    status text NOT NULL DEFAULT 'active',
    owner_staff_user_id uuid NOT NULL,
    created_at timestamptz NOT NULL DEFAULT now(),
    updated_at timestamptz NOT NULL DEFAULT now(),
    created_by uuid,
    updated_by uuid,
    version integer NOT NULL DEFAULT 1,
    CONSTRAINT pk_export_schedules PRIMARY KEY (id),
    CONSTRAINT uq_export_schedules_tenant_id_id UNIQUE (tenant_id, id),
    CONSTRAINT ck_export_schedules_report_code CHECK (report_code ~ '^[a-z0-9_]{1,40}$'),
    CONSTRAINT ck_export_schedules_params_doc CHECK (octet_length(params_doc::text) <= 65536),
    CONSTRAINT ck_export_schedules_format CHECK (format IN ('csv', 'xlsx', 'pdf')),
    CONSTRAINT ck_export_schedules_frequency CHECK (frequency IN ('daily', 'weekly', 'monthly')),
    CONSTRAINT ck_export_schedules_status CHECK (status IN ('active', 'paused')),
    CONSTRAINT ck_export_schedules_version CHECK (version >= 1),
    CONSTRAINT ck_export_schedules_text CHECK (char_length(name) BETWEEN 1 AND 120),
    CONSTRAINT fk_export_schedules_owner_staff_user_id FOREIGN KEY (tenant_id, owner_staff_user_id)
        REFERENCES staff_users (tenant_id, id) ON DELETE RESTRICT
)""",
    """
CREATE TABLE export_recipients (
    tenant_id uuid NOT NULL DEFAULT current_tenant_id(),
    export_schedule_id uuid NOT NULL,
    staff_user_id uuid NOT NULL,
    created_at timestamptz NOT NULL DEFAULT now(),
    CONSTRAINT pk_export_recipients PRIMARY KEY (export_schedule_id, staff_user_id),
    CONSTRAINT fk_export_recipients_export_schedule_id FOREIGN KEY (tenant_id, export_schedule_id)
        REFERENCES export_schedules (tenant_id, id) ON DELETE CASCADE,
    CONSTRAINT fk_export_recipients_staff_user_id FOREIGN KEY (tenant_id, staff_user_id) REFERENCES
        staff_users (tenant_id, id) ON DELETE CASCADE
)""",
    """
CREATE TABLE export_jobs (
    id uuid NOT NULL DEFAULT gen_random_uuid(),
    tenant_id uuid NOT NULL DEFAULT current_tenant_id(),
    kind text NOT NULL,
    report_code text,
    export_schedule_id uuid,
    requested_by uuid,
    params_doc jsonb NOT NULL DEFAULT '{}',
    status text NOT NULL DEFAULT 'queued',
    document_id uuid,
    row_count bigint,
    suppressed_cells integer NOT NULL DEFAULT 0,
    expires_at timestamptz,
    created_at timestamptz NOT NULL DEFAULT now(),
    updated_at timestamptz NOT NULL DEFAULT now(),
    created_by uuid,
    updated_by uuid,
    version integer NOT NULL DEFAULT 1,
    CONSTRAINT pk_export_jobs PRIMARY KEY (id),
    CONSTRAINT uq_export_jobs_tenant_id_id UNIQUE (tenant_id, id),
    CONSTRAINT ck_export_jobs_kind CHECK (kind IN ('report', 'scheduled_report', 'rights_access',
        'audit_export', 'tenant_data_export')),
    CONSTRAINT ck_export_jobs_report_code CHECK (report_code ~ '^[a-z0-9_]{1,40}$'),
    CONSTRAINT ck_export_jobs_params_doc CHECK (octet_length(params_doc::text) <= 65536),
    CONSTRAINT ck_export_jobs_status CHECK (status IN ('queued', 'running', 'ready', 'delivered', 'failed',
        'expired')),
    CONSTRAINT ck_export_jobs_numbers CHECK (row_count >= 0 AND suppressed_cells >= 0),
    CONSTRAINT ck_export_jobs_version CHECK (version >= 1),
    CONSTRAINT fk_export_jobs_export_schedule_id FOREIGN KEY (tenant_id, export_schedule_id) REFERENCES
        export_schedules (tenant_id, id) ON DELETE RESTRICT,
    CONSTRAINT fk_export_jobs_requested_by FOREIGN KEY (tenant_id, requested_by) REFERENCES staff_users
        (tenant_id, id) ON DELETE RESTRICT,
    CONSTRAINT fk_export_jobs_document_id FOREIGN KEY (tenant_id, document_id) REFERENCES documents
        (tenant_id, id) ON DELETE RESTRICT
)""",
    "CREATE INDEX ix_export_jobs_status ON export_jobs (tenant_id, status, created_at)",
)


# Data LLD 3.16, frozen. {a} is the analytics schema of the run and {s} its tenant schema, both checked.
ROLLUP_DDL = (
    """
CREATE TABLE {a}.kpi_daily (
    id uuid NOT NULL DEFAULT gen_random_uuid(),
    tenant_id uuid NOT NULL DEFAULT {s}.current_tenant_id(),
    metric_date date NOT NULL,
    metric_code text NOT NULL,
    branch_id uuid,
    department_id uuid,
    doctor_id uuid,
    channel text,
    numerator bigint NOT NULL,
    denominator bigint,
    amount_paise bigint,
    availability text NOT NULL DEFAULT 'available',
    refreshed_at timestamptz NOT NULL DEFAULT now(),
    CONSTRAINT pk_kpi_daily PRIMARY KEY (id),
    CONSTRAINT uq_kpi_daily_cell UNIQUE NULLS NOT DISTINCT (tenant_id, metric_date, metric_code, branch_id,
        department_id, doctor_id, channel),
    CONSTRAINT ck_kpi_daily_availability CHECK (availability IN ('available', 'not_available')),
    CONSTRAINT fk_kpi_daily_tenant_id FOREIGN KEY (tenant_id) REFERENCES {s}.organisations (tenant_id)
        ON DELETE RESTRICT
)""",
    "CREATE INDEX ix_kpi_daily_metric ON {a}.kpi_daily (tenant_id, metric_code, metric_date)",
    """
CREATE TABLE {a}.fact_opd_visits (
    tenant_id uuid NOT NULL DEFAULT {s}.current_tenant_id(),
    queue_token_id uuid NOT NULL,
    service_date date NOT NULL,
    branch_id uuid NOT NULL,
    department_id uuid,
    doctor_id uuid,
    patient_pseudo_id bytea NOT NULL,
    visit_kind text NOT NULL,
    scheduled_start timestamptz,
    arrived_opd_at timestamptz NOT NULL,
    consultant_started_at timestamptz,
    wait_seconds integer,
    excluded_reason text,
    refreshed_at timestamptz NOT NULL DEFAULT now(),
    CONSTRAINT pk_fact_opd_visits PRIMARY KEY (tenant_id, queue_token_id),
    CONSTRAINT ck_fact_opd_visits_visit_kind CHECK (visit_kind IN ('appointment', 'walk_in', 'priority')),
    CONSTRAINT ck_fact_opd_visits_patient_pseudo_id CHECK (octet_length(patient_pseudo_id) = 32),
    CONSTRAINT ck_fact_opd_visits_wait_seconds CHECK (wait_seconds >= 0)
)""",
    "CREATE INDEX ix_fact_opd_visits_branch_date ON {a}.fact_opd_visits (tenant_id, branch_id, service_date)",
    """
CREATE TABLE {a}.fact_bookings (
    tenant_id uuid NOT NULL DEFAULT {s}.current_tenant_id(),
    appointment_id uuid NOT NULL,
    booked_at timestamptz NOT NULL,
    service_date date NOT NULL,
    branch_id uuid NOT NULL,
    department_id uuid,
    doctor_id uuid NOT NULL,
    patient_pseudo_id bytea NOT NULL,
    booking_channel text,
    final_status text NOT NULL,
    from_waitlist boolean NOT NULL DEFAULT false,
    risk_band text,
    fee_paise bigint,
    paid_paise bigint,
    refreshed_at timestamptz NOT NULL DEFAULT now(),
    CONSTRAINT pk_fact_bookings PRIMARY KEY (tenant_id, appointment_id),
    CONSTRAINT ck_fact_bookings_patient_pseudo_id CHECK (octet_length(patient_pseudo_id) = 32),
    CONSTRAINT ck_fact_bookings_paise CHECK (fee_paise >= 0 AND paid_paise >= 0)
)""",
    "CREATE INDEX ix_fact_bookings_branch_date ON {a}.fact_bookings (tenant_id, branch_id, service_date)",
    """
CREATE TABLE {a}.fact_conversations (
    tenant_id uuid NOT NULL DEFAULT {s}.current_tenant_id(),
    conversation_id uuid NOT NULL,
    channel text NOT NULL,
    branch_id uuid,
    started_date date NOT NULL,
    ai_contained boolean NOT NULL,
    handed_off boolean NOT NULL,
    booked boolean NOT NULL,
    ai_cost_micros bigint NOT NULL DEFAULT 0,
    refreshed_at timestamptz NOT NULL DEFAULT now(),
    CONSTRAINT pk_fact_conversations PRIMARY KEY (tenant_id, conversation_id),
    CONSTRAINT ck_fact_conversations_ai_cost_micros CHECK (ai_cost_micros >= 0)
)""",
    "CREATE INDEX ix_fact_conversations_date ON {a}.fact_conversations (tenant_id, started_date)",
    """
CREATE TABLE {a}.fact_enquiries (
    id uuid NOT NULL DEFAULT gen_random_uuid(),
    tenant_id uuid NOT NULL DEFAULT {s}.current_tenant_id(),
    metric_date date NOT NULL,
    branch_id uuid,
    source text NOT NULL,
    service_type text NOT NULL,
    enquiries integer NOT NULL DEFAULT 0,
    contacted integer NOT NULL DEFAULT 0,
    qualified integer NOT NULL DEFAULT 0,
    converted integer NOT NULL DEFAULT 0,
    revenue_collected_paise bigint NOT NULL DEFAULT 0,
    converted_unpaid integer NOT NULL DEFAULT 0,
    revenue_pending_paise bigint NOT NULL DEFAULT 0,
    refreshed_at timestamptz NOT NULL DEFAULT now(),
    CONSTRAINT pk_fact_enquiries PRIMARY KEY (id),
    CONSTRAINT uq_fact_enquiries_cell UNIQUE NULLS NOT DISTINCT (tenant_id, metric_date, branch_id, source,
        service_type),
    CONSTRAINT ck_fact_enquiries_service_type CHECK (service_type IN ('opd', 'surgery',
        'health_check_package', 'other')),
    CONSTRAINT ck_fact_enquiries_counts CHECK (enquiries >= 0 AND contacted >= 0 AND qualified >= 0 AND
        converted >= converted_unpaid AND converted_unpaid >= 0 AND revenue_collected_paise >= 0 AND
        revenue_pending_paise >= 0),
    CONSTRAINT fk_fact_enquiries_tenant_id FOREIGN KEY (tenant_id) REFERENCES {s}.organisations (tenant_id)
        ON DELETE RESTRICT
)""",
    "CREATE INDEX ix_fact_enquiries_report ON {a}.fact_enquiries (tenant_id, metric_date, branch_id)",
)


@contextmanager
def analytics_first(where: Target) -> Iterator[str]:
    """For this transaction the helpers of newtables, which name tables without a schema, find the roll-ups;
    the tenant schema stays on the path for organisations and current_tenant_id()."""
    analytics = where.roles.analytics_schema
    checked(analytics)
    op.execute(f"SET LOCAL search_path = {analytics}, {where.schema}")
    yield analytics
    op.execute(f"SET LOCAL search_path = {where.schema}")


def _create_rollups(where: Target) -> None:
    roles = where.roles
    with analytics_first(where) as analytics:
        ddl = [statement.format(a=analytics, s=where.schema) for statement in ROLLUP_DDL]
        create_tables(where, ddl, ROLLUPS)
        # Only the scheduler's rebuild writes a roll-up; the app and the embedded reports read them.
        run_together(
            statement
            for table in ROLLUPS
            for statement in (
                f"REVOKE INSERT, UPDATE, DELETE ON {table} FROM {roles.app_role}",
                f"REVOKE ALL ON {table} FROM {roles.analytics_ro_role}",
                f"GRANT SELECT ON {table} TO {roles.analytics_ro_role}",
            )
        )


def upgrade() -> None:
    where = target()
    create_tables(where, TABLE_DDL, TABLES)
    _create_rollups(where)
    steps = Steps(revision, "upgrade", where)
    steps.add_foreign_keys(EARLIER_KEYS)
    steps.report()


def downgrade() -> None:
    where = target()
    op.execute(f"SET LOCAL lock_timeout = '{LOCK_TIMEOUT}'")
    run_together(f"ALTER TABLE {key.table} DROP CONSTRAINT IF EXISTS {key.name}" for key in EARLIER_KEYS)
    with analytics_first(where):
        drop_tables(revision, ROLLUPS)
    drop_tables(revision, TABLES)
