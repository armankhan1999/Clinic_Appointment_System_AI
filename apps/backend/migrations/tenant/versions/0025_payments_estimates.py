"""Payments and estimates: the hospital's own gateway account, intents, payments and refunds, reconciliation,
tariffs, itemised estimates and the cashless-insurance case (data LLD 3.12, 3.13, 4.1 rules M-5, M-11 to M-13,
M-15; epics E19 and E20).

Expand revision for release R2, run as clinic_migrator with search_path set to the tenant schema (env.py).

1. Sixteen tables, born final (rule M-11) in the transaction that writes the version row. payment_events and
   insurance_case_events are append-only (template T5): the evidence behind each payment status and the
   insurer's clock.
2. refunds_total_guard: a refund is taken only from a captured payment, and the refunds that are not failed
   or rejected never add up to more than the payment. It locks the payment row, so two refunds of one
   payment are checked one after the other. Besides the insert of data LLD 3.12, it checks an update of the
   payment, the amount or the status, so a failed refund cannot come back above the payment.
   payments_refund_guard is the other side: a payment with live refunds keeps its captured status and an
   amount at least their total. In READ COMMITTED each query of the guards reads what the previous holder of
   the payment's lock committed; a stricter isolation level would read an older snapshot, so both refuse to
   run there (SQLSTATE 25000), as the slot guards of 0017 do.
3. Two-person control (E19-S07): the refund service sets needs_approval when a staff request is outside the
   tenant's refund rule; the database only enforces it. Such a refund moves past 'requested' only with an
   approver other than its requester, and refunds_request_guard keeps its rule, requester and needs_approval
   as they were inserted, so an exception cannot be turned into a refund that needs no approval.
4. The key of legal_holds.insurance_case_id (0022) to insurance_cases (rule M-15). The table is new and
   empty, so a value in that column points nowhere and stops the upgrade at that key (the step and SQLSTATE
   only).

Money is integer paise and stays with the hospital: SlotSense AI never holds funds (ADR-218).

Downgrade: refuses, with counts only, while the new tables hold rows (rule M-12; -x allow_data_loss=0025
overrides it), then drops the key, the tables and the guard functions.

Revision ID: 0025
Revises: 0024
Create Date: 2026-12-20
"""

from collections.abc import Sequence

from alembic import op

from newtables import LOCK_TIMEOUT, create_tables, drop_tables, run_together, target
from steps import Steps, tenant_key

revision: str = "0025"
down_revision: str | None = "0024"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None
PHASE = "expand"

TABLES = (
    "payment_gateway_accounts", "payers", "tariffs", "estimates", "estimate_lines", "insurance_cases",
    "insurance_case_events", "insurance_case_documents", "payment_intents", "payments", "refunds",
    "payment_events", "settlements", "reconciliation_runs", "reconciliation_items", "payment_receipts",
)  # fmt: skip
APPEND_ONLY = ("insurance_case_events", "payment_events")
LEGAL_HOLD_KEY = tenant_key("legal_holds", "insurance_case_id", "insurance_cases")

