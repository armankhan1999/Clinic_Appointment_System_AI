"""Patients, account holders and what belongs to them (data LLD 3.5, 4.4, 4.1 rules M-3 to M-5, M-9, M-11 to
M-13, M-15; stories E06-S01, S02, S05 to S10, E07-S03, S05 to S07, E08-S01, S04, E15-S08).

Expand revision with a backfill for release R1, run as clinic_migrator with search_path set to the tenant
schema (env.py).

1. In one transaction: ten new tables, born final, and the new columns of patients. Every Phase 1 column of
   patients stays, with its values; Phase 1 code goes on reading and writing them (contract: 0027).
   scan_share_tokens.queue_token_id gets its foreign key in 0017, which creates queue_tokens (rule M-15).
   patient_sessions, otp_challenges and consent_records get their key to account_holders now.
2. Step by step, under the mark of clinic.db.unfinished: the Phase 1 checks of patients make room for the new
   channels and for a person without a number of their own, the new checks and foreign keys are validated, and
   the indexes are built without blocking writes.
3. An account holder and a `self` link for every patient who registered over Telegram, in batches, for each
   tenant. Their IDs are the patient's, so a re-run inserts nothing twice.

Contact numbers are encrypted under the application's keys, so no SQL here reads or writes one: phone_ct,
phone_bidx and phone_last4 stay NULL, and the job backfill_account_holders (E06-S01-T03) fills them from
patients.phone. The same job creates the holder of a patient without a Telegram account (a walk-in), because a
holder must have a number or a Telegram account (ck_account_holders_erased). The revision reports how many
patients are left for it.

Downgrade: drops what this revision added and puts the Phase 1 checks back. It stops, with counts, while rows
exist that the revision did not write, or while a patient has a value that Phase 1 cannot hold;
-x allow_data_loss=0013 overrides it (rule M-12).

Revision ID: 0013
Revises: 0012
Create Date: 2026-12-17
"""

import json
from collections.abc import Sequence

from alembic import op
from sqlalchemy import text

from batching import Backfill, run_backfill
from clinic.db.unfinished import step_by_step
from newtables import (
    LOCK_TIMEOUT,
    as_tenant,
    create_tables,
    drop_tables,
    has_column,
    refuse_data_loss,
    target,
    tenant_ids,
)
from steps import Steps, tenant_key

revision: str = "0013"
down_revision: str | None = "0012"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None
PHASE = "expand"

TABLES = (
    "account_holders",
    "family_links",
    "person_identifiers",
    "abdm_transactions",
    "identity_verifications",
    "merge_candidates",
    "merge_decisions",
    "patient_change_requests",
    "abdm_counters",
    "scan_share_tokens",
)

