"""Assistant: agent runs, paused turns, AI usage, prediction models and reply drafts (data LLD 3.8, 4.1 rules
M-11 to M-13; epics P6, E09, E10, E13, E14).

Expand revision for release R1, run as clinic_migrator with search_path set to the tenant schema (env.py). It
only adds five tables, born final (rule M-11). ai_usage is append-only (template T5): the bill rests on it.

The LangGraph checkpoint tables of the agent_state schema are not here: they come in a later revision, with
the package itself. They hold the state a paused turn continues from; agent_interrupts what staff decide.

Downgrade: drops the tables while they are empty; -x allow_data_loss=0019 overrides it (rule M-12).

Revision ID: 0019
Revises: 0018
Create Date: 2026-12-17
"""

from collections.abc import Sequence

from newtables import create_tables, drop_tables, target

revision: str = "0019"
down_revision: str | None = "0018"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None
PHASE = "expand"

TABLES = ("agent_runs", "agent_interrupts", "ai_usage", "prediction_models", "reply_drafts")
TABLE_DDL = (
    """
CREATE TABLE agent_runs (
    id uuid NOT NULL DEFAULT gen_random_uuid(),
    tenant_id uuid NOT NULL DEFAULT current_tenant_id(),
    conversation_id uuid,
    call_id uuid,
    input_message_id uuid,
    thread_id text NOT NULL,
    graph_name text NOT NULL,
    prompt_version_id uuid,
    model text NOT NULL,
    status text NOT NULL DEFAULT 'running',
    guard_outcome text,
    started_at timestamptz NOT NULL DEFAULT now(),
    finished_at timestamptz,
    tokens_in integer NOT NULL DEFAULT 0,
    tokens_out integer NOT NULL DEFAULT 0,
    cost_paise bigint NOT NULL DEFAULT 0,
    latency_ms integer,
    langfuse_trace_id text,
    error_code text,
    created_at timestamptz NOT NULL DEFAULT now(),
    updated_at timestamptz NOT NULL DEFAULT now(),
    created_by uuid,
    updated_by uuid,
    version integer NOT NULL DEFAULT 1,
    CONSTRAINT pk_agent_runs PRIMARY KEY (id),
    CONSTRAINT uq_agent_runs_tenant_id_id UNIQUE (tenant_id, id),
    CONSTRAINT ck_agent_runs_graph_name CHECK (graph_name IN ('supervisor', 'booking', 'knowledge',
        'family_identity', 'payments_estimates', 'care_followup', 'handoff')),
    CONSTRAINT ck_agent_runs_status CHECK (status IN ('running', 'completed', 'interrupted', 'failed',
        'guard_blocked')),
    CONSTRAINT ck_agent_runs_numbers CHECK (tokens_in >= 0 AND tokens_out >= 0 AND cost_paise >= 0 AND
        latency_ms >= 0),
    CONSTRAINT ck_agent_runs_version CHECK (version >= 1),
    CONSTRAINT ck_agent_runs_text CHECK (char_length(thread_id) BETWEEN 1 AND 200 AND char_length(model)
        BETWEEN 1 AND 100 AND char_length(guard_outcome) BETWEEN 1 AND 100 AND
        char_length(langfuse_trace_id) BETWEEN 1 AND 100 AND char_length(error_code) BETWEEN 1 AND 100),
    CONSTRAINT fk_agent_runs_conversation_id FOREIGN KEY (tenant_id, conversation_id) REFERENCES
        conversations (tenant_id, id) ON DELETE RESTRICT,
    CONSTRAINT fk_agent_runs_call_id FOREIGN KEY (tenant_id, call_id) REFERENCES calls (tenant_id, id) ON
        DELETE RESTRICT
)""",
    "CREATE UNIQUE INDEX ux_agent_runs_input_message ON agent_runs (tenant_id, input_message_id) WHERE "
    "input_message_id IS NOT NULL",
    "CREATE INDEX ix_agent_runs_conversation ON agent_runs (tenant_id, conversation_id, started_at)",
    "CREATE INDEX ix_agent_runs_started ON agent_runs (tenant_id, started_at)",
    """
CREATE TABLE agent_interrupts (
    id uuid NOT NULL DEFAULT gen_random_uuid(),
    tenant_id uuid NOT NULL DEFAULT current_tenant_id(),
    agent_run_id uuid NOT NULL,
    thread_id text NOT NULL,
    kind text NOT NULL,
    exception_code text,
    status text NOT NULL DEFAULT 'pending',
    decision_code text,
    payload_ct bytea,
    enc_key_version smallint,
    expires_at timestamptz NOT NULL,
    resolved_by uuid,
    resolved_at timestamptz,
    created_at timestamptz NOT NULL DEFAULT now(),
    updated_at timestamptz NOT NULL DEFAULT now(),
    created_by uuid,
    updated_by uuid,
    version integer NOT NULL DEFAULT 1,
    CONSTRAINT pk_agent_interrupts PRIMARY KEY (id),
    CONSTRAINT uq_agent_interrupts_tenant_id_id UNIQUE (tenant_id, id),
    CONSTRAINT ck_agent_interrupts_exception CHECK (kind <> 'staff_approval' OR exception_code IS NOT NULL),
    CONSTRAINT ck_agent_interrupts_enc_key_version CHECK (enc_key_version >= 1 AND (enc_key_version IS NULL)
        = (payload_ct IS NULL)),
    CONSTRAINT ck_agent_interrupts_kind CHECK (kind IN ('identity_check', 'staff_approval')),
    CONSTRAINT ck_agent_interrupts_exception_code CHECK (exception_code ~ '^[a-z0-9_]{1,40}$'),
    CONSTRAINT ck_agent_interrupts_status CHECK (status IN ('pending', 'approved', 'rejected', 'expired',
        'resumed')),
    CONSTRAINT ck_agent_interrupts_version CHECK (version >= 1),
    CONSTRAINT ck_agent_interrupts_text CHECK (char_length(thread_id) BETWEEN 1 AND 200 AND
        char_length(decision_code) BETWEEN 1 AND 100),
    CONSTRAINT fk_agent_interrupts_agent_run_id FOREIGN KEY (tenant_id, agent_run_id) REFERENCES agent_runs
        (tenant_id, id) ON DELETE RESTRICT,
    CONSTRAINT fk_agent_interrupts_resolved_by FOREIGN KEY (tenant_id, resolved_by) REFERENCES staff_users
        (tenant_id, id) ON DELETE RESTRICT
)""",
    "CREATE UNIQUE INDEX ux_agent_interrupts_run_kind ON agent_interrupts (tenant_id, agent_run_id, kind)",
    "CREATE INDEX ix_agent_interrupts_pending ON agent_interrupts (tenant_id, kind, expires_at) WHERE "
    "status = 'pending'",
    """
CREATE TABLE ai_usage (
    id uuid NOT NULL DEFAULT gen_random_uuid(),
    tenant_id uuid NOT NULL DEFAULT current_tenant_id(),
    agent_run_id uuid,
    purpose text NOT NULL,
    provider text NOT NULL DEFAULT 'vertex_ai',
    model text NOT NULL,
    region text NOT NULL DEFAULT 'asia-south1',
    tokens_in integer NOT NULL DEFAULT 0,
    tokens_out integer NOT NULL DEFAULT 0,
    audio_seconds integer,
    cost_paise bigint NOT NULL DEFAULT 0,
    price_table_version text NOT NULL,
    list_cost_usd_micros bigint,
    status text NOT NULL DEFAULT 'ok',
    latency_ms integer,
    thread_id text,
    created_at timestamptz NOT NULL DEFAULT now(),
    CONSTRAINT pk_ai_usage PRIMARY KEY (id),
    CONSTRAINT uq_ai_usage_tenant_id_id UNIQUE (tenant_id, id),
    CONSTRAINT ck_ai_usage_purpose CHECK (purpose IN ('chat', 'voice', 'summary', 'embedding',
        'translation', 'classification', 'document_read', 'dictation')),
    CONSTRAINT ck_ai_usage_status CHECK (status IN ('ok', 'failed_billed', 'failed_unbilled')),
    CONSTRAINT ck_ai_usage_numbers CHECK (tokens_in >= 0 AND tokens_out >= 0 AND audio_seconds >= 0 AND
        cost_paise >= 0 AND list_cost_usd_micros >= 0 AND latency_ms >= 0),
    CONSTRAINT ck_ai_usage_text CHECK (char_length(provider) BETWEEN 1 AND 40 AND char_length(model) BETWEEN
        1 AND 100 AND char_length(region) BETWEEN 1 AND 40 AND char_length(price_table_version) BETWEEN 1
        AND 40 AND char_length(thread_id) BETWEEN 1 AND 200),
    CONSTRAINT fk_ai_usage_agent_run_id FOREIGN KEY (tenant_id, agent_run_id) REFERENCES agent_runs
        (tenant_id, id) ON DELETE RESTRICT
)""",
    "CREATE INDEX ix_ai_usage_created ON ai_usage (tenant_id, created_at)",
    "CREATE INDEX ix_ai_usage_thread ON ai_usage (tenant_id, thread_id, created_at) WHERE thread_id IS NOT "
    "NULL",
    """
CREATE TABLE prediction_models (
    id uuid NOT NULL DEFAULT gen_random_uuid(),
    tenant_id uuid NOT NULL DEFAULT current_tenant_id(),
    kind text NOT NULL,
    model_version text NOT NULL,
    trained_at timestamptz NOT NULL,
    training_rows integer NOT NULL,
    training_window_doc jsonb NOT NULL DEFAULT '{}',
    metrics_doc jsonb NOT NULL DEFAULT '{}',
    artifact_object_key text NOT NULL,
    status text NOT NULL DEFAULT 'candidate',
    approved_by uuid,
    activated_at timestamptz,
    created_at timestamptz NOT NULL DEFAULT now(),
    updated_at timestamptz NOT NULL DEFAULT now(),
    created_by uuid,
    updated_by uuid,
    version integer NOT NULL DEFAULT 1,
    CONSTRAINT pk_prediction_models PRIMARY KEY (id),
    CONSTRAINT uq_prediction_models_tenant_id_id UNIQUE (tenant_id, id),
    CONSTRAINT uq_prediction_models_version UNIQUE (tenant_id, kind, model_version),
    CONSTRAINT ck_prediction_models_active CHECK (status <> 'active' OR approved_by IS NOT NULL),
    CONSTRAINT ck_prediction_models_kind CHECK (kind IN ('no_show_risk', 'duplicate_matcher', 'opd_eta')),
    CONSTRAINT ck_prediction_models_training_window_doc CHECK (octet_length(training_window_doc::text) <=
        65536),
    CONSTRAINT ck_prediction_models_metrics_doc CHECK (octet_length(metrics_doc::text) <= 65536),
    CONSTRAINT ck_prediction_models_status CHECK (status IN ('candidate', 'active', 'retired', 'rejected')),
    CONSTRAINT ck_prediction_models_training_rows CHECK (training_rows >= 0),
    CONSTRAINT ck_prediction_models_version CHECK (version >= 1),
    CONSTRAINT ck_prediction_models_text CHECK (char_length(model_version) BETWEEN 1 AND 100 AND
        char_length(artifact_object_key) BETWEEN 1 AND 1024),
    CONSTRAINT fk_prediction_models_approved_by FOREIGN KEY (tenant_id, approved_by) REFERENCES staff_users
        (tenant_id, id) ON DELETE RESTRICT
)""",
    "CREATE UNIQUE INDEX ux_prediction_models_active ON prediction_models (tenant_id, kind) WHERE status = "
    "'active'",
    """
CREATE TABLE reply_drafts (
    id uuid NOT NULL DEFAULT gen_random_uuid(),
    tenant_id uuid NOT NULL DEFAULT current_tenant_id(),
    conversation_id uuid NOT NULL,
    agent_run_id uuid,
    draft_ct bytea NOT NULL,
    enc_key_version smallint NOT NULL,
    status text NOT NULL DEFAULT 'suggested',
    decided_by uuid,
    decided_at timestamptz,
    sent_message_id uuid,
    edit_distance integer,
    created_at timestamptz NOT NULL DEFAULT now(),
    updated_at timestamptz NOT NULL DEFAULT now(),
    created_by uuid,
    updated_by uuid,
    version integer NOT NULL DEFAULT 1,
    CONSTRAINT pk_reply_drafts PRIMARY KEY (id),
    CONSTRAINT uq_reply_drafts_tenant_id_id UNIQUE (tenant_id, id),
    CONSTRAINT ck_reply_drafts_edit_distance CHECK (edit_distance IS NULL OR edit_distance >= 0),
    CONSTRAINT ck_reply_drafts_sent CHECK (status NOT IN ('sent', 'edited_and_sent') OR (decided_by IS NOT
        NULL AND sent_message_id IS NOT NULL)),
    CONSTRAINT ck_reply_drafts_status CHECK (status IN ('suggested', 'sent', 'edited_and_sent', 'discarded',
        'expired')),
    CONSTRAINT ck_reply_drafts_enc_key_version CHECK (enc_key_version >= 1),
    CONSTRAINT ck_reply_drafts_version CHECK (version >= 1),
    CONSTRAINT fk_reply_drafts_conversation_id FOREIGN KEY (tenant_id, conversation_id) REFERENCES
        conversations (tenant_id, id) ON DELETE RESTRICT,
    CONSTRAINT fk_reply_drafts_agent_run_id FOREIGN KEY (tenant_id, agent_run_id) REFERENCES agent_runs
        (tenant_id, id) ON DELETE RESTRICT,
    CONSTRAINT fk_reply_drafts_decided_by FOREIGN KEY (tenant_id, decided_by) REFERENCES staff_users
        (tenant_id, id) ON DELETE RESTRICT
)""",
    "CREATE INDEX ix_reply_drafts_conversation ON reply_drafts (tenant_id, conversation_id, created_at)",
)


def upgrade() -> None:
    create_tables(target(), TABLE_DDL, TABLES, append_only=("ai_usage",))


def downgrade() -> None:
    target()
    drop_tables(revision, TABLES)