TABLE_DDL = (
    """
CREATE TABLE payment_gateway_accounts (
    id uuid NOT NULL DEFAULT gen_random_uuid(),
    tenant_id uuid NOT NULL DEFAULT current_tenant_id(),
    provider text NOT NULL,
    branch_id uuid,
    auth_kind text NOT NULL DEFAULT 'oauth_partner',
    merchant_account_id text NOT NULL,
    access_token_ct bytea,
    refresh_token_ct bytea,
    access_expires_at timestamptz,
    refresh_expires_at timestamptz,
    webhook_secret_ct bytea,
    enc_key_version smallint,
    status text NOT NULL DEFAULT 'connecting',
    revoked_at timestamptz,
    connected_by uuid,
    last_verified_at timestamptz,
    created_at timestamptz NOT NULL DEFAULT now(),
    updated_at timestamptz NOT NULL DEFAULT now(),
    created_by uuid,
    updated_by uuid,
    version integer NOT NULL DEFAULT 1,
    CONSTRAINT pk_payment_gateway_accounts PRIMARY KEY (id),
    CONSTRAINT uq_payment_gateway_accounts_tenant_id_id UNIQUE (tenant_id, id),
    CONSTRAINT uq_payment_gateway_accounts_merchant UNIQUE (tenant_id, provider, merchant_account_id),
    CONSTRAINT ck_payment_gateway_accounts_active CHECK (status <> 'active' OR (webhook_secret_ct IS NOT
        NULL AND (auth_kind <> 'oauth_partner' OR refresh_token_ct IS NOT NULL))),
    CONSTRAINT ck_payment_gateway_accounts_provider CHECK (provider IN ('razorpay', 'cashfree', 'payu')),
    CONSTRAINT ck_payment_gateway_accounts_auth_kind CHECK (auth_kind IN ('oauth_partner', 'api_key')),
    CONSTRAINT ck_payment_gateway_accounts_status CHECK (status IN ('connecting', 'active', 'revoked',
        'disabled', 'error')),
    CONSTRAINT ck_payment_gateway_accounts_enc_key_version CHECK (enc_key_version >= 1 AND (enc_key_version
        IS NOT NULL OR num_nonnulls(access_token_ct, refresh_token_ct, webhook_secret_ct) = 0)),
    CONSTRAINT ck_payment_gateway_accounts_version CHECK (version >= 1),
    CONSTRAINT ck_payment_gateway_accounts_text CHECK (char_length(merchant_account_id) BETWEEN 1 AND 255),
    CONSTRAINT fk_payment_gateway_accounts_branch_id FOREIGN KEY (tenant_id, branch_id) REFERENCES branches
        (tenant_id, id) ON DELETE RESTRICT,
    CONSTRAINT fk_payment_gateway_accounts_connected_by FOREIGN KEY (tenant_id, connected_by) REFERENCES
        staff_users (tenant_id, id) ON DELETE RESTRICT
)""",
    """
CREATE TABLE payers (
    id uuid NOT NULL DEFAULT gen_random_uuid(),
    tenant_id uuid NOT NULL DEFAULT current_tenant_id(),
    code text NOT NULL,
    name text NOT NULL,
    kind text NOT NULL,
    non_payables_doc jsonb NOT NULL DEFAULT '{"schema_version": 1}',
    checklist_doc jsonb NOT NULL DEFAULT '{"schema_version": 1}',
    desk_contact text,
    status text NOT NULL DEFAULT 'active',
    created_at timestamptz NOT NULL DEFAULT now(),
    updated_at timestamptz NOT NULL DEFAULT now(),
    created_by uuid,
    updated_by uuid,
    version integer NOT NULL DEFAULT 1,
    CONSTRAINT pk_payers PRIMARY KEY (id),
    CONSTRAINT uq_payers_tenant_id_id UNIQUE (tenant_id, id),
    CONSTRAINT uq_payers_tenant_id_code UNIQUE (tenant_id, code),
    CONSTRAINT ck_payers_code CHECK (code ~ '^[a-z0-9_]{1,40}$'),
    CONSTRAINT ck_payers_kind CHECK (kind IN ('insurer', 'tpa', 'government_scheme', 'corporate')),
    CONSTRAINT ck_payers_non_payables_doc CHECK (octet_length(non_payables_doc::text) <= 65536),
    CONSTRAINT ck_payers_checklist_doc CHECK (octet_length(checklist_doc::text) <= 65536),
    CONSTRAINT ck_payers_status CHECK (status IN ('active', 'inactive')),
    CONSTRAINT ck_payers_version CHECK (version >= 1),
    CONSTRAINT ck_payers_text CHECK (char_length(name) BETWEEN 1 AND 120 AND char_length(desk_contact)
        BETWEEN 3 AND 254),
    CONSTRAINT fk_payers_tenant_id FOREIGN KEY (tenant_id) REFERENCES organisations (tenant_id) ON DELETE
        RESTRICT
)""",
    """
CREATE TABLE tariffs (
    id uuid NOT NULL DEFAULT gen_random_uuid(),
    tenant_id uuid NOT NULL DEFAULT current_tenant_id(),
    branch_id uuid,
    payer_id uuid,
    code text NOT NULL,
    name text NOT NULL,
    kind text NOT NULL,
    amount_paise bigint NOT NULL,
    unit text NOT NULL DEFAULT 'each',
    package_doc jsonb,
    his_tax_tags_doc jsonb NOT NULL DEFAULT '{"schema_version": 1}',
    source text NOT NULL DEFAULT 'his',
    synced_at timestamptz,
    effective_from date NOT NULL,
    effective_to date,
    status text NOT NULL DEFAULT 'active',
    created_at timestamptz NOT NULL DEFAULT now(),
    updated_at timestamptz NOT NULL DEFAULT now(),
    created_by uuid,
    updated_by uuid,
    version integer NOT NULL DEFAULT 1,
    CONSTRAINT pk_tariffs PRIMARY KEY (id),
    CONSTRAINT uq_tariffs_tenant_id_id UNIQUE (tenant_id, id),
    CONSTRAINT uq_tariffs_version UNIQUE NULLS NOT DISTINCT (tenant_id, branch_id, payer_id, code,
        effective_from),
    CONSTRAINT ck_tariffs_kind CHECK (kind IN ('service', 'procedure', 'room', 'package')),
    CONSTRAINT ck_tariffs_unit CHECK (unit IN ('each', 'day', 'hour')),
    CONSTRAINT ck_tariffs_package_doc CHECK (octet_length(package_doc::text) <= 65536),
    CONSTRAINT ck_tariffs_his_tax_tags_doc CHECK (octet_length(his_tax_tags_doc::text) <= 65536),
    CONSTRAINT ck_tariffs_source CHECK (source IN ('his', 'local')),
    CONSTRAINT ck_tariffs_status CHECK (status IN ('active', 'retired')),
    CONSTRAINT ck_tariffs_amount_paise CHECK (amount_paise >= 0),
    CONSTRAINT ck_tariffs_effective CHECK (effective_to > effective_from),
    CONSTRAINT ck_tariffs_version CHECK (version >= 1),
    CONSTRAINT ck_tariffs_text CHECK (char_length(code) BETWEEN 1 AND 100 AND char_length(name) BETWEEN 1
        AND 120),
    CONSTRAINT fk_tariffs_branch_id FOREIGN KEY (tenant_id, branch_id) REFERENCES branches (tenant_id, id)
        ON DELETE RESTRICT,
    CONSTRAINT fk_tariffs_payer_id FOREIGN KEY (tenant_id, payer_id) REFERENCES payers (tenant_id, id) ON
        DELETE RESTRICT
)""",
    "CREATE INDEX ix_tariffs_lookup ON tariffs (tenant_id, code, effective_from DESC)",
    """
CREATE TABLE estimates (
    id uuid NOT NULL DEFAULT gen_random_uuid(),
    tenant_id uuid NOT NULL DEFAULT current_tenant_id(),
    reference text NOT NULL,
    patient_id uuid NOT NULL,
    branch_id uuid NOT NULL,
    department_id uuid,
    doctor_id uuid,
    payer_id uuid,
    procedure_ct bytea NOT NULL,
    enc_key_version smallint NOT NULL,
    version_no integer NOT NULL DEFAULT 1,
    supersedes_id uuid,
    status text NOT NULL DEFAULT 'draft',
    valid_until date,
    total_paise bigint NOT NULL DEFAULT 0,
    payer_share_paise bigint NOT NULL DEFAULT 0,
    patient_share_paise bigint NOT NULL DEFAULT 0,
    patient_share_max_paise bigint,
    document_id uuid,
    issued_by uuid,
    issued_at timestamptz,
    created_at timestamptz NOT NULL DEFAULT now(),
    updated_at timestamptz NOT NULL DEFAULT now(),
    created_by uuid,
    updated_by uuid,
    version integer NOT NULL DEFAULT 1,
    CONSTRAINT pk_estimates PRIMARY KEY (id),
    CONSTRAINT uq_estimates_tenant_id_id UNIQUE (tenant_id, id),
    CONSTRAINT uq_estimates_tenant_id_reference_version_no UNIQUE (tenant_id, reference, version_no),
    CONSTRAINT ck_estimates_split CHECK (total_paise = payer_share_paise + patient_share_paise),
    CONSTRAINT ck_estimates_share_range CHECK (patient_share_max_paise IS NULL OR (patient_share_max_paise
        >= patient_share_paise AND patient_share_max_paise <= total_paise)),
    CONSTRAINT ck_estimates_issued CHECK (status NOT IN ('issued', 'accepted') OR (issued_by IS NOT NULL AND
        document_id IS NOT NULL AND valid_until IS NOT NULL)),
    CONSTRAINT ck_estimates_status CHECK (status IN ('draft', 'issued', 'superseded', 'expired',
        'accepted')),
    CONSTRAINT ck_estimates_numbers CHECK (version_no >= 1 AND total_paise >= 0 AND payer_share_paise >= 0
        AND patient_share_paise >= 0),
    CONSTRAINT ck_estimates_enc_key_version CHECK (enc_key_version >= 1),
    CONSTRAINT ck_estimates_version CHECK (version >= 1),
    CONSTRAINT ck_estimates_text CHECK (char_length(reference) BETWEEN 1 AND 40),
    CONSTRAINT fk_estimates_patient_id FOREIGN KEY (tenant_id, patient_id) REFERENCES patients (tenant_id,
        id) ON DELETE RESTRICT,
    CONSTRAINT fk_estimates_branch_id FOREIGN KEY (tenant_id, branch_id) REFERENCES branches (tenant_id, id)
        ON DELETE RESTRICT,
    CONSTRAINT fk_estimates_department_id FOREIGN KEY (tenant_id, department_id) REFERENCES departments
        (tenant_id, id) ON DELETE RESTRICT,
    CONSTRAINT fk_estimates_doctor_id FOREIGN KEY (tenant_id, doctor_id) REFERENCES doctors (tenant_id, id)
        ON DELETE RESTRICT,
    CONSTRAINT fk_estimates_payer_id FOREIGN KEY (tenant_id, payer_id) REFERENCES payers (tenant_id, id) ON
        DELETE RESTRICT,
    CONSTRAINT fk_estimates_supersedes_id FOREIGN KEY (tenant_id, supersedes_id) REFERENCES estimates
        (tenant_id, id) ON DELETE RESTRICT,
    CONSTRAINT fk_estimates_document_id FOREIGN KEY (tenant_id, document_id) REFERENCES documents
        (tenant_id, id) ON DELETE RESTRICT,
    CONSTRAINT fk_estimates_issued_by FOREIGN KEY (tenant_id, issued_by) REFERENCES staff_users (tenant_id,
        id) ON DELETE RESTRICT
)""",
    """
CREATE TABLE estimate_lines (
    id uuid NOT NULL DEFAULT gen_random_uuid(),
    tenant_id uuid NOT NULL DEFAULT current_tenant_id(),
    estimate_id uuid NOT NULL,
    line_no smallint NOT NULL,
    tariff_id uuid,
    description text NOT NULL,
    quantity numeric(12,3) NOT NULL DEFAULT 1,
    unit_price_paise bigint NOT NULL,
    amount_paise bigint NOT NULL,
    payable_by text NOT NULL,
    manual_reason text,
    created_at timestamptz NOT NULL DEFAULT now(),
    updated_at timestamptz NOT NULL DEFAULT now(),
    created_by uuid,
    updated_by uuid,
    version integer NOT NULL DEFAULT 1,
    CONSTRAINT pk_estimate_lines PRIMARY KEY (id),
    CONSTRAINT uq_estimate_lines_tenant_id_id UNIQUE (tenant_id, id),
    CONSTRAINT uq_estimate_lines_no UNIQUE (tenant_id, estimate_id, line_no),
    CONSTRAINT ck_estimate_lines_manual CHECK (tariff_id IS NOT NULL OR manual_reason IS NOT NULL),
    CONSTRAINT ck_estimate_lines_payable_by CHECK (payable_by IN ('patient', 'payer', 'non_payable')),
    CONSTRAINT ck_estimate_lines_numbers CHECK (line_no >= 1 AND quantity > 0 AND unit_price_paise >= 0 AND
        amount_paise >= 0),
    CONSTRAINT ck_estimate_lines_version CHECK (version >= 1),
    CONSTRAINT ck_estimate_lines_text CHECK (char_length(description) BETWEEN 1 AND 500 AND
        char_length(manual_reason) BETWEEN 1 AND 500),
    CONSTRAINT fk_estimate_lines_estimate_id FOREIGN KEY (tenant_id, estimate_id) REFERENCES estimates
        (tenant_id, id) ON DELETE CASCADE,
    CONSTRAINT fk_estimate_lines_tariff_id FOREIGN KEY (tenant_id, tariff_id) REFERENCES tariffs (tenant_id,
        id) ON DELETE RESTRICT
)""",
    """
CREATE TABLE insurance_cases (
    id uuid NOT NULL DEFAULT gen_random_uuid(),
    tenant_id uuid NOT NULL DEFAULT current_tenant_id(),
    reference text NOT NULL,
    patient_id uuid NOT NULL,
    account_holder_id uuid,
    branch_id uuid NOT NULL,
    payer_id uuid NOT NULL,
    admission_ref text,
    is_emergency boolean NOT NULL DEFAULT false,
    policy_number_ct bytea,
    policy_number_last4 text,
    member_id_ct bytea,
    enc_key_version smallint,
    status text NOT NULL DEFAULT 'collecting_documents',
    estimate_id uuid,
    approved_amount_paise bigint,
    patient_share_paise bigint,
    created_at timestamptz NOT NULL DEFAULT now(),
    updated_at timestamptz NOT NULL DEFAULT now(),
    created_by uuid,
    updated_by uuid,
    version integer NOT NULL DEFAULT 1,
    CONSTRAINT pk_insurance_cases PRIMARY KEY (id),
    CONSTRAINT uq_insurance_cases_tenant_id_id UNIQUE (tenant_id, id),
    CONSTRAINT uq_insurance_cases_tenant_id_reference UNIQUE (tenant_id, reference),
    CONSTRAINT ck_insurance_cases_policy_number_last4 CHECK (policy_number_last4 ~ '^[A-Za-z0-9]{4}$'),
    CONSTRAINT ck_insurance_cases_status CHECK (status IN ('collecting_documents', 'preauth_submitted',
        'preauth_query', 'preauth_approved', 'preauth_rejected', 'enhancement_requested',
        'final_auth_requested', 'final_approved', 'discharged', 'settled', 'closed')),
    CONSTRAINT ck_insurance_cases_amounts CHECK (approved_amount_paise >= 0 AND patient_share_paise >= 0),
    CONSTRAINT ck_insurance_cases_enc_key_version CHECK (enc_key_version >= 1 AND (enc_key_version IS NOT
        NULL OR num_nonnulls(policy_number_ct, member_id_ct) = 0)),
    CONSTRAINT ck_insurance_cases_version CHECK (version >= 1),
    CONSTRAINT ck_insurance_cases_text CHECK (char_length(reference) BETWEEN 1 AND 40 AND
        char_length(admission_ref) BETWEEN 1 AND 100),
    CONSTRAINT fk_insurance_cases_patient_id FOREIGN KEY (tenant_id, patient_id) REFERENCES patients
        (tenant_id, id) ON DELETE RESTRICT,
    CONSTRAINT fk_insurance_cases_account_holder_id FOREIGN KEY (tenant_id, account_holder_id) REFERENCES
        account_holders (tenant_id, id) ON DELETE RESTRICT,
    CONSTRAINT fk_insurance_cases_branch_id FOREIGN KEY (tenant_id, branch_id) REFERENCES branches
        (tenant_id, id) ON DELETE RESTRICT,
    CONSTRAINT fk_insurance_cases_payer_id FOREIGN KEY (tenant_id, payer_id) REFERENCES payers (tenant_id,
        id) ON DELETE RESTRICT,
    CONSTRAINT fk_insurance_cases_estimate_id FOREIGN KEY (tenant_id, estimate_id) REFERENCES estimates
        (tenant_id, id) ON DELETE RESTRICT
)""",
    "CREATE INDEX ix_insurance_cases_open ON insurance_cases (tenant_id, branch_id, status) WHERE status "
    "NOT IN ('settled', 'closed')",
    """
CREATE TABLE insurance_case_events (
    id uuid NOT NULL DEFAULT gen_random_uuid(),
    tenant_id uuid NOT NULL DEFAULT current_tenant_id(),
    insurance_case_id uuid NOT NULL,
    event text NOT NULL,
    recorded_at timestamptz NOT NULL DEFAULT now(),
    source text NOT NULL,
    actor text NOT NULL,
    corrects_event_id uuid,
    reason text,
    note_ct bytea,
    enc_key_version smallint,
    created_at timestamptz NOT NULL DEFAULT now(),
    CONSTRAINT pk_insurance_case_events PRIMARY KEY (id),
    CONSTRAINT uq_insurance_case_events_tenant_id_id UNIQUE (tenant_id, id),
    CONSTRAINT ck_insurance_case_events_correction CHECK ((event = 'correction') = (corrects_event_id IS NOT
        NULL) AND (corrects_event_id IS NULL OR reason IS NOT NULL)),
    CONSTRAINT ck_insurance_case_events_event CHECK (event IN ('documents_complete', 'preauth_submitted',
        'preauth_decided', 'enhancement_requested', 'final_auth_requested', 'final_approved', 'discharged',
        'status_note', 'correction')),
    CONSTRAINT ck_insurance_case_events_source CHECK (source IN ('desk', 'his')),
    CONSTRAINT ck_insurance_case_events_actor CHECK (actor ~
        '^(staff:[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}|his)$'),
    CONSTRAINT ck_insurance_case_events_enc_key_version CHECK (enc_key_version >= 1 AND (enc_key_version IS
        NOT NULL OR note_ct IS NULL)),
    CONSTRAINT ck_insurance_case_events_text CHECK (char_length(reason) BETWEEN 1 AND 500),
    CONSTRAINT fk_insurance_case_events_insurance_case_id FOREIGN KEY (tenant_id, insurance_case_id)
        REFERENCES insurance_cases (tenant_id, id) ON DELETE RESTRICT,
    CONSTRAINT fk_insurance_case_events_corrects_event_id FOREIGN KEY (tenant_id, corrects_event_id)
        REFERENCES insurance_case_events (tenant_id, id) ON DELETE RESTRICT
)""",
    "CREATE INDEX ix_insurance_case_events_case ON insurance_case_events (tenant_id, insurance_case_id, "
    "recorded_at)",
    """
CREATE TABLE insurance_case_documents (
    id uuid NOT NULL DEFAULT gen_random_uuid(),
    tenant_id uuid NOT NULL DEFAULT current_tenant_id(),
    insurance_case_id uuid NOT NULL,
    document_id uuid NOT NULL,
    doc_type text NOT NULL,
    checklist_item_code text,
    extraction_status text NOT NULL DEFAULT 'none',
    extracted_ct bytea,
    enc_key_version smallint,
    confirmed_by uuid,
    confirmed_at timestamptz,
    created_at timestamptz NOT NULL DEFAULT now(),
    updated_at timestamptz NOT NULL DEFAULT now(),
    created_by uuid,
    updated_by uuid,
    version integer NOT NULL DEFAULT 1,
    CONSTRAINT pk_insurance_case_documents PRIMARY KEY (id),
    CONSTRAINT uq_insurance_case_documents_tenant_id_id UNIQUE (tenant_id, id),
    CONSTRAINT ck_insurance_case_documents_confirmed CHECK (extraction_status <> 'confirmed' OR confirmed_by
        IS NOT NULL),
    CONSTRAINT ck_insurance_case_documents_doc_type CHECK (doc_type IN ('policy_card', 'e_card', 'id_proof',
        'prescription', 'investigation', 'discharge_summary', 'other')),
    CONSTRAINT ck_insurance_case_documents_checklist_item_code CHECK (checklist_item_code ~
        '^[a-z0-9_]{1,40}$'),
    CONSTRAINT ck_insurance_case_documents_extraction_status CHECK (extraction_status IN ('none', 'pending',
        'extracted', 'confirmed', 'rejected')),
    CONSTRAINT ck_insurance_case_documents_enc_key_version CHECK (enc_key_version >= 1 AND (enc_key_version
        IS NOT NULL OR extracted_ct IS NULL)),
    CONSTRAINT ck_insurance_case_documents_version CHECK (version >= 1),
    CONSTRAINT fk_insurance_case_documents_insurance_case_id FOREIGN KEY (tenant_id, insurance_case_id)
        REFERENCES insurance_cases (tenant_id, id) ON DELETE RESTRICT,
    CONSTRAINT fk_insurance_case_documents_document_id FOREIGN KEY (tenant_id, document_id) REFERENCES
        documents (tenant_id, id) ON DELETE RESTRICT,
    CONSTRAINT fk_insurance_case_documents_confirmed_by FOREIGN KEY (tenant_id, confirmed_by) REFERENCES
        staff_users (tenant_id, id) ON DELETE RESTRICT
)""",
    "CREATE INDEX ix_insurance_case_documents_case ON insurance_case_documents (tenant_id, "
    "insurance_case_id)",
    """
CREATE TABLE payment_intents (
    id uuid NOT NULL DEFAULT gen_random_uuid(),
    tenant_id uuid NOT NULL DEFAULT current_tenant_id(),
    gateway_account_id uuid NOT NULL,
    purpose text NOT NULL,
    appointment_id uuid,
    teleconsult_id uuid,
    insurance_case_id uuid,
    patient_id uuid,
    account_holder_id uuid,
    amount_paise bigint NOT NULL,
    currency char(3) NOT NULL DEFAULT 'INR',
    channel text NOT NULL,
    provider_order_id text,
    provider_link_id text,
    expires_at timestamptz NOT NULL,
    status text NOT NULL DEFAULT 'created',
    idempotency_key text NOT NULL,
    request_hash bytea NOT NULL,
    create_attempts smallint NOT NULL DEFAULT 0,
    created_at timestamptz NOT NULL DEFAULT now(),
    updated_at timestamptz NOT NULL DEFAULT now(),
    created_by uuid,
    updated_by uuid,
    version integer NOT NULL DEFAULT 1,
    CONSTRAINT pk_payment_intents PRIMARY KEY (id),
    CONSTRAINT uq_payment_intents_tenant_id_id UNIQUE (tenant_id, id),
    CONSTRAINT ck_payment_intents_subject CHECK (purpose <> 'opd_pay_to_confirm' OR appointment_id IS NOT
        NULL),
    CONSTRAINT ck_payment_intents_purpose CHECK (purpose IN ('opd_pay_to_confirm', 'teleconsult', 'counter',
        'discharge_share', 'deposit', 'other')),
    CONSTRAINT ck_payment_intents_channel CHECK (channel IN ('whatsapp_card', 'payment_link', 'counter_qr',
        'web')),
    CONSTRAINT ck_payment_intents_status CHECK (status IN ('created', 'link_sent', 'paid', 'expired',
        'cancelled', 'failed', 'refunded', 'partially_refunded')),
    CONSTRAINT ck_payment_intents_request_hash CHECK (octet_length(request_hash) = 32),
    CONSTRAINT ck_payment_intents_amount_paise CHECK (amount_paise >= 100),
    CONSTRAINT ck_payment_intents_currency CHECK (currency = 'INR'),
    CONSTRAINT ck_payment_intents_create_attempts CHECK (create_attempts BETWEEN 0 AND 3),
    CONSTRAINT ck_payment_intents_version CHECK (version >= 1),
    CONSTRAINT ck_payment_intents_text CHECK (char_length(provider_order_id) BETWEEN 1 AND 255 AND
        char_length(provider_link_id) BETWEEN 1 AND 255 AND char_length(idempotency_key) BETWEEN 1 AND 255),
    CONSTRAINT fk_payment_intents_gateway_account_id FOREIGN KEY (tenant_id, gateway_account_id) REFERENCES
        payment_gateway_accounts (tenant_id, id) ON DELETE RESTRICT,
    CONSTRAINT fk_payment_intents_appointment_id FOREIGN KEY (tenant_id, appointment_id) REFERENCES
        appointments (tenant_id, id) ON DELETE RESTRICT,
    CONSTRAINT fk_payment_intents_teleconsult_id FOREIGN KEY (tenant_id, teleconsult_id) REFERENCES
        teleconsults (tenant_id, id) ON DELETE RESTRICT,
    CONSTRAINT fk_payment_intents_insurance_case_id FOREIGN KEY (tenant_id, insurance_case_id) REFERENCES
        insurance_cases (tenant_id, id) ON DELETE RESTRICT,
    CONSTRAINT fk_payment_intents_patient_id FOREIGN KEY (tenant_id, patient_id) REFERENCES patients
        (tenant_id, id) ON DELETE RESTRICT,
    CONSTRAINT fk_payment_intents_account_holder_id FOREIGN KEY (tenant_id, account_holder_id) REFERENCES
        account_holders (tenant_id, id) ON DELETE RESTRICT
)""",
    "CREATE UNIQUE INDEX ux_payment_intents_idempotency ON payment_intents (tenant_id, idempotency_key)",
    "CREATE UNIQUE INDEX ux_payment_intents_order ON payment_intents (gateway_account_id, "
    "provider_order_id) WHERE provider_order_id IS NOT NULL",
    "CREATE INDEX ix_payment_intents_expiry ON payment_intents (expires_at) WHERE status IN ('created', "
    "'link_sent')",
    """
CREATE TABLE payments (
    id uuid NOT NULL DEFAULT gen_random_uuid(),
    tenant_id uuid NOT NULL DEFAULT current_tenant_id(),
    payment_intent_id uuid NOT NULL,
    gateway_account_id uuid NOT NULL,
    provider_payment_id text NOT NULL,
    method text NOT NULL,
    amount_paise bigint NOT NULL,
    status text NOT NULL,
    captured_at timestamptz,
    verified_via text NOT NULL,
    his_receipt_ref text,
    created_at timestamptz NOT NULL DEFAULT now(),
    updated_at timestamptz NOT NULL DEFAULT now(),
    created_by uuid,
    updated_by uuid,
    version integer NOT NULL DEFAULT 1,
    CONSTRAINT pk_payments PRIMARY KEY (id),
    CONSTRAINT uq_payments_tenant_id_id UNIQUE (tenant_id, id),
    CONSTRAINT uq_payments_provider UNIQUE (gateway_account_id, provider_payment_id),
    CONSTRAINT ck_payments_external CHECK (verified_via <> 'external' OR his_receipt_ref IS NOT NULL),
    CONSTRAINT ck_payments_method CHECK (method IN ('upi', 'card', 'netbanking', 'wallet', 'other')),
    CONSTRAINT ck_payments_status CHECK (status IN ('authorized', 'captured', 'failed', 'refunded',
        'partially_refunded')),
    CONSTRAINT ck_payments_verified_via CHECK (verified_via IN ('webhook', 'reconciliation', 'external')),
    CONSTRAINT ck_payments_amount_paise CHECK (amount_paise > 0),
    CONSTRAINT ck_payments_version CHECK (version >= 1),
    CONSTRAINT ck_payments_text CHECK (char_length(provider_payment_id) BETWEEN 1 AND 255 AND
        char_length(his_receipt_ref) BETWEEN 1 AND 100),
    CONSTRAINT fk_payments_payment_intent_id FOREIGN KEY (tenant_id, payment_intent_id) REFERENCES
        payment_intents (tenant_id, id) ON DELETE RESTRICT,
    CONSTRAINT fk_payments_gateway_account_id FOREIGN KEY (tenant_id, gateway_account_id) REFERENCES
        payment_gateway_accounts (tenant_id, id) ON DELETE RESTRICT
)""",
    "CREATE INDEX ix_payments_intent ON payments (tenant_id, payment_intent_id)",
    """
CREATE TABLE refunds (
    id uuid NOT NULL DEFAULT gen_random_uuid(),
    tenant_id uuid NOT NULL DEFAULT current_tenant_id(),
    payment_id uuid NOT NULL,
    amount_paise bigint NOT NULL,
    rule text NOT NULL,
    reason_code text NOT NULL,
    requested_by uuid,
    approved_by uuid,
    needs_approval boolean NOT NULL DEFAULT true,
    status text NOT NULL DEFAULT 'requested',
    provider_refund_id text,
    idempotency_key text NOT NULL,
    processed_at timestamptz,
    created_at timestamptz NOT NULL DEFAULT now(),
    updated_at timestamptz NOT NULL DEFAULT now(),
    created_by uuid,
    updated_by uuid,
    version integer NOT NULL DEFAULT 1,
    CONSTRAINT pk_refunds PRIMARY KEY (id),
    CONSTRAINT uq_refunds_tenant_id_id UNIQUE (tenant_id, id),
    CONSTRAINT ck_refunds_two_person CHECK (approved_by IS NULL OR approved_by IS DISTINCT FROM
        requested_by),
    CONSTRAINT ck_refunds_requester CHECK ((rule = 'staff_request') = (requested_by IS NOT NULL)),
    CONSTRAINT ck_refunds_approval CHECK (approved_by IS NOT NULL OR status IN ('requested', 'rejected') OR
        (NOT needs_approval AND status <> 'approved')),
    CONSTRAINT ck_refunds_rule CHECK (rule IN ('auto_late_payment', 'auto_doctor_no_show', 'staff_request')),
    CONSTRAINT ck_refunds_reason_code CHECK (reason_code ~ '^[a-z0-9_]{1,40}$'),
    CONSTRAINT ck_refunds_status CHECK (status IN ('requested', 'approved', 'processing', 'processed',
        'failed', 'rejected')),
    CONSTRAINT ck_refunds_amount_paise CHECK (amount_paise > 0),
    CONSTRAINT ck_refunds_version CHECK (version >= 1),
    CONSTRAINT ck_refunds_text CHECK (char_length(provider_refund_id) BETWEEN 1 AND 255 AND
        char_length(idempotency_key) BETWEEN 1 AND 255),
    CONSTRAINT fk_refunds_payment_id FOREIGN KEY (tenant_id, payment_id) REFERENCES payments (tenant_id, id)
        ON DELETE RESTRICT,
    CONSTRAINT fk_refunds_requested_by FOREIGN KEY (tenant_id, requested_by) REFERENCES staff_users
        (tenant_id, id) ON DELETE RESTRICT,
    CONSTRAINT fk_refunds_approved_by FOREIGN KEY (tenant_id, approved_by) REFERENCES staff_users
        (tenant_id, id) ON DELETE RESTRICT
)""",
    "CREATE UNIQUE INDEX ux_refunds_idempotency ON refunds (tenant_id, idempotency_key)",
    "CREATE UNIQUE INDEX ux_refunds_provider ON refunds (tenant_id, provider_refund_id) WHERE "
    "provider_refund_id IS NOT NULL",
    """
CREATE TABLE payment_events (
    id uuid NOT NULL DEFAULT gen_random_uuid(),
    tenant_id uuid NOT NULL DEFAULT current_tenant_id(),
    payment_intent_id uuid,
    payment_id uuid,
    refund_id uuid,
    source text NOT NULL,
    provider_event_id text,
    event_type text NOT NULL,
    old_status text,
    new_status text NOT NULL,
    amount_paise bigint,
    webhook_inbox_id uuid,
    occurred_at timestamptz NOT NULL,
    created_at timestamptz NOT NULL DEFAULT now(),
    CONSTRAINT pk_payment_events PRIMARY KEY (id),
    CONSTRAINT uq_payment_events_tenant_id_id UNIQUE (tenant_id, id),
    CONSTRAINT ck_payment_events_subject CHECK (num_nonnulls(payment_intent_id, payment_id, refund_id) >= 1),
    CONSTRAINT ck_payment_events_source CHECK (source IN ('webhook', 'reconciliation', 'api_response')),
    CONSTRAINT ck_payment_events_amount_paise CHECK (amount_paise >= 0),
    CONSTRAINT ck_payment_events_text CHECK (char_length(provider_event_id) BETWEEN 1 AND 255 AND
        char_length(event_type) BETWEEN 1 AND 100 AND char_length(old_status) BETWEEN 1 AND 40 AND
        char_length(new_status) BETWEEN 1 AND 40),
    CONSTRAINT fk_payment_events_payment_intent_id FOREIGN KEY (tenant_id, payment_intent_id) REFERENCES
        payment_intents (tenant_id, id) ON DELETE RESTRICT,
    CONSTRAINT fk_payment_events_payment_id FOREIGN KEY (tenant_id, payment_id) REFERENCES payments
        (tenant_id, id) ON DELETE RESTRICT,
    CONSTRAINT fk_payment_events_refund_id FOREIGN KEY (tenant_id, refund_id) REFERENCES refunds (tenant_id,
        id) ON DELETE RESTRICT,
    CONSTRAINT fk_payment_events_webhook_inbox_id FOREIGN KEY (tenant_id, webhook_inbox_id) REFERENCES
        webhook_inbox (tenant_id, id) ON DELETE RESTRICT
)""",
    "CREATE UNIQUE INDEX ux_payment_events_provider ON payment_events (tenant_id, source, "
    "provider_event_id) WHERE provider_event_id IS NOT NULL",
    "CREATE INDEX ix_payment_events_intent ON payment_events (tenant_id, payment_intent_id, occurred_at)",
    """
CREATE TABLE settlements (
    id uuid NOT NULL DEFAULT gen_random_uuid(),
    tenant_id uuid NOT NULL DEFAULT current_tenant_id(),
    gateway_account_id uuid NOT NULL,
    provider_settlement_id text NOT NULL,
    settled_on date NOT NULL,
    amount_paise bigint NOT NULL,
    fees_paise bigint NOT NULL DEFAULT 0,
    tax_paise bigint NOT NULL DEFAULT 0,
    utr text,
    items_count integer NOT NULL DEFAULT 0,
    fetched_at timestamptz NOT NULL DEFAULT now(),
    created_at timestamptz NOT NULL DEFAULT now(),
    updated_at timestamptz NOT NULL DEFAULT now(),
    created_by uuid,
    updated_by uuid,
    version integer NOT NULL DEFAULT 1,
    CONSTRAINT pk_settlements PRIMARY KEY (id),
    CONSTRAINT uq_settlements_tenant_id_id UNIQUE (tenant_id, id),
    CONSTRAINT uq_settlements_provider UNIQUE (tenant_id, gateway_account_id, provider_settlement_id),
    CONSTRAINT ck_settlements_numbers CHECK (fees_paise >= 0 AND tax_paise >= 0 AND items_count >= 0),
    CONSTRAINT ck_settlements_version CHECK (version >= 1),
    CONSTRAINT ck_settlements_text CHECK (char_length(provider_settlement_id) BETWEEN 1 AND 255 AND
        char_length(utr) BETWEEN 1 AND 64),
    CONSTRAINT fk_settlements_gateway_account_id FOREIGN KEY (tenant_id, gateway_account_id) REFERENCES
        payment_gateway_accounts (tenant_id, id) ON DELETE RESTRICT
)""",
    """
CREATE TABLE reconciliation_runs (
    id uuid NOT NULL DEFAULT gen_random_uuid(),
    tenant_id uuid NOT NULL DEFAULT current_tenant_id(),
    gateway_account_id uuid NOT NULL,
    business_date date NOT NULL,
    status text NOT NULL DEFAULT 'running',
    attempts smallint NOT NULL DEFAULT 0,
    started_at timestamptz NOT NULL DEFAULT now(),
    finished_at timestamptz,
    counts_doc jsonb NOT NULL DEFAULT '{}',
    created_at timestamptz NOT NULL DEFAULT now(),
    updated_at timestamptz NOT NULL DEFAULT now(),
    created_by uuid,
    updated_by uuid,
    version integer NOT NULL DEFAULT 1,
    CONSTRAINT pk_reconciliation_runs PRIMARY KEY (id),
    CONSTRAINT uq_reconciliation_runs_tenant_id_id UNIQUE (tenant_id, id),
    CONSTRAINT uq_reconciliation_runs_day UNIQUE (tenant_id, gateway_account_id, business_date),
    CONSTRAINT ck_reconciliation_runs_status CHECK (status IN ('running', 'completed', 'failed',
        'not_reconciled')),
    CONSTRAINT ck_reconciliation_runs_counts_doc CHECK (octet_length(counts_doc::text) <= 65536),
    CONSTRAINT ck_reconciliation_runs_attempts CHECK (attempts >= 0),
    CONSTRAINT ck_reconciliation_runs_version CHECK (version >= 1),
    CONSTRAINT fk_reconciliation_runs_gateway_account_id FOREIGN KEY (tenant_id, gateway_account_id)
        REFERENCES payment_gateway_accounts (tenant_id, id) ON DELETE RESTRICT
)""",
    """
CREATE TABLE reconciliation_items (
    id uuid NOT NULL DEFAULT gen_random_uuid(),
    tenant_id uuid NOT NULL DEFAULT current_tenant_id(),
    reconciliation_run_id uuid NOT NULL,
    category text NOT NULL,
    payment_intent_id uuid,
    payment_id uuid,
    refund_id uuid,
    settlement_id uuid,
    appointment_id uuid,
    provider_payment_id text,
    expected_paise bigint,
    actual_paise bigint,
    status text NOT NULL DEFAULT 'open',
    owner_staff_user_id uuid,
    resolution_note text,
    resolved_at timestamptz,
    created_at timestamptz NOT NULL DEFAULT now(),
    updated_at timestamptz NOT NULL DEFAULT now(),
    created_by uuid,
    updated_by uuid,
    version integer NOT NULL DEFAULT 1,
    CONSTRAINT pk_reconciliation_items PRIMARY KEY (id),
    CONSTRAINT uq_reconciliation_items_tenant_id_id UNIQUE (tenant_id, id),
    CONSTRAINT ck_reconciliation_items_resolved CHECK (status <> 'resolved' OR (resolution_note IS NOT NULL
        AND resolved_at IS NOT NULL)),
    CONSTRAINT ck_reconciliation_items_category CHECK (category IN ('paid_not_booked', 'booked_not_paid',
        'missing_his_receipt', 'amount_mismatch', 'refund_mismatch', 'settlement_differs',
        'unknown_payment')),
    CONSTRAINT ck_reconciliation_items_status CHECK (status IN ('open', 'assigned', 'resolved')),
    CONSTRAINT ck_reconciliation_items_version CHECK (version >= 1),
    CONSTRAINT ck_reconciliation_items_text CHECK (char_length(provider_payment_id) BETWEEN 1 AND 255 AND
        char_length(resolution_note) BETWEEN 1 AND 2000),
    CONSTRAINT fk_reconciliation_items_reconciliation_run_id FOREIGN KEY (tenant_id, reconciliation_run_id)
        REFERENCES reconciliation_runs (tenant_id, id) ON DELETE CASCADE,
    CONSTRAINT fk_reconciliation_items_payment_intent_id FOREIGN KEY (tenant_id, payment_intent_id)
        REFERENCES payment_intents (tenant_id, id) ON DELETE RESTRICT,
    CONSTRAINT fk_reconciliation_items_payment_id FOREIGN KEY (tenant_id, payment_id) REFERENCES payments
        (tenant_id, id) ON DELETE RESTRICT,
    CONSTRAINT fk_reconciliation_items_refund_id FOREIGN KEY (tenant_id, refund_id) REFERENCES refunds
        (tenant_id, id) ON DELETE RESTRICT,
    CONSTRAINT fk_reconciliation_items_settlement_id FOREIGN KEY (tenant_id, settlement_id) REFERENCES
        settlements (tenant_id, id) ON DELETE RESTRICT,
    CONSTRAINT fk_reconciliation_items_appointment_id FOREIGN KEY (tenant_id, appointment_id) REFERENCES
        appointments (tenant_id, id) ON DELETE RESTRICT,
    CONSTRAINT fk_reconciliation_items_owner_staff_user_id FOREIGN KEY (tenant_id, owner_staff_user_id)
        REFERENCES staff_users (tenant_id, id) ON DELETE RESTRICT
)""",
    "CREATE INDEX ix_reconciliation_items_open ON reconciliation_items (tenant_id, status, created_at) "
    "WHERE status <> 'resolved'",
    """
CREATE TABLE payment_receipts (
    id uuid NOT NULL DEFAULT gen_random_uuid(),
    tenant_id uuid NOT NULL DEFAULT current_tenant_id(),
    payment_id uuid NOT NULL,
    receipt_no text NOT NULL,
    document_id uuid,
    his_tax_tags_doc jsonb NOT NULL DEFAULT '{}',
    his_post_status text NOT NULL DEFAULT 'pending',
    his_receipt_ref text,
    sent_at timestamptz,
    created_at timestamptz NOT NULL DEFAULT now(),
    updated_at timestamptz NOT NULL DEFAULT now(),
    created_by uuid,
    updated_by uuid,
    version integer NOT NULL DEFAULT 1,
    CONSTRAINT pk_payment_receipts PRIMARY KEY (id),
    CONSTRAINT uq_payment_receipts_tenant_id_id UNIQUE (tenant_id, id),
    CONSTRAINT uq_payment_receipts_no UNIQUE (tenant_id, receipt_no),
    CONSTRAINT ck_payment_receipts_his_tax_tags_doc CHECK (octet_length(his_tax_tags_doc::text) <= 65536),
    CONSTRAINT ck_payment_receipts_his_post_status CHECK (his_post_status IN ('pending', 'posted', 'failed',
        'not_applicable')),
    CONSTRAINT ck_payment_receipts_version CHECK (version >= 1),
    CONSTRAINT ck_payment_receipts_text CHECK (char_length(receipt_no) BETWEEN 1 AND 40 AND
        char_length(his_receipt_ref) BETWEEN 1 AND 100),
    CONSTRAINT fk_payment_receipts_payment_id FOREIGN KEY (tenant_id, payment_id) REFERENCES payments
        (tenant_id, id) ON DELETE RESTRICT,
    CONSTRAINT fk_payment_receipts_document_id FOREIGN KEY (tenant_id, document_id) REFERENCES documents
        (tenant_id, id) ON DELETE RESTRICT
)""",
    "CREATE UNIQUE INDEX ux_payment_receipts_payment ON payment_receipts (tenant_id, payment_id)",
)