DDL = (
    """
CREATE TABLE account_holders (
    id uuid NOT NULL DEFAULT gen_random_uuid(),
    tenant_id uuid NOT NULL DEFAULT current_tenant_id(),
    phone_ct bytea,
    phone_bidx bytea,
    phone_last4 text,
    phone_verified_at timestamptz,
    whatsapp_wa_id_ct bytea,
    whatsapp_wa_id_bidx bytea,
    telegram_user_id bigint,
    email_ct bytea,
    email_bidx bytea,
    email_verified_at timestamptz,
    enc_key_version smallint,
    bidx_key_version smallint,
    display_name text,
    preferred_locale text NOT NULL DEFAULT 'en',
    preferred_channel text NOT NULL DEFAULT 'whatsapp',
    status text NOT NULL DEFAULT 'active',
    erased_at timestamptz,
    record_group text NOT NULL DEFAULT 'default',
    created_at timestamptz NOT NULL DEFAULT now(),
    updated_at timestamptz NOT NULL DEFAULT now(),
    created_by uuid,
    updated_by uuid,
    version integer NOT NULL DEFAULT 1,
    CONSTRAINT pk_account_holders PRIMARY KEY (id),
    CONSTRAINT uq_account_holders_tenant_id_id UNIQUE (tenant_id, id),
    CONSTRAINT ck_account_holders_preferred_channel CHECK (
        preferred_channel IN ('whatsapp', 'telegram', 'sms', 'voice')
    ),
    CONSTRAINT ck_account_holders_status CHECK (status IN ('active', 'blocked', 'erased')),
    CONSTRAINT ck_account_holders_phone CHECK (
        (phone_ct IS NULL) = (phone_bidx IS NULL) AND (phone_ct IS NULL) = (phone_last4 IS NULL)
        AND (phone_last4 IS NULL OR phone_last4 ~ '^[0-9]{4}$')
    ),
    CONSTRAINT ck_account_holders_wa CHECK ((whatsapp_wa_id_ct IS NULL) = (whatsapp_wa_id_bidx IS NULL)),
    CONSTRAINT ck_account_holders_email CHECK (
        (email_ct IS NULL) = (email_bidx IS NULL) AND (email_verified_at IS NULL OR email_ct IS NOT NULL)
    ),
    CONSTRAINT ck_account_holders_erased CHECK (
        (status = 'erased') = (erased_at IS NOT NULL) AND (status = 'erased' OR phone_bidx IS NOT NULL
        OR telegram_user_id IS NOT NULL)
    ),
    CONSTRAINT ck_account_holders_version CHECK (version >= 1),
    CONSTRAINT ck_account_holders_bidx CHECK (
        octet_length(phone_bidx) = 32 AND octet_length(whatsapp_wa_id_bidx) = 32
        AND octet_length(email_bidx) = 32
    ),
    CONSTRAINT ck_account_holders_key_versions CHECK (
        enc_key_version >= 1 AND bidx_key_version >= 1 AND ((phone_ct IS NULL AND whatsapp_wa_id_ct IS NULL
        AND email_ct IS NULL) OR (enc_key_version IS NOT NULL AND bidx_key_version IS NOT NULL))
    ),
    CONSTRAINT ck_account_holders_text CHECK (
        char_length(display_name) BETWEEN 1 AND 120 AND char_length(preferred_locale) BETWEEN 2 AND 35
        AND char_length(record_group) BETWEEN 1 AND 60
    ),
    CONSTRAINT fk_account_holders_tenant_id FOREIGN KEY (tenant_id)
        REFERENCES organisations (tenant_id) ON DELETE RESTRICT
)""",
    """
CREATE UNIQUE INDEX ux_account_holders_tenant_phone ON account_holders (tenant_id, record_group, phone_bidx)
    WHERE phone_bidx IS NOT NULL""",
    """
CREATE UNIQUE INDEX ux_account_holders_tenant_wa
    ON account_holders (tenant_id, record_group, whatsapp_wa_id_bidx)
    WHERE whatsapp_wa_id_bidx IS NOT NULL""",
    """
CREATE INDEX ix_account_holders_email ON account_holders (tenant_id, email_bidx)
    WHERE email_bidx IS NOT NULL""",
    """
CREATE UNIQUE INDEX ux_account_holders_tenant_telegram
    ON account_holders (tenant_id, record_group, telegram_user_id)
    WHERE telegram_user_id IS NOT NULL""",
    """
CREATE TABLE family_links (
    id uuid NOT NULL DEFAULT gen_random_uuid(),
    tenant_id uuid NOT NULL DEFAULT current_tenant_id(),
    account_holder_id uuid NOT NULL,
    patient_id uuid NOT NULL,
    relationship text NOT NULL,
    is_guardian boolean NOT NULL DEFAULT false,
    can_book boolean NOT NULL DEFAULT true,
    can_view_documents boolean NOT NULL DEFAULT false,
    document_scope text[],
    access_expires_at timestamptz,
    can_view_history boolean NOT NULL DEFAULT false,
    receives_reminders boolean NOT NULL DEFAULT true,
    consent_record_id uuid,
    status text NOT NULL DEFAULT 'active',
    verified_at timestamptz,
    revoked_at timestamptz,
    created_at timestamptz NOT NULL DEFAULT now(),
    updated_at timestamptz NOT NULL DEFAULT now(),
    created_by uuid,
    updated_by uuid,
    version integer NOT NULL DEFAULT 1,
    CONSTRAINT pk_family_links PRIMARY KEY (id),
    CONSTRAINT uq_family_links_tenant_id_id UNIQUE (tenant_id, id),
    CONSTRAINT ck_family_links_relationship CHECK (
        relationship IN ('self', 'spouse', 'child', 'parent', 'sibling', 'grandparent', 'other')
    ),
    CONSTRAINT ck_family_links_status CHECK (status IN ('active', 'revoked')),
    CONSTRAINT ck_family_links_state CHECK ((status = 'revoked') = (revoked_at IS NOT NULL)),
    CONSTRAINT ck_family_links_document_access CHECK (
        NOT can_view_documents OR consent_record_id IS NOT NULL OR is_guardian
    ),
    CONSTRAINT ck_family_links_version CHECK (version >= 1),
    CONSTRAINT ck_family_links_document_scope CHECK (
        cardinality(document_scope) >= 1
        AND document_scope <@ ARRAY['lab', 'radiology', 'prescription', 'other']
    ),
    CONSTRAINT fk_family_links_account_holder_id FOREIGN KEY (tenant_id, account_holder_id)
        REFERENCES account_holders (tenant_id, id) ON DELETE RESTRICT,
    CONSTRAINT fk_family_links_patient_id FOREIGN KEY (tenant_id, patient_id)
        REFERENCES patients (tenant_id, id) ON DELETE RESTRICT,
    CONSTRAINT fk_family_links_consent_record_id FOREIGN KEY (tenant_id, consent_record_id)
        REFERENCES consent_records (tenant_id, id) ON DELETE RESTRICT
)""",
    """
CREATE UNIQUE INDEX ux_family_links_active ON family_links (tenant_id, account_holder_id, patient_id)
    WHERE status = 'active'""",
    """
CREATE UNIQUE INDEX ux_family_links_self ON family_links (tenant_id, account_holder_id)
    WHERE relationship = 'self' AND status = 'active'""",
    "CREATE INDEX ix_family_links_tenant_patient ON family_links (tenant_id, patient_id)",
    """
CREATE TABLE person_identifiers (
    id uuid NOT NULL DEFAULT gen_random_uuid(),
    tenant_id uuid NOT NULL DEFAULT current_tenant_id(),
    patient_id uuid NOT NULL,
    kind text NOT NULL,
    issuer text NOT NULL,
    value_ct bytea NOT NULL,
    value_bidx bytea NOT NULL,
    value_last4 text NOT NULL,
    enc_key_version smallint NOT NULL,
    bidx_key_version smallint NOT NULL,
    status text NOT NULL DEFAULT 'active',
    verified_at timestamptz,
    verified_via text,
    created_at timestamptz NOT NULL DEFAULT now(),
    updated_at timestamptz NOT NULL DEFAULT now(),
    created_by uuid,
    updated_by uuid,
    version integer NOT NULL DEFAULT 1,
    CONSTRAINT pk_person_identifiers PRIMARY KEY (id),
    CONSTRAINT uq_person_identifiers_tenant_id_id UNIQUE (tenant_id, id),
    CONSTRAINT ck_person_identifiers_kind CHECK (
        kind IN ('uhid', 'his_patient_id', 'abha_number', 'abha_address', 'legacy_mrn')
    ),
    CONSTRAINT ck_person_identifiers_status CHECK (status IN ('active', 'superseded', 'revoked')),
    CONSTRAINT ck_person_identifiers_verified_via CHECK (
        verified_via IN ('abdm_otp', 'abdm_demographic', 'his_match', 'staff_document')
    ),
    CONSTRAINT ck_person_identifiers_version CHECK (version >= 1),
    CONSTRAINT ck_person_identifiers_issuer CHECK (
        kind NOT IN ('abha_number', 'abha_address') OR issuer = 'abdm'
    ),
    CONSTRAINT ck_person_identifiers_bidx CHECK (octet_length(value_bidx) = 32),
    CONSTRAINT ck_person_identifiers_key_versions CHECK (enc_key_version >= 1 AND bidx_key_version >= 1),
    CONSTRAINT ck_person_identifiers_text CHECK (
        char_length(issuer) BETWEEN 1 AND 60 AND char_length(value_last4) BETWEEN 1 AND 4
    ),
    CONSTRAINT fk_person_identifiers_patient_id FOREIGN KEY (tenant_id, patient_id)
        REFERENCES patients (tenant_id, id) ON DELETE RESTRICT
)""",
    """
CREATE UNIQUE INDEX ux_person_identifiers_value ON person_identifiers (tenant_id, kind, issuer, value_bidx)
    WHERE status = 'active'""",
    "CREATE INDEX ix_person_identifiers_tenant_patient ON person_identifiers (tenant_id, patient_id)",
    """
CREATE TABLE abdm_transactions (
    id uuid NOT NULL DEFAULT gen_random_uuid(),
    tenant_id uuid NOT NULL DEFAULT current_tenant_id(),
    branch_id uuid,
    kind text NOT NULL,
    patient_id uuid,
    account_holder_id uuid,
    request_id uuid NOT NULL,
    gateway_txn_id text,
    status text NOT NULL DEFAULT 'started',
    error_code text,
    started_at timestamptz NOT NULL DEFAULT now(),
    completed_at timestamptz,
    response_ms integer,
    created_at timestamptz NOT NULL DEFAULT now(),
    updated_at timestamptz NOT NULL DEFAULT now(),
    created_by uuid,
    updated_by uuid,
    version integer NOT NULL DEFAULT 1,
    CONSTRAINT pk_abdm_transactions PRIMARY KEY (id),
    CONSTRAINT uq_abdm_transactions_tenant_id_id UNIQUE (tenant_id, id),
    CONSTRAINT ck_abdm_transactions_kind CHECK (
        kind IN ('abha_verify_otp', 'abha_verify_demographic', 'abha_create', 'scan_share',
        'care_context_link', 'consent_request', 'data_transfer')
    ),
    CONSTRAINT ck_abdm_transactions_status CHECK (
        status IN ('started', 'otp_sent', 'succeeded', 'failed', 'timed_out', 'abdm_unavailable')
    ),
    CONSTRAINT ck_abdm_transactions_version CHECK (version >= 1),
    CONSTRAINT ck_abdm_transactions_response_ms CHECK (response_ms >= 0),
    CONSTRAINT ck_abdm_transactions_text CHECK (
        char_length(gateway_txn_id) BETWEEN 1 AND 120 AND char_length(error_code) BETWEEN 1 AND 60
    ),
    CONSTRAINT fk_abdm_transactions_patient_id FOREIGN KEY (tenant_id, patient_id)
        REFERENCES patients (tenant_id, id) ON DELETE RESTRICT,
    CONSTRAINT fk_abdm_transactions_account_holder_id FOREIGN KEY (tenant_id, account_holder_id)
        REFERENCES account_holders (tenant_id, id) ON DELETE RESTRICT,
    CONSTRAINT fk_abdm_transactions_branch_id FOREIGN KEY (tenant_id, branch_id)
        REFERENCES branches (tenant_id, id) ON DELETE RESTRICT
)""",
    "CREATE UNIQUE INDEX ux_abdm_transactions_request ON abdm_transactions (tenant_id, request_id)",
    "CREATE INDEX ix_abdm_transactions_kind_started ON abdm_transactions (tenant_id, kind, started_at)",
    """
CREATE TABLE identity_verifications (
    id uuid NOT NULL DEFAULT gen_random_uuid(),
    tenant_id uuid NOT NULL DEFAULT current_tenant_id(),
    patient_id uuid NOT NULL,
    account_holder_id uuid,
    method text NOT NULL,
    outcome text NOT NULL,
    performed_by uuid,
    abdm_transaction_id uuid,
    evidence_doc jsonb NOT NULL DEFAULT '{}',
    created_at timestamptz NOT NULL DEFAULT now(),
    CONSTRAINT pk_identity_verifications PRIMARY KEY (id),
    CONSTRAINT uq_identity_verifications_tenant_id_id UNIQUE (tenant_id, id),
    CONSTRAINT ck_identity_verifications_method CHECK (
        method IN ('name_dob_match', 'abha_otp', 'abha_demographic', 'his_match', 'staff_document_check')
    ),
    CONSTRAINT ck_identity_verifications_outcome CHECK (outcome IN ('passed', 'failed', 'partial')),
    CONSTRAINT ck_identity_verifications_evidence_doc CHECK (octet_length(evidence_doc::text) <= 65536),
    CONSTRAINT fk_identity_verifications_patient_id FOREIGN KEY (tenant_id, patient_id)
        REFERENCES patients (tenant_id, id) ON DELETE RESTRICT,
    CONSTRAINT fk_identity_verifications_account_holder_id FOREIGN KEY (tenant_id, account_holder_id)
        REFERENCES account_holders (tenant_id, id) ON DELETE RESTRICT,
    CONSTRAINT fk_identity_verifications_abdm_transaction_id FOREIGN KEY (tenant_id, abdm_transaction_id)
        REFERENCES abdm_transactions (tenant_id, id) ON DELETE RESTRICT
)""",
    """
CREATE INDEX ix_identity_verifications_tenant_patient
    ON identity_verifications (tenant_id, patient_id, created_at DESC)""",
    """
CREATE TABLE merge_candidates (
    id uuid NOT NULL DEFAULT gen_random_uuid(),
    tenant_id uuid NOT NULL DEFAULT current_tenant_id(),
    patient_a_id uuid NOT NULL,
    patient_b_id uuid NOT NULL,
    score numeric(5,4) NOT NULL,
    reasons text[] NOT NULL,
    detected_by text NOT NULL,
    status text NOT NULL DEFAULT 'open',
    reviewed_by uuid,
    reviewed_at timestamptz,
    field_scores_doc jsonb NOT NULL DEFAULT '{}',
    matcher_version text,
    suppressed_fields_hash bytea,
    created_at timestamptz NOT NULL DEFAULT now(),
    updated_at timestamptz NOT NULL DEFAULT now(),
    created_by uuid,
    updated_by uuid,
    version integer NOT NULL DEFAULT 1,
    CONSTRAINT pk_merge_candidates PRIMARY KEY (id),
    CONSTRAINT uq_merge_candidates_tenant_id_id UNIQUE (tenant_id, id),
    CONSTRAINT uq_merge_candidates_pair UNIQUE (tenant_id, patient_a_id, patient_b_id),
    CONSTRAINT ck_merge_candidates_detected_by CHECK (
        detected_by IN ('registration', 'nightly_job', 'his_sync')
    ),
    CONSTRAINT ck_merge_candidates_status CHECK (status IN ('open', 'merged', 'not_duplicate', 'deferred')),
    CONSTRAINT ck_merge_candidates_order CHECK (patient_a_id < patient_b_id),
    CONSTRAINT ck_merge_candidates_suppressed CHECK (
        status <> 'not_duplicate' OR suppressed_fields_hash IS NOT NULL
    ),
    CONSTRAINT ck_merge_candidates_version CHECK (version >= 1),
    CONSTRAINT ck_merge_candidates_score CHECK (score BETWEEN 0 AND 1),
    CONSTRAINT ck_merge_candidates_reasons CHECK (
        cardinality(reasons) >= 1
        AND reasons <@ ARRAY['name_dob_match', 'same_account_holder', 'same_identifier', 'his_link']
    ),
    CONSTRAINT ck_merge_candidates_hash CHECK (octet_length(suppressed_fields_hash) = 32),
    CONSTRAINT ck_merge_candidates_text CHECK (
        char_length(matcher_version) BETWEEN 1 AND 60 AND octet_length(field_scores_doc::text) <= 65536
    ),
    CONSTRAINT fk_merge_candidates_patient_a_id FOREIGN KEY (tenant_id, patient_a_id)
        REFERENCES patients (tenant_id, id) ON DELETE RESTRICT,
    CONSTRAINT fk_merge_candidates_patient_b_id FOREIGN KEY (tenant_id, patient_b_id)
        REFERENCES patients (tenant_id, id) ON DELETE RESTRICT
)""",
    """
CREATE INDEX ix_merge_candidates_open ON merge_candidates (tenant_id, score DESC) WHERE status = 'open'""",
    """
CREATE TABLE merge_decisions (
    id uuid NOT NULL DEFAULT gen_random_uuid(),
    tenant_id uuid NOT NULL DEFAULT current_tenant_id(),
    merge_candidate_id uuid,
    survivor_patient_id uuid NOT NULL,
    merged_patient_id uuid NOT NULL,
    decision text NOT NULL,
    decided_by uuid NOT NULL,
    reason text NOT NULL,
    moved_doc jsonb NOT NULL DEFAULT '{}',
    reverses_decision_id uuid,
    created_at timestamptz NOT NULL DEFAULT now(),
    CONSTRAINT pk_merge_decisions PRIMARY KEY (id),
    CONSTRAINT uq_merge_decisions_tenant_id_id UNIQUE (tenant_id, id),
    CONSTRAINT ck_merge_decisions_decision CHECK (decision IN ('merge', 'not_duplicate', 'unmerge')),
    CONSTRAINT ck_merge_decisions_reversal CHECK (
        (decision = 'unmerge') = (reverses_decision_id IS NOT NULL)
    ),
    CONSTRAINT ck_merge_decisions_patients CHECK (survivor_patient_id <> merged_patient_id),
    CONSTRAINT ck_merge_decisions_text CHECK (
        char_length(reason) BETWEEN 1 AND 500 AND octet_length(moved_doc::text) <= 1048576
    ),
    CONSTRAINT fk_merge_decisions_reverses_decision_id FOREIGN KEY (tenant_id, reverses_decision_id)
        REFERENCES merge_decisions (tenant_id, id) ON DELETE RESTRICT,
    CONSTRAINT fk_merge_decisions_merge_candidate_id FOREIGN KEY (tenant_id, merge_candidate_id)
        REFERENCES merge_candidates (tenant_id, id) ON DELETE RESTRICT,
    CONSTRAINT fk_merge_decisions_survivor_patient_id FOREIGN KEY (tenant_id, survivor_patient_id)
        REFERENCES patients (tenant_id, id) ON DELETE RESTRICT,
    CONSTRAINT fk_merge_decisions_merged_patient_id FOREIGN KEY (tenant_id, merged_patient_id)
        REFERENCES patients (tenant_id, id) ON DELETE RESTRICT
)""",
    """
CREATE UNIQUE INDEX ux_merge_decisions_reversed ON merge_decisions (tenant_id, reverses_decision_id)
    WHERE reverses_decision_id IS NOT NULL""",
    """
CREATE TABLE patient_change_requests (
    id uuid NOT NULL DEFAULT gen_random_uuid(),
    tenant_id uuid NOT NULL DEFAULT current_tenant_id(),
    patient_id uuid NOT NULL,
    field text NOT NULL,
    person_identifier_id uuid,
    old_value_ct bytea,
    new_value_ct bytea NOT NULL,
    enc_key_version smallint NOT NULL,
    requested_by uuid NOT NULL,
    otp_verified_at timestamptz NOT NULL,
    status text NOT NULL DEFAULT 'pending',
    reviewed_by uuid,
    reviewed_at timestamptz,
    reason text,
    created_at timestamptz NOT NULL DEFAULT now(),
    updated_at timestamptz NOT NULL DEFAULT now(),
    created_by uuid,
    updated_by uuid,
    version integer NOT NULL DEFAULT 1,
    CONSTRAINT pk_patient_change_requests PRIMARY KEY (id),
    CONSTRAINT uq_patient_change_requests_tenant_id_id UNIQUE (tenant_id, id),
    CONSTRAINT ck_patient_change_requests_status CHECK (status IN ('pending', 'approved', 'rejected')),
    CONSTRAINT ck_patient_change_requests_field CHECK (
        field IN ('date_of_birth', 'identifier')
        AND (field = 'identifier') = (person_identifier_id IS NOT NULL)
    ),
    CONSTRAINT ck_patient_change_requests_review CHECK (
        (status = 'pending') = (reviewed_by IS NULL AND reviewed_at IS NULL) AND (status <> 'rejected'
        OR reason IS NOT NULL)
    ),
    CONSTRAINT ck_patient_change_requests_version CHECK (version >= 1),
    CONSTRAINT ck_patient_change_requests_key_version CHECK (enc_key_version >= 1),
    CONSTRAINT ck_patient_change_requests_text CHECK (char_length(reason) BETWEEN 1 AND 300),
    CONSTRAINT fk_patient_change_requests_patient_id FOREIGN KEY (tenant_id, patient_id)
        REFERENCES patients (tenant_id, id) ON DELETE RESTRICT,
    CONSTRAINT fk_patient_change_requests_person_identifier_id FOREIGN KEY (tenant_id, person_identifier_id)
        REFERENCES person_identifiers (tenant_id, id) ON DELETE RESTRICT,
    CONSTRAINT fk_patient_change_requests_requested_by FOREIGN KEY (tenant_id, requested_by)
        REFERENCES account_holders (tenant_id, id) ON DELETE RESTRICT,
    CONSTRAINT fk_patient_change_requests_reviewed_by FOREIGN KEY (tenant_id, reviewed_by)
        REFERENCES staff_users (tenant_id, id) ON DELETE RESTRICT
)""",
    """
CREATE UNIQUE INDEX ux_patient_change_requests_pending
    ON patient_change_requests (tenant_id, patient_id, field, person_identifier_id) NULLS NOT DISTINCT
    WHERE status = 'pending'""",
    """
CREATE INDEX ix_patient_change_requests_queue ON patient_change_requests (tenant_id, created_at)
    WHERE status = 'pending'""",
    """
CREATE TABLE abdm_counters (
    id uuid NOT NULL DEFAULT gen_random_uuid(),
    tenant_id uuid NOT NULL DEFAULT current_tenant_id(),
    branch_id uuid NOT NULL,
    code text NOT NULL,
    name text NOT NULL,
    status text NOT NULL DEFAULT 'active',
    qr_issued_at timestamptz,
    retired_at timestamptz,
    created_at timestamptz NOT NULL DEFAULT now(),
    updated_at timestamptz NOT NULL DEFAULT now(),
    created_by uuid,
    updated_by uuid,
    version integer NOT NULL DEFAULT 1,
    CONSTRAINT pk_abdm_counters PRIMARY KEY (id),
    CONSTRAINT uq_abdm_counters_tenant_id_id UNIQUE (tenant_id, id),
    CONSTRAINT uq_abdm_counters_tenant_id_branch_id_code UNIQUE (tenant_id, branch_id, code),
    CONSTRAINT ck_abdm_counters_status CHECK (status IN ('active', 'inactive', 'retired')),
    CONSTRAINT ck_abdm_counters_code CHECK (code ~ '^[A-Za-z0-9]{1,20}$'),
    CONSTRAINT ck_abdm_counters_retired CHECK ((status = 'retired') = (retired_at IS NOT NULL)),
    CONSTRAINT ck_abdm_counters_version CHECK (version >= 1),
    CONSTRAINT ck_abdm_counters_text CHECK (char_length(name) BETWEEN 1 AND 80),
    CONSTRAINT fk_abdm_counters_branch_id FOREIGN KEY (tenant_id, branch_id)
        REFERENCES branches (tenant_id, id) ON DELETE RESTRICT
)""",
    """
CREATE TABLE scan_share_tokens (
    id uuid NOT NULL DEFAULT gen_random_uuid(),
    tenant_id uuid NOT NULL DEFAULT current_tenant_id(),
    abdm_counter_id uuid NOT NULL,
    abdm_transaction_id uuid NOT NULL,
    patient_id uuid,
    token_label text NOT NULL,
    status text NOT NULL DEFAULT 'issued',
    expires_at timestamptz NOT NULL,
    profile_ct bytea,
    enc_key_version smallint,
    received_at timestamptz NOT NULL DEFAULT now(),
    queue_token_id uuid,
    on_share_status text NOT NULL DEFAULT 'pending',
    on_share_attempts smallint NOT NULL DEFAULT 0,
    created_at timestamptz NOT NULL DEFAULT now(),
    updated_at timestamptz NOT NULL DEFAULT now(),
    created_by uuid,
    updated_by uuid,
    version integer NOT NULL DEFAULT 1,
    CONSTRAINT pk_scan_share_tokens PRIMARY KEY (id),
    CONSTRAINT uq_scan_share_tokens_tenant_id_id UNIQUE (tenant_id, id),
    CONSTRAINT uq_scan_share_tokens_txn UNIQUE (tenant_id, abdm_transaction_id),
    CONSTRAINT ck_scan_share_tokens_status CHECK (status IN ('issued', 'checked_in', 'expired')),
    CONSTRAINT ck_scan_share_tokens_on_share CHECK (
        on_share_status IN ('pending', 'acknowledged', 'missed') AND on_share_attempts >= 0
    ),
    CONSTRAINT ck_scan_share_tokens_version CHECK (version >= 1),
    CONSTRAINT ck_scan_share_tokens_key_version CHECK (
        enc_key_version >= 1 AND (profile_ct IS NULL OR enc_key_version IS NOT NULL)
    ),
    CONSTRAINT ck_scan_share_tokens_text CHECK (char_length(token_label) BETWEEN 1 AND 20),
    CONSTRAINT fk_scan_share_tokens_abdm_counter_id FOREIGN KEY (tenant_id, abdm_counter_id)
        REFERENCES abdm_counters (tenant_id, id) ON DELETE RESTRICT,
    CONSTRAINT fk_scan_share_tokens_abdm_transaction_id FOREIGN KEY (tenant_id, abdm_transaction_id)
        REFERENCES abdm_transactions (tenant_id, id) ON DELETE RESTRICT,
    CONSTRAINT fk_scan_share_tokens_patient_id FOREIGN KEY (tenant_id, patient_id)
        REFERENCES patients (tenant_id, id) ON DELETE RESTRICT
)""",
    "CREATE INDEX ix_scan_share_tokens_counter ON scan_share_tokens (tenant_id, abdm_counter_id, status)",
)

