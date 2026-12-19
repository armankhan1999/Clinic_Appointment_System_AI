"""Voice and contact centre: calls, transfers, callbacks, caller-ID flags and AI summaries (data LLD 3.7,
4.1 rules M-11 to M-13; stories E11-S01, S08, E12-S02 to S04, E13-S10, E17-S09).

Expand revision for release R1, run as clinic_migrator with search_path set to the tenant schema (env.py). It
only adds five tables, born final (rule M-11). outbound_cli_flags is append-only (template T5): it is the
evidence behind a suspended caller ID. A call may come from a callback and a callback from a call, so calls
gets its key to callbacks once both exist.

Downgrade: drops the tables while they are empty; -x allow_data_loss=0015 overrides it (rule M-12).

Revision ID: 0015
Revises: 0014
Create Date: 2026-12-17
"""

from collections.abc import Sequence

from newtables import create_tables, drop_tables, target

revision: str = "0015"
down_revision: str | None = "0014"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None
PHASE = "expand"

TABLES = (
    "calls",
    "outbound_cli_flags",
    "call_transfers",
    "callbacks",
    "interaction_summaries",
)

DDL = (
    """
CREATE TABLE calls (
    id uuid NOT NULL DEFAULT gen_random_uuid(),
    tenant_id uuid NOT NULL DEFAULT current_tenant_id(),
    conversation_id uuid,
    account_holder_id uuid,
    branch_id uuid,
    direction text NOT NULL,
    did_number text NOT NULL,
    remote_number_ct bytea,
    remote_number_bidx bytea,
    remote_number_last4 text,
    bidx_key_version smallint,
    provider text NOT NULL,
    provider_call_id text NOT NULL,
    livekit_room text,
    started_at timestamptz NOT NULL,
    answered_at timestamptz,
    ended_at timestamptz,
    duration_seconds integer,
    outcome text,
    failure_class text,
    disposition text,
    handled_by_staff_user_id uuid,
    callback_id uuid,
    recording_notice_played_at timestamptz,
    recording_object_key text,
    recording_purge_after timestamptz,
    transcript_ct bytea,
    enc_key_version smallint,
    created_at timestamptz NOT NULL DEFAULT now(),
    updated_at timestamptz NOT NULL DEFAULT now(),
    created_by uuid,
    updated_by uuid,
    version integer NOT NULL DEFAULT 1,
    CONSTRAINT pk_calls PRIMARY KEY (id),
    CONSTRAINT uq_calls_tenant_id_id UNIQUE (tenant_id, id),
    CONSTRAINT uq_calls_provider UNIQUE (tenant_id, provider, provider_call_id),
    CONSTRAINT ck_calls_direction CHECK (direction IN ('inbound', 'outbound')),
    CONSTRAINT ck_calls_outcome CHECK (
        outcome IN ('resolved_by_ai', 'transferred', 'callback_requested', 'abandoned', 'failed')
    ),
    CONSTRAINT ck_calls_recording CHECK (
        recording_object_key IS NULL OR recording_notice_played_at IS NOT NULL
    ),
    CONSTRAINT ck_calls_remote CHECK (
        (remote_number_ct IS NULL) = (remote_number_bidx IS NULL)
        AND (remote_number_ct IS NULL) = (remote_number_last4 IS NULL)
    ),
    CONSTRAINT ck_calls_failure CHECK (
        (outcome IS NOT DISTINCT FROM 'failed') = (failure_class IS NOT NULL)
    ),
    CONSTRAINT ck_calls_failure_class CHECK (
        failure_class IS NULL
        OR failure_class IN ('telephony', 'stt', 'tts', 'llm', 'tool_error', 'silence_timeout',
        'room_closed', 'breaker_open', 'other')
    ),
    CONSTRAINT ck_calls_version CHECK (version >= 1),
    CONSTRAINT ck_calls_bidx CHECK (
        octet_length(remote_number_bidx) = 32 AND remote_number_last4 ~ '^[0-9]{1,4}$'
    ),
    CONSTRAINT ck_calls_key_versions CHECK (
        enc_key_version >= 1 AND bidx_key_version >= 1 AND (enc_key_version IS NOT NULL
        OR (remote_number_ct IS NULL AND transcript_ct IS NULL)) AND (bidx_key_version IS NOT NULL
        OR remote_number_bidx IS NULL)
    ),
    CONSTRAINT ck_calls_duration_seconds CHECK (duration_seconds >= 0),
    CONSTRAINT ck_calls_text CHECK (
        provider ~ '^[a-z][a-z0-9_]{0,39}$' AND char_length(did_number) BETWEEN 3 AND 20
        AND char_length(provider_call_id) BETWEEN 1 AND 120 AND char_length(livekit_room) BETWEEN 1 AND 120
        AND char_length(disposition) BETWEEN 1 AND 60
        AND char_length(recording_object_key) BETWEEN 1 AND 1024
    ),
    CONSTRAINT fk_calls_conversation_id FOREIGN KEY (tenant_id, conversation_id)
        REFERENCES conversations (tenant_id, id) ON DELETE RESTRICT,
    CONSTRAINT fk_calls_account_holder_id FOREIGN KEY (tenant_id, account_holder_id)
        REFERENCES account_holders (tenant_id, id) ON DELETE RESTRICT,
    CONSTRAINT fk_calls_branch_id FOREIGN KEY (tenant_id, branch_id)
        REFERENCES branches (tenant_id, id) ON DELETE RESTRICT,
    CONSTRAINT fk_calls_handled_by_staff_user_id FOREIGN KEY (tenant_id, handled_by_staff_user_id)
        REFERENCES staff_users (tenant_id, id) ON DELETE RESTRICT
)""",
    "CREATE INDEX ix_calls_callback ON calls (tenant_id, callback_id) WHERE callback_id IS NOT NULL",
    "CREATE INDEX ix_calls_started ON calls (tenant_id, started_at DESC)",
    """
CREATE TABLE outbound_cli_flags (
    id uuid NOT NULL DEFAULT gen_random_uuid(),
    tenant_id uuid NOT NULL DEFAULT current_tenant_id(),
    channel_account_id uuid NOT NULL,
    source text NOT NULL,
    noted_at timestamptz NOT NULL,
    entered_by uuid,
    call_id uuid,
    external_ref text,
    notes text,
    created_at timestamptz NOT NULL DEFAULT now(),
    CONSTRAINT pk_outbound_cli_flags PRIMARY KEY (id),
    CONSTRAINT uq_outbound_cli_flags_tenant_id_id UNIQUE (tenant_id, id),
    CONSTRAINT ck_outbound_cli_flags_source CHECK (
        source IN ('operator_notice', 'dlt_complaint', 'recipient_opt_out', 'recipient_rejected')
        AND (source NOT IN ('operator_notice', 'dlt_complaint') OR entered_by IS NOT NULL)
    ),
    CONSTRAINT ck_outbound_cli_flags_text CHECK (
        char_length(external_ref) BETWEEN 1 AND 120 AND char_length(notes) BETWEEN 1 AND 500
    ),
    CONSTRAINT fk_outbound_cli_flags_channel_account_id FOREIGN KEY (tenant_id, channel_account_id)
        REFERENCES channel_accounts (tenant_id, id) ON DELETE RESTRICT,
    CONSTRAINT fk_outbound_cli_flags_entered_by FOREIGN KEY (tenant_id, entered_by)
        REFERENCES staff_users (tenant_id, id) ON DELETE RESTRICT,
    CONSTRAINT fk_outbound_cli_flags_call_id FOREIGN KEY (tenant_id, call_id)
        REFERENCES calls (tenant_id, id) ON DELETE RESTRICT
)""",
    """
CREATE INDEX ix_outbound_cli_flags_window
    ON outbound_cli_flags (tenant_id, channel_account_id, noted_at DESC)""",
    """
CREATE TABLE call_transfers (
    id uuid NOT NULL DEFAULT gen_random_uuid(),
    tenant_id uuid NOT NULL DEFAULT current_tenant_id(),
    call_id uuid NOT NULL,
    work_queue_id uuid NOT NULL,
    offered_at timestamptz NOT NULL DEFAULT now(),
    accepted_by uuid,
    accepted_at timestamptz,
    leg text,
    ended_at timestamptz,
    outcome text,
    created_at timestamptz NOT NULL DEFAULT now(),
    updated_at timestamptz NOT NULL DEFAULT now(),
    created_by uuid,
    updated_by uuid,
    version integer NOT NULL DEFAULT 1,
    CONSTRAINT pk_call_transfers PRIMARY KEY (id),
    CONSTRAINT uq_call_transfers_tenant_id_id UNIQUE (tenant_id, id),
    CONSTRAINT ck_call_transfers_leg CHECK (leg IN ('webrtc', 'desk_phone')),
    CONSTRAINT ck_call_transfers_outcome CHECK (outcome IN ('accepted', 'missed', 'declined', 'failed')),
    CONSTRAINT ck_call_transfers_version CHECK (version >= 1),
    CONSTRAINT fk_call_transfers_call_id FOREIGN KEY (tenant_id, call_id)
        REFERENCES calls (tenant_id, id) ON DELETE RESTRICT,
    CONSTRAINT fk_call_transfers_work_queue_id FOREIGN KEY (tenant_id, work_queue_id)
        REFERENCES work_queues (tenant_id, id) ON DELETE RESTRICT,
    CONSTRAINT fk_call_transfers_accepted_by FOREIGN KEY (tenant_id, accepted_by)
        REFERENCES staff_users (tenant_id, id) ON DELETE RESTRICT
)""",
    """
CREATE TABLE callbacks (
    id uuid NOT NULL DEFAULT gen_random_uuid(),
    tenant_id uuid NOT NULL DEFAULT current_tenant_id(),
    account_holder_id uuid,
    remote_number_ct bytea,
    remote_number_bidx bytea,
    remote_number_last4 text,
    enc_key_version smallint,
    bidx_key_version smallint,
    patient_id uuid,
    branch_id uuid,
    work_queue_id uuid NOT NULL,
    reason_code text NOT NULL,
    requested_via text NOT NULL,
    window_start timestamptz,
    window_end timestamptz,
    first_call_at timestamptz,
    call_count smallint NOT NULL DEFAULT 1,
    due_at timestamptz NOT NULL,
    status text NOT NULL DEFAULT 'open',
    attempts smallint NOT NULL DEFAULT 0,
    last_attempt_at timestamptz,
    completed_by uuid,
    call_id uuid,
    created_at timestamptz NOT NULL DEFAULT now(),
    updated_at timestamptz NOT NULL DEFAULT now(),
    created_by uuid,
    updated_by uuid,
    version integer NOT NULL DEFAULT 1,
    CONSTRAINT pk_callbacks PRIMARY KEY (id),
    CONSTRAINT uq_callbacks_tenant_id_id UNIQUE (tenant_id, id),
    CONSTRAINT ck_callbacks_requested_via CHECK (requested_via IN ('voice', 'whatsapp', 'web', 'staff')),
    CONSTRAINT ck_callbacks_status CHECK (
        status IN ('open', 'attempted', 'completed', 'cancelled', 'failed', 'unreachable')
    ),
    CONSTRAINT ck_callbacks_contact CHECK (
        account_holder_id IS NOT NULL OR remote_number_bidx IS NOT NULL
        OR status IN ('completed', 'cancelled', 'failed', 'unreachable')
    ),
    CONSTRAINT ck_callbacks_number CHECK (
        (remote_number_ct IS NULL) = (remote_number_bidx IS NULL)
        AND (remote_number_ct IS NULL) = (remote_number_last4 IS NULL)
    ),
    CONSTRAINT ck_callbacks_count CHECK (call_count >= 1 AND attempts >= 0),
    CONSTRAINT ck_callbacks_version CHECK (version >= 1),
    CONSTRAINT ck_callbacks_bidx CHECK (
        octet_length(remote_number_bidx) = 32 AND remote_number_last4 ~ '^[0-9]{1,4}$'
    ),
    CONSTRAINT ck_callbacks_key_versions CHECK (
        enc_key_version >= 1 AND bidx_key_version >= 1 AND (remote_number_ct IS NULL
        OR (enc_key_version IS NOT NULL AND bidx_key_version IS NOT NULL))
    ),
    CONSTRAINT ck_callbacks_text CHECK (reason_code ~ '^[a-z][a-z0-9_]{0,59}$'),
    CONSTRAINT ck_callbacks_window CHECK (
        (window_start IS NULL) = (window_end IS NULL) AND window_end > window_start
    ),
    CONSTRAINT fk_callbacks_account_holder_id FOREIGN KEY (tenant_id, account_holder_id)
        REFERENCES account_holders (tenant_id, id) ON DELETE RESTRICT,
    CONSTRAINT fk_callbacks_patient_id FOREIGN KEY (tenant_id, patient_id)
        REFERENCES patients (tenant_id, id) ON DELETE RESTRICT,
    CONSTRAINT fk_callbacks_work_queue_id FOREIGN KEY (tenant_id, work_queue_id)
        REFERENCES work_queues (tenant_id, id) ON DELETE RESTRICT,
    CONSTRAINT fk_callbacks_call_id FOREIGN KEY (tenant_id, call_id)
        REFERENCES calls (tenant_id, id) ON DELETE RESTRICT,
    CONSTRAINT fk_callbacks_branch_id FOREIGN KEY (tenant_id, branch_id)
        REFERENCES branches (tenant_id, id) ON DELETE RESTRICT
)""",
    """
CREATE INDEX ix_callbacks_open ON callbacks (tenant_id, work_queue_id, due_at)
    WHERE status IN ('open', 'attempted')""",
    """
CREATE UNIQUE INDEX ux_callbacks_open_caller ON callbacks (tenant_id, work_queue_id, remote_number_bidx)
    WHERE status IN ('open', 'attempted') AND remote_number_bidx IS NOT NULL""",
    """
CREATE TABLE interaction_summaries (
    id uuid NOT NULL DEFAULT gen_random_uuid(),
    tenant_id uuid NOT NULL DEFAULT current_tenant_id(),
    conversation_id uuid,
    call_id uuid,
    kind text NOT NULL,
    summary_ct bytea NOT NULL,
    enc_key_version smallint NOT NULL,
    model text NOT NULL,
    prompt_version_id uuid,
    intent_tags text[] NOT NULL DEFAULT '{}',
    quality_score smallint,
    reviewed_by uuid,
    reviewed_at timestamptz,
    status text NOT NULL DEFAULT 'draft',
    created_at timestamptz NOT NULL DEFAULT now(),
    updated_at timestamptz NOT NULL DEFAULT now(),
    created_by uuid,
    updated_by uuid,
    version integer NOT NULL DEFAULT 1,
    CONSTRAINT pk_interaction_summaries PRIMARY KEY (id),
    CONSTRAINT uq_interaction_summaries_tenant_id_id UNIQUE (tenant_id, id),
    CONSTRAINT ck_interaction_summaries_kind CHECK (kind IN ('handoff', 'call', 'conversation_close')),
    CONSTRAINT ck_interaction_summaries_subject CHECK (conversation_id IS NOT NULL OR call_id IS NOT NULL),
    CONSTRAINT ck_interaction_summaries_review CHECK (
        status NOT IN ('confirmed', 'corrected') OR (reviewed_by IS NOT NULL AND reviewed_at IS NOT NULL)
    ),
    CONSTRAINT ck_interaction_summaries_version CHECK (version >= 1),
    CONSTRAINT ck_interaction_summaries_status CHECK (
        status IN ('draft', 'needs_manual_summary', 'confirmed', 'corrected', 'discarded')
    ),
    CONSTRAINT ck_interaction_summaries_quality_score CHECK (quality_score BETWEEN 0 AND 100),
    CONSTRAINT ck_interaction_summaries_key_version CHECK (enc_key_version >= 1),
    CONSTRAINT ck_interaction_summaries_text CHECK (char_length(model) BETWEEN 1 AND 100),
    CONSTRAINT fk_interaction_summaries_conversation_id FOREIGN KEY (tenant_id, conversation_id)
        REFERENCES conversations (tenant_id, id) ON DELETE RESTRICT,
    CONSTRAINT fk_interaction_summaries_call_id FOREIGN KEY (tenant_id, call_id)
        REFERENCES calls (tenant_id, id) ON DELETE RESTRICT
)""",
    """
CREATE INDEX ix_interaction_summaries_call ON interaction_summaries (tenant_id, call_id)
    WHERE call_id IS NOT NULL""",
    "ALTER TABLE calls ADD CONSTRAINT fk_calls_callback_id FOREIGN KEY (tenant_id, callback_id) "
    "REFERENCES callbacks (tenant_id, id) ON DELETE RESTRICT",
)


def upgrade() -> None:
    create_tables(target(), DDL, TABLES, append_only=("outbound_cli_flags",))


def downgrade() -> None:
    target()
    drop_tables(revision, TABLES)