GUARD_DDL = (
    """
CREATE FUNCTION {s}.guard_refund_total() RETURNS trigger LANGUAGE plpgsql SET search_path = '' AS $guard$
DECLARE
    paid_paise bigint;
    paid_status text;
    refunded_paise bigint;
BEGIN
    IF NEW.status IN ('failed', 'rejected') THEN
        RETURN NEW;
    END IF;
    IF current_setting('transaction_isolation') <> 'read committed' THEN
        RAISE EXCEPTION USING ERRCODE = '25000',
            MESSAGE = TG_NAME || ': refunds are checked in a READ COMMITTED transaction only';
    END IF;
    SELECT p.amount_paise, p.status INTO paid_paise, paid_status FROM {s}.payments p
        WHERE p.tenant_id = NEW.tenant_id AND p.id = NEW.payment_id FOR UPDATE;
    IF NOT FOUND THEN
        RETURN NEW;
    END IF;
    IF paid_status NOT IN ('captured', 'partially_refunded', 'refunded') THEN
        RAISE EXCEPTION USING ERRCODE = '23514', CONSTRAINT = 'refunds_total_guard',
            MESSAGE = 'only a captured payment is refunded';
    END IF;
    SELECT coalesce(sum(r.amount_paise), 0) INTO refunded_paise FROM {s}.refunds r
        WHERE r.tenant_id = NEW.tenant_id AND r.payment_id = NEW.payment_id AND r.id <> NEW.id
            AND r.status NOT IN ('failed', 'rejected');
    IF refunded_paise + NEW.amount_paise > paid_paise THEN
        RAISE EXCEPTION USING ERRCODE = '23514', CONSTRAINT = 'refunds_total_guard',
            MESSAGE = 'the refunds of a payment do not exceed it';
    END IF;
    RETURN NEW;
END $guard$
""",
    "REVOKE ALL ON FUNCTION {s}.guard_refund_total() FROM PUBLIC",
    "CREATE TRIGGER refunds_total_guard BEFORE INSERT OR UPDATE OF payment_id, amount_paise, status "
    "ON refunds FOR EACH ROW EXECUTE FUNCTION {s}.guard_refund_total()",
    """
CREATE FUNCTION {s}.guard_payment_refunds() RETURNS trigger LANGUAGE plpgsql SET search_path = '' AS $guard$
DECLARE
    refunded_paise bigint;
BEGIN
    IF NEW.amount_paise = OLD.amount_paise AND NEW.status = OLD.status THEN
        RETURN NEW;
    END IF;
    IF current_setting('transaction_isolation') <> 'read committed' THEN
        RAISE EXCEPTION USING ERRCODE = '25000',
            MESSAGE = TG_NAME || ': refunds are checked in a READ COMMITTED transaction only';
    END IF;
    PERFORM FROM {s}.payments p WHERE p.tenant_id = NEW.tenant_id AND p.id = NEW.id FOR UPDATE;
    SELECT coalesce(sum(r.amount_paise), 0) INTO refunded_paise FROM {s}.refunds r
        WHERE r.tenant_id = NEW.tenant_id AND r.payment_id = NEW.id
            AND r.status NOT IN ('failed', 'rejected');
    IF refunded_paise = 0 THEN
        RETURN NEW;
    END IF;
    IF NEW.status NOT IN ('captured', 'partially_refunded', 'refunded') THEN
        RAISE EXCEPTION USING ERRCODE = '23514', CONSTRAINT = 'payments_refund_guard',
            MESSAGE = 'a payment with refunds stays captured';
    END IF;
    IF refunded_paise > NEW.amount_paise THEN
        RAISE EXCEPTION USING ERRCODE = '23514', CONSTRAINT = 'payments_refund_guard',
            MESSAGE = 'the refunds of a payment do not exceed it';
    END IF;
    RETURN NEW;
END $guard$
""",
    "REVOKE ALL ON FUNCTION {s}.guard_payment_refunds() FROM PUBLIC",
    "CREATE TRIGGER payments_refund_guard BEFORE UPDATE OF amount_paise, status "
    "ON payments FOR EACH ROW EXECUTE FUNCTION {s}.guard_payment_refunds()",
    """
CREATE FUNCTION {s}.guard_refund_request() RETURNS trigger LANGUAGE plpgsql SET search_path = '' AS $guard$
BEGIN
    IF NEW.rule IS DISTINCT FROM OLD.rule OR NEW.requested_by IS DISTINCT FROM OLD.requested_by
        OR NEW.needs_approval IS DISTINCT FROM OLD.needs_approval THEN
        RAISE EXCEPTION USING ERRCODE = '23514', CONSTRAINT = 'refunds_request_guard',
            MESSAGE = 'a refund keeps its rule, requester and approval need';
    END IF;
    RETURN NEW;
END $guard$
""",
    "REVOKE ALL ON FUNCTION {s}.guard_refund_request() FROM PUBLIC",
    "CREATE TRIGGER refunds_request_guard BEFORE UPDATE OF rule, requested_by, needs_approval "
    "ON refunds FOR EACH ROW EXECUTE FUNCTION {s}.guard_refund_request()",
)
GUARD_FUNCTIONS = ("guard_refund_total", "guard_payment_refunds", "guard_refund_request")


def upgrade() -> None:
    where = target()
    create_tables(where, TABLE_DDL, TABLES, append_only=APPEND_ONLY)
    run_together(statement.format(s=where.schema) for statement in GUARD_DDL)
    steps = Steps(revision, "upgrade", where)
    steps.add_foreign_keys([LEGAL_HOLD_KEY])
    steps.report()


def downgrade() -> None:
    where = target()
    op.execute(f"SET LOCAL lock_timeout = '{LOCK_TIMEOUT}'")
    op.execute(f"ALTER TABLE {LEGAL_HOLD_KEY.table} DROP CONSTRAINT IF EXISTS {LEGAL_HOLD_KEY.name}")
    drop_tables(revision, TABLES)
    for function in GUARD_FUNCTIONS:
        op.execute(f"DROP FUNCTION IF EXISTS {where.schema}.{function}()")