# The counter's code is printed in its QR code, so it must not change afterwards (E08-S01-AC3).
COUNTER_GUARD = (
    """
CREATE FUNCTION freeze_printed_counter_code() RETURNS trigger LANGUAGE plpgsql SET search_path = '' AS $$
BEGIN
    IF OLD.qr_issued_at IS NOT NULL
        AND (NEW.code, NEW.qr_issued_at) IS DISTINCT FROM (OLD.code, OLD.qr_issued_at)
    THEN
        RAISE EXCEPTION USING ERRCODE = '23514', CONSTRAINT = 'abdm_counters_code_frozen',
            MESSAGE = 'the code of a counter whose QR code was printed never changes';
    END IF;
    RETURN NEW;
END $$""",
    "CREATE TRIGGER abdm_counters_code_frozen BEFORE UPDATE OF code, qr_issued_at ON abdm_counters "
    "FOR EACH ROW EXECUTE FUNCTION freeze_printed_counter_code()",
    "REVOKE ALL ON FUNCTION freeze_printed_counter_code() FROM PUBLIC",
)

# One statement, so the lock on patients is short: no column needs a rewrite or a scan.
ADD_PATIENT_COLUMNS = """
ALTER TABLE patients
    ADD COLUMN phone_ct bytea,
    ADD COLUMN phone_bidx bytea,
    ADD COLUMN phone_last4 text,
    ADD COLUMN enc_key_version smallint,
    ADD COLUMN bidx_key_version smallint,
    ADD COLUMN date_of_birth date,
    ADD COLUMN sex text,
    ADD COLUMN preferred_locale text,
    ADD COLUMN his_match_status text NOT NULL DEFAULT 'none',
    ADD COLUMN abha_status text NOT NULL DEFAULT 'none',
    ADD COLUMN record_group text NOT NULL DEFAULT 'default',
    ADD COLUMN merged_into_id uuid,
    ADD COLUMN merged_at timestamptz,
    ADD COLUMN consent_review_due_at timestamptz,
    ADD COLUMN pincode text,
    ADD COLUMN name_phonetic text,
    ADD COLUMN name_translit text,
    ADD COLUMN created_by uuid,
    ADD COLUMN updated_by uuid"""
# Their checks, foreign key and indexes go with them.
DROP_PATIENT_COLUMNS = """
ALTER TABLE patients
    DROP COLUMN phone_ct, DROP COLUMN phone_bidx, DROP COLUMN phone_last4, DROP COLUMN enc_key_version,
    DROP COLUMN bidx_key_version, DROP COLUMN date_of_birth, DROP COLUMN sex, DROP COLUMN preferred_locale,
    DROP COLUMN his_match_status, DROP COLUMN abha_status, DROP COLUMN record_group,
    DROP COLUMN merged_into_id, DROP COLUMN merged_at, DROP COLUMN consent_review_due_at,
    DROP COLUMN pincode, DROP COLUMN name_phonetic, DROP COLUMN name_translit, DROP COLUMN created_by,
    DROP COLUMN updated_by"""

WIDER_CHECKS = {
    "ck_patients_identity": ("patients", "CHECK (deleted_at IS NOT NULL OR full_name IS NOT NULL)"),
    "ck_patients_consent_source": (
        "patients",
        "CHECK (consent_source IN ('telegram', 'staff_verbal', 'whatsapp', 'web', 'voice'))",
    ),
    "ck_patients_registered_via": (
        "patients",
        "CHECK (registered_via IN ('bot', 'staff', 'whatsapp', 'web', 'voice', 'contact_centre', "
        "'his_import', 'walk_in'))",
    ),
}
PHASE1_CHECKS = {
    "ck_patients_identity": (
        "patients",
        "CHECK (deleted_at IS NOT NULL "
        "OR (phone IS NOT NULL AND full_name IS NOT NULL AND consent_at IS NOT NULL))",
    ),
    "ck_patients_consent_source": ("patients", "CHECK (consent_source IN ('telegram', 'staff_verbal'))"),
    "ck_patients_registered_via": ("patients", "CHECK (registered_via IN ('bot', 'staff'))"),
}
NEW_CHECKS = {
    "ck_patients_phone_enc": (
        "patients",
        "CHECK ((phone_ct IS NULL) = (phone_bidx IS NULL) AND (phone_ct IS NULL) = (phone_last4 IS NULL) "
        "AND (deleted_at IS NULL OR phone_ct IS NULL))",
    ),
    "ck_patients_bidx": (
        "patients",
        "CHECK (octet_length(phone_bidx) = 32 AND phone_last4 ~ '^[0-9]{4}$')",
    ),
    "ck_patients_key_versions": (
        "patients",
        "CHECK (enc_key_version >= 1 AND bidx_key_version >= 1 "
        "AND (phone_ct IS NULL OR (enc_key_version IS NOT NULL AND bidx_key_version IS NOT NULL)))",
    ),
    "ck_patients_sex": ("patients", "CHECK (sex IN ('female', 'male', 'other', 'undisclosed'))"),
    "ck_patients_his_match_status": (
        "patients",
        "CHECK (his_match_status IN ('none', 'matched', 'pending', 'conflict'))",
    ),
    "ck_patients_abha_status": ("patients", "CHECK (abha_status IN ('none', 'pending', 'linked'))"),
    "ck_patients_merge": (
        "patients",
        "CHECK ((merged_into_id IS NULL) = (merged_at IS NULL) AND merged_into_id IS DISTINCT FROM id)",
    ),
    "ck_patients_pincode": ("patients", "CHECK (pincode IS NULL OR pincode ~ '^[1-9][0-9]{5}$')"),
    "ck_patients_text": (
        "patients",
        "CHECK (char_length(preferred_locale) BETWEEN 2 AND 35 "
        "AND char_length(record_group) BETWEEN 1 AND 60 AND char_length(name_phonetic) BETWEEN 1 AND 255 "
        "AND char_length(name_translit) BETWEEN 1 AND 255)",
    ),
}
FOREIGN_KEYS = (
    # Columns of 0010 and 0012, which came before account_holders (rule M-15).
    tenant_key("patient_sessions", "account_holder_id", "account_holders"),
    tenant_key("otp_challenges", "account_holder_id", "account_holders"),
    tenant_key("consent_records", "account_holder_id", "account_holders"),
    tenant_key("patients", "merged_into_id", "patients"),
)
INDEXES = {
    "ix_patients_tenant_name_dob": (
        "(tenant_id, record_group, lower(full_name), date_of_birth) WHERE deleted_at IS NULL"
    ),
    "ix_patients_phone_bidx": "(tenant_id, phone_bidx) WHERE phone_bidx IS NOT NULL",
    "ix_patients_match_dob": "(tenant_id, record_group, date_of_birth) WHERE deleted_at IS NULL",
    "ix_patients_match_phonetic": (
        "(tenant_id, record_group, name_phonetic) WHERE deleted_at IS NULL AND name_phonetic IS NOT NULL"
    ),
    "ix_patients_match_pincode": (
        "(tenant_id, record_group, pincode) WHERE deleted_at IS NULL AND pincode IS NOT NULL"
    ),
    "ix_patients_consent_review": "(tenant_id) WHERE consent_review_due_at IS NOT NULL",
}

HOLDERS = Backfill(
    name="telegram_account_holders",
    table="patients",
    key="id",
    statement="""
WITH holders AS (
    INSERT INTO account_holders (id, telegram_user_id, preferred_channel, record_group)
    SELECT p.id, p.telegram_user_id, 'telegram', p.record_group
      FROM patients p
     WHERE p.id = ANY(:keys) AND p.tenant_id = CAST(:tenant_id AS uuid)
       AND p.deleted_at IS NULL AND p.telegram_user_id IS NOT NULL
    ON CONFLICT DO NOTHING
    RETURNING id
), links AS (
    INSERT INTO family_links (id, account_holder_id, patient_id, relationship)
    SELECT id, id, id, 'self' FROM holders
    RETURNING 1
)
SELECT 1 FROM links""",
    remaining="""
SELECT count(*) FROM patients p
 WHERE p.tenant_id = CAST(:tenant_id AS uuid) AND p.deleted_at IS NULL AND p.telegram_user_id IS NOT NULL
   AND NOT EXISTS (
       SELECT 1 FROM account_holders h
        WHERE h.tenant_id = p.tenant_id AND h.record_group = p.record_group
          AND h.telegram_user_id = p.telegram_user_id
   )""",
)
COUNT_PATIENTS = text("""
SELECT count(*) AS patients, count(*) FILTER (WHERE telegram_user_id IS NULL) AS without_telegram
  FROM patients WHERE tenant_id = CAST(:tenant_id AS uuid) AND deleted_at IS NULL""")

# Every row counts, except those the backfill wrote and nobody changed since: they go with the tables.
IN_USE = dict.fromkeys(TABLES, "true") | {
    "account_holders": "version > 1 OR id NOT IN (SELECT id FROM patients)",
    "family_links": "version > 1 OR id <> patient_id OR account_holder_id <> patient_id",
}
# What Phase 1 has no place for. phone_ct is a copy of phone until 0027 drops phone.
BEYOND_PHASE_1 = """
date_of_birth IS NOT NULL OR sex IS NOT NULL OR preferred_locale IS NOT NULL OR pincode IS NOT NULL
OR merged_into_id IS NOT NULL OR consent_review_due_at IS NOT NULL OR his_match_status <> 'none'
OR abha_status <> 'none' OR record_group <> 'default' OR (phone_ct IS NOT NULL AND phone IS NULL)
OR consent_source NOT IN ('telegram', 'staff_verbal') OR registered_via NOT IN ('bot', 'staff')
OR (deleted_at IS NULL AND (phone IS NULL OR consent_at IS NULL))"""


def upgrade() -> None:
    where = target()
    bind = op.get_bind()
    # A run that stopped after this transaction finds the tables and goes on with the steps.
    if not has_column(bind, "patients", "phone_ct"):
        create_tables(
            where, (*DDL, *COUNTER_GUARD), TABLES, append_only=("identity_verifications", "merge_decisions")
        )
        op.execute(ADD_PATIENT_COLUMNS)
    tenants = tenant_ids(bind)
    left_for_the_job = 0
    with step_by_step(op.get_context(), where.schema, "upgrade", "0012", revision):
        steps = Steps(revision, "upgrade", where)
        steps.replace_checks(WIDER_CHECKS)
        steps.add_checks(NEW_CHECKS)
        steps.add_foreign_keys(FOREIGN_KEYS)
        for name, key in INDEXES.items():
            steps.build_index(name, "patients", key)
        for tenant_id in tenants:
            run_backfill(bind, HOLDERS, tenant_id=tenant_id, parameters={"tenant_id": tenant_id})
    for tenant_id in tenants:
        with as_tenant(bind, tenant_id):
            left_for_the_job += bind.execute(COUNT_PATIENTS, {"tenant_id": tenant_id}).one().without_telegram
    steps.report()
    report = {
        "report": "account_holders", "revision": revision, "schema": where.schema, "tenants": len(tenants),
        "patients_without_holder": left_for_the_job,
    }  # fmt: skip
    print(json.dumps(report), flush=True)


def downgrade() -> None:
    where = target()
    refuse_data_loss(revision, {**IN_USE, "patients": BEYOND_PHASE_1})
    with step_by_step(op.get_context(), where.schema, "downgrade", revision, "0012"):
        steps = Steps(revision, "downgrade", where)
        steps.replace_checks(PHASE1_CHECKS)
    steps.report()
    op.execute(f"SET LOCAL lock_timeout = '{LOCK_TIMEOUT}'")
    for key in FOREIGN_KEYS[:-1]:  # the last one goes with its column
        op.execute(f"ALTER TABLE {key.table} DROP CONSTRAINT IF EXISTS {key.name}")
    drop_tables(revision, TABLES, in_use={**IN_USE, "patients": BEYOND_PHASE_1})
    op.execute(DROP_PATIENT_COLUMNS)
    op.execute("DROP FUNCTION freeze_printed_counter_code()")
