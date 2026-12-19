"""Channels: accounts, templates, conversations, messages, opt-outs and work queues (data LLD 3.7,
4.1 rules M-11 to M-13, M-15; stories E03-S01, S02, S04, S06, E11-S11, E12-S01, S12).

Expand revision for release R1, run as clinic_migrator with search_path set to the tenant schema (env.py). It
only adds: seven tables, born final (rule M-11), and the function ensure_partitions().

messages is partitioned by month of created_at, in UTC. ensure_partitions() creates what is missing from this
month to three months ahead; this revision calls it once and the job partitions.maintain (backend LLD 8.5)
every day. There is no default partition: a row outside the created months fails loudly instead of landing
where a later partition could not take it over. Runtime roles reach the rows through messages only; a
partition grants them nothing, and carries the tenant policy too.

Two columns get their foreign key in 0024, which creates documents (rule M-15):
channel_accounts.dlt_evidence_document_id and messages.media_document_id.

Downgrade: drops the tables and the function while the tables are empty; -x allow_data_loss=0014 overrides it
(rule M-12).

Revision ID: 0014
Revises: 0013
Create Date: 2026-12-17
"""

from collections.abc import Sequence

from alembic import op

from newtables import Target, create_tables, drop_tables, target

revision: str = "0014"
down_revision: str | None = "0013"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None
PHASE = "expand"

TABLES = (
    "work_queues",
    "work_queue_members",
    "channel_accounts",
    "message_templates",
    "conversations",
    "messages",
    "channel_opt_outs",
)

DDL = (
    """
CREATE TABLE work_queues (
    id uuid NOT NULL DEFAULT gen_random_uuid(),
    tenant_id uuid NOT NULL DEFAULT current_tenant_id(),
    branch_id uuid,
    name text NOT NULL,
    kind text NOT NULL,
    sla_minutes smallint NOT NULL DEFAULT 30,
    hours_doc jsonb NOT NULL DEFAULT '{"schema_version": 1}',
    recording_retention_days smallint NOT NULL DEFAULT 90,
    recording_enabled boolean NOT NULL DEFAULT false,
    recording_notice_key text,
    priority smallint NOT NULL DEFAULT 3,
    required_skills text[] NOT NULL DEFAULT '{}',
    status text NOT NULL DEFAULT 'active',
    created_at timestamptz NOT NULL DEFAULT now(),
    updated_at timestamptz NOT NULL DEFAULT now(),
    created_by uuid,
    updated_by uuid,
    version integer NOT NULL DEFAULT 1,
    CONSTRAINT pk_work_queues PRIMARY KEY (id),
    CONSTRAINT uq_work_queues_tenant_id_id UNIQUE (tenant_id, id),
    CONSTRAINT uq_work_queues_name UNIQUE NULLS NOT DISTINCT (tenant_id, branch_id, name),
    CONSTRAINT ck_work_queues_kind CHECK (
        kind IN ('front_desk', 'contact_centre', 'billing', 'clinical_callback', 'his_exceptions',
        'compliance')
    ),
    CONSTRAINT ck_work_queues_status CHECK (status IN ('active', 'inactive')),
    CONSTRAINT ck_work_queues_priority CHECK (priority BETWEEN 1 AND 5),
    CONSTRAINT ck_work_queues_recording CHECK (NOT recording_enabled OR recording_notice_key IS NOT NULL),
    CONSTRAINT ck_work_queues_version CHECK (version >= 1),
    CONSTRAINT ck_work_queues_recording_retention_days CHECK (recording_retention_days BETWEEN 1 AND 3650),
    CONSTRAINT ck_work_queues_sla_minutes CHECK (sla_minutes >= 1),
    CONSTRAINT ck_work_queues_text CHECK (
        char_length(name) BETWEEN 1 AND 80 AND char_length(recording_notice_key) BETWEEN 1 AND 120
        AND octet_length(hours_doc::text) <= 65536
    ),
    CONSTRAINT fk_work_queues_branch_id FOREIGN KEY (tenant_id, branch_id)
        REFERENCES branches (tenant_id, id) ON DELETE RESTRICT,
    CONSTRAINT fk_work_queues_tenant_id FOREIGN KEY (tenant_id)
        REFERENCES organisations (tenant_id) ON DELETE RESTRICT
)""",
    """
CREATE TABLE work_queue_members (
    id uuid NOT NULL DEFAULT gen_random_uuid(),
    tenant_id uuid NOT NULL DEFAULT current_tenant_id(),
    work_queue_id uuid NOT NULL,
    staff_user_id uuid NOT NULL,
    skills text[] NOT NULL DEFAULT '{}',
    is_supervisor boolean NOT NULL DEFAULT false,
    status text NOT NULL DEFAULT 'active',
    created_at timestamptz NOT NULL DEFAULT now(),
    updated_at timestamptz NOT NULL DEFAULT now(),
    created_by uuid,
    updated_by uuid,
    version integer NOT NULL DEFAULT 1,
    CONSTRAINT pk_work_queue_members PRIMARY KEY (id),
    CONSTRAINT uq_work_queue_members_tenant_id_id UNIQUE (tenant_id, id),
    CONSTRAINT uq_work_queue_members_once UNIQUE (tenant_id, work_queue_id, staff_user_id),
    CONSTRAINT ck_work_queue_members_status CHECK (status IN ('active', 'inactive')),
    CONSTRAINT ck_work_queue_members_version CHECK (version >= 1),
    CONSTRAINT fk_work_queue_members_work_queue_id FOREIGN KEY (tenant_id, work_queue_id)
        REFERENCES work_queues (tenant_id, id) ON DELETE CASCADE,
    CONSTRAINT fk_work_queue_members_staff_user_id FOREIGN KEY (tenant_id, staff_user_id)
        REFERENCES staff_users (tenant_id, id) ON DELETE RESTRICT
)""",
    """
CREATE TABLE channel_accounts (
    id uuid NOT NULL DEFAULT gen_random_uuid(),
    tenant_id uuid NOT NULL DEFAULT current_tenant_id(),
    branch_id uuid,
    channel text NOT NULL,
    provider text NOT NULL,
    external_account_id text NOT NULL,
    display_number text,
    credentials_ct bytea,
    webhook_secret_ct bytea,
    flows_private_key_ct bytea,
    flows_previous_private_key_ct bytea,
    enc_key_version smallint,
    inr_billing_confirmed_at timestamptz,
    outbound_cli_declared_at timestamptz,
    quality_rating text,
    messaging_tier text,
    call_hours_doc jsonb,
    failover_number text,
    dlt_evidence_document_id uuid,
    outbound_enabled_at timestamptz,
    outbound_suspended_at timestamptz,
    outbound_suspended_reason text,
    status text NOT NULL DEFAULT 'setup',
    created_at timestamptz NOT NULL DEFAULT now(),
    updated_at timestamptz NOT NULL DEFAULT now(),
    created_by uuid,
    updated_by uuid,
    version integer NOT NULL DEFAULT 1,
    CONSTRAINT pk_channel_accounts PRIMARY KEY (id),
    CONSTRAINT uq_channel_accounts_tenant_id_id UNIQUE (tenant_id, id),
    CONSTRAINT uq_channel_accounts_external UNIQUE (tenant_id, channel, external_account_id),
    CONSTRAINT ck_channel_accounts_status CHECK (status IN ('setup', 'active', 'suspended', 'disabled')),
    CONSTRAINT ck_channel_accounts_voice_only CHECK (
        channel = 'voice' OR (call_hours_doc IS NULL AND failover_number IS NULL
        AND dlt_evidence_document_id IS NULL AND outbound_enabled_at IS NULL
        AND outbound_suspended_at IS NULL)
    ),
    CONSTRAINT ck_channel_accounts_outbound CHECK (
        outbound_enabled_at IS NULL OR (outbound_cli_declared_at IS NOT NULL
        AND dlt_evidence_document_id IS NOT NULL)
    ),
    CONSTRAINT ck_channel_accounts_flows CHECK (
        (flows_private_key_ct IS NULL AND flows_previous_private_key_ct IS NULL) OR channel = 'whatsapp'
    ),
    CONSTRAINT ck_channel_accounts_version CHECK (version >= 1),
    CONSTRAINT ck_channel_accounts_channel CHECK (
        channel IN ('whatsapp', 'telegram', 'sms', 'voice', 'email', 'webchat')
    ),
    CONSTRAINT ck_channel_accounts_active_secret CHECK (
        status <> 'active' OR channel IN ('email', 'webchat') OR credentials_ct IS NOT NULL
    ),
    CONSTRAINT ck_channel_accounts_key_version CHECK (
        enc_key_version >= 1 AND (enc_key_version IS NOT NULL OR (credentials_ct IS NULL
        AND webhook_secret_ct IS NULL AND flows_private_key_ct IS NULL
        AND flows_previous_private_key_ct IS NULL))
    ),
    CONSTRAINT ck_channel_accounts_text CHECK (
        provider ~ '^[a-z][a-z0-9_]{0,39}$' AND char_length(external_account_id) BETWEEN 1 AND 120
        AND char_length(display_number) BETWEEN 1 AND 20 AND char_length(quality_rating) BETWEEN 1 AND 40
        AND char_length(messaging_tier) BETWEEN 1 AND 40
        AND char_length(outbound_suspended_reason) BETWEEN 1 AND 60
        AND octet_length(call_hours_doc::text) <= 65536
    ),
    CONSTRAINT ck_channel_accounts_failover CHECK (failover_number ~ '^[+]91[0-9]{10}$'),
    CONSTRAINT fk_channel_accounts_branch_id FOREIGN KEY (tenant_id, branch_id)
        REFERENCES branches (tenant_id, id) ON DELETE RESTRICT,
    CONSTRAINT fk_channel_accounts_tenant_id FOREIGN KEY (tenant_id)
        REFERENCES organisations (tenant_id) ON DELETE RESTRICT
)""",
    """
CREATE TABLE message_templates (
    id uuid NOT NULL DEFAULT gen_random_uuid(),
    tenant_id uuid NOT NULL DEFAULT current_tenant_id(),
    channel_account_id uuid NOT NULL,
    name text NOT NULL,
    locale text NOT NULL,
    category text NOT NULL,
    body_text text NOT NULL,
    variables_doc jsonb NOT NULL DEFAULT '{"schema_version": 1}',
    provider_template_id text,
    approval_status text NOT NULL DEFAULT 'draft',
    rejected_reason text,
    last_synced_at timestamptz,
    created_at timestamptz NOT NULL DEFAULT now(),
    updated_at timestamptz NOT NULL DEFAULT now(),
    created_by uuid,
    updated_by uuid,
    version integer NOT NULL DEFAULT 1,
    CONSTRAINT pk_message_templates PRIMARY KEY (id),
    CONSTRAINT uq_message_templates_tenant_id_id UNIQUE (tenant_id, id),
    CONSTRAINT uq_message_templates_name UNIQUE (tenant_id, channel_account_id, name, locale),
    CONSTRAINT ck_message_templates_approval_status CHECK (
        approval_status IN ('draft', 'submitted', 'approved', 'rejected', 'paused', 'disabled')
    ),
    CONSTRAINT ck_message_templates_category CHECK (category IN ('utility', 'authentication', 'marketing')),
    CONSTRAINT ck_message_templates_version CHECK (version >= 1),
    CONSTRAINT ck_message_templates_text CHECK (
        char_length(name) BETWEEN 1 AND 512 AND char_length(locale) BETWEEN 2 AND 35
        AND char_length(body_text) BETWEEN 1 AND 4096
        AND char_length(provider_template_id) BETWEEN 1 AND 120
        AND char_length(rejected_reason) BETWEEN 1 AND 500 AND octet_length(variables_doc::text) <= 65536
    ),
    CONSTRAINT fk_message_templates_channel_account_id FOREIGN KEY (tenant_id, channel_account_id)
        REFERENCES channel_accounts (tenant_id, id) ON DELETE RESTRICT
)""",
    """
CREATE TABLE conversations (
    id uuid NOT NULL DEFAULT gen_random_uuid(),
    tenant_id uuid NOT NULL DEFAULT current_tenant_id(),
    channel_account_id uuid NOT NULL,
    channel text NOT NULL,
    external_thread_key_ct bytea,
    external_thread_key_bidx bytea,
    enc_key_version smallint,
    bidx_key_version smallint,
    account_holder_id uuid,
    patient_id uuid,
    branch_id uuid,
    status text NOT NULL DEFAULT 'open',
    ai_active boolean NOT NULL DEFAULT true,
    work_queue_id uuid,
    assigned_staff_user_id uuid,
    locale text,
    last_inbound_at timestamptz,
    last_outbound_at timestamptz,
    service_window_ends_at timestamptz,
    closed_at timestamptz,
    close_reason text,
    created_at timestamptz NOT NULL DEFAULT now(),
    updated_at timestamptz NOT NULL DEFAULT now(),
    created_by uuid,
    updated_by uuid,
    version integer NOT NULL DEFAULT 1,
    CONSTRAINT pk_conversations PRIMARY KEY (id),
    CONSTRAINT uq_conversations_tenant_id_id UNIQUE (tenant_id, id),
    CONSTRAINT ck_conversations_status CHECK (
        status IN ('open', 'waiting_patient', 'waiting_staff', 'handed_off', 'closed')
    ),
    CONSTRAINT ck_conversations_thread_key CHECK (
        (external_thread_key_ct IS NULL) = (external_thread_key_bidx IS NULL) AND (status = 'closed'
        OR external_thread_key_bidx IS NOT NULL)
    ),
    CONSTRAINT ck_conversations_version CHECK (version >= 1),
    CONSTRAINT ck_conversations_channel CHECK (
        channel IN ('whatsapp', 'telegram', 'sms', 'voice', 'email', 'webchat')
    ),
    CONSTRAINT ck_conversations_bidx CHECK (octet_length(external_thread_key_bidx) = 32),
    CONSTRAINT ck_conversations_key_versions CHECK (
        enc_key_version >= 1 AND bidx_key_version >= 1 AND (external_thread_key_ct IS NULL
        OR (enc_key_version IS NOT NULL AND bidx_key_version IS NOT NULL))
    ),
    CONSTRAINT ck_conversations_text CHECK (
        char_length(locale) BETWEEN 2 AND 35 AND char_length(close_reason) BETWEEN 1 AND 60
    ),
    CONSTRAINT fk_conversations_channel_account_id FOREIGN KEY (tenant_id, channel_account_id)
        REFERENCES channel_accounts (tenant_id, id) ON DELETE RESTRICT,
    CONSTRAINT fk_conversations_account_holder_id FOREIGN KEY (tenant_id, account_holder_id)
        REFERENCES account_holders (tenant_id, id) ON DELETE RESTRICT,
    CONSTRAINT fk_conversations_patient_id FOREIGN KEY (tenant_id, patient_id)
        REFERENCES patients (tenant_id, id) ON DELETE RESTRICT,
    CONSTRAINT fk_conversations_branch_id FOREIGN KEY (tenant_id, branch_id)
        REFERENCES branches (tenant_id, id) ON DELETE RESTRICT,
    CONSTRAINT fk_conversations_work_queue_id FOREIGN KEY (tenant_id, work_queue_id)
        REFERENCES work_queues (tenant_id, id) ON DELETE RESTRICT,
    CONSTRAINT fk_conversations_assigned_staff_user_id FOREIGN KEY (tenant_id, assigned_staff_user_id)
        REFERENCES staff_users (tenant_id, id) ON DELETE RESTRICT
)""",
    """
CREATE UNIQUE INDEX ux_conversations_open
    ON conversations (tenant_id, channel_account_id, external_thread_key_bidx)
    WHERE status <> 'closed'""",
    "CREATE INDEX ix_conversations_inbox ON conversations (tenant_id, status, last_inbound_at DESC)",
    "CREATE INDEX ix_conversations_holder ON conversations (tenant_id, account_holder_id, created_at DESC)",
    """
CREATE TABLE messages (
    id uuid NOT NULL DEFAULT gen_random_uuid(),
    tenant_id uuid NOT NULL DEFAULT current_tenant_id(),
    created_at timestamptz NOT NULL DEFAULT now(),
    updated_at timestamptz NOT NULL DEFAULT now(),
    version integer NOT NULL DEFAULT 1,
    conversation_id uuid NOT NULL,
    direction text NOT NULL,
    sender_kind text NOT NULL,
    sender_staff_user_id uuid,
    provider_message_id text,
    kind text NOT NULL,
    purpose text,
    template_id uuid,
    fallback_of_message_id uuid,
    body_ct bytea,
    media_document_id uuid,
    enc_key_version smallint,
    status text NOT NULL,
    error_code text,
    sent_at timestamptz,
    delivered_at timestamptz,
    read_at timestamptz,
    body_purge_after timestamptz NOT NULL,
    body_purged_at timestamptz,
    CONSTRAINT pk_messages PRIMARY KEY (id, created_at),
    CONSTRAINT uq_messages_tenant_id_id_created_at UNIQUE (tenant_id, id, created_at),
    CONSTRAINT ck_messages_direction CHECK (direction IN ('inbound', 'outbound')),
    CONSTRAINT ck_messages_sender_kind CHECK (sender_kind IN ('patient', 'agent', 'staff', 'system')),
    CONSTRAINT ck_messages_kind CHECK (
        kind IN ('text', 'template', 'interactive', 'media', 'location', 'system_note')
    ),
    CONSTRAINT ck_messages_status CHECK (
        status IN ('received', 'queued', 'sent', 'delivered', 'read', 'failed')
    ),
    CONSTRAINT ck_messages_staff_sender CHECK ((sender_kind = 'staff') = (sender_staff_user_id IS NOT NULL)),
    CONSTRAINT ck_messages_purpose CHECK (
        (direction = 'outbound') = (purpose IS NOT NULL) AND (purpose IS NULL
        OR purpose IN ('conversation', 'booking', 'reminder', 'queue_update', 'delay_alert',
        'waitlist_offer', 'survey', 'journey', 'document_delivery', 'payment', 'otp', 'complaint',
        'referral', 'estimate', 'insurance', 'notification', 'other'))
    ),
    CONSTRAINT ck_messages_fallback CHECK (
        fallback_of_message_id IS DISTINCT FROM id AND (fallback_of_message_id IS NULL
        OR direction = 'outbound')
    ),
    CONSTRAINT ck_messages_key_version CHECK (
        enc_key_version >= 1 AND (body_ct IS NULL OR enc_key_version IS NOT NULL)
    ),
    CONSTRAINT ck_messages_text CHECK (
        char_length(provider_message_id) BETWEEN 1 AND 255 AND char_length(error_code) BETWEEN 1 AND 60
    ),
    CONSTRAINT ck_messages_version CHECK (version >= 1),
    CONSTRAINT fk_messages_conversation_id FOREIGN KEY (tenant_id, conversation_id)
        REFERENCES conversations (tenant_id, id) ON DELETE RESTRICT,
    CONSTRAINT fk_messages_template_id FOREIGN KEY (tenant_id, template_id)
        REFERENCES message_templates (tenant_id, id) ON DELETE RESTRICT,
    CONSTRAINT fk_messages_sender_staff_user_id FOREIGN KEY (tenant_id, sender_staff_user_id)
        REFERENCES staff_users (tenant_id, id) ON DELETE RESTRICT
) PARTITION BY RANGE (created_at)""",
    """
CREATE INDEX ix_messages_provider_id ON messages (tenant_id, provider_message_id)
    WHERE provider_message_id IS NOT NULL""",
    "CREATE INDEX ix_messages_conversation ON messages (tenant_id, conversation_id, created_at)",
    "CREATE INDEX ix_messages_purge ON messages (body_purge_after) WHERE body_purged_at IS NULL",
    """
CREATE INDEX ix_messages_fallback ON messages (tenant_id, fallback_of_message_id)
    WHERE fallback_of_message_id IS NOT NULL""",
    """
CREATE TABLE channel_opt_outs (
    id uuid NOT NULL DEFAULT gen_random_uuid(),
    tenant_id uuid NOT NULL DEFAULT current_tenant_id(),
    account_holder_id uuid NOT NULL,
    channel text NOT NULL,
    source text NOT NULL,
    evidence_ref text,
    opted_out_at timestamptz NOT NULL DEFAULT now(),
    opted_in_at timestamptz,
    created_at timestamptz NOT NULL DEFAULT now(),
    updated_at timestamptz NOT NULL DEFAULT now(),
    created_by uuid,
    updated_by uuid,
    version integer NOT NULL DEFAULT 1,
    CONSTRAINT pk_channel_opt_outs PRIMARY KEY (id),
    CONSTRAINT uq_channel_opt_outs_tenant_id_id UNIQUE (tenant_id, id),
    CONSTRAINT ck_channel_opt_outs_channel CHECK (
        channel IN ('whatsapp', 'telegram', 'sms', 'voice', 'email')
        AND source IN ('stop_keyword', 'bot_blocked', 'unsubscribe_link', 'staff', 'provider')
    ),
    CONSTRAINT ck_channel_opt_outs_version CHECK (version >= 1),
    CONSTRAINT ck_channel_opt_outs_text CHECK (char_length(evidence_ref) BETWEEN 1 AND 255),
    CONSTRAINT fk_channel_opt_outs_account_holder_id FOREIGN KEY (tenant_id, account_holder_id)
        REFERENCES account_holders (tenant_id, id) ON DELETE RESTRICT
)""",
    """
CREATE UNIQUE INDEX ux_channel_opt_outs_active ON channel_opt_outs (tenant_id, account_holder_id, channel)
    WHERE opted_in_at IS NULL""",
)


def _create_partition_function(where: Target) -> None:
    """Definer rights: only the owner may create a partition, and the job runs as the maintenance role."""
    tenant = f"(tenant_id = (SELECT {where.schema}.current_tenant_id()))"
    op.execute(
        f"""
CREATE FUNCTION {where.schema}.ensure_partitions() RETURNS integer LANGUAGE plpgsql SECURITY DEFINER
SET search_path = {where.schema}, pg_temp SET lock_timeout = '3s' AS $$
DECLARE
    month timestamp;
    partition text;
    created integer := 0;
BEGIN
    -- One caller at a time. Reads and writes of messages go on.
    LOCK TABLE messages IN SHARE UPDATE EXCLUSIVE MODE;
    FOR ahead IN 0..3 LOOP
        month := date_trunc('month', now() AT TIME ZONE 'UTC') + make_interval(months => ahead);
        partition := 'messages_' || to_char(month, '"y"YYYY"m"MM');
        CONTINUE WHEN to_regclass(quote_ident(partition)) IS NOT NULL;
        EXECUTE format(
            'CREATE TABLE %I PARTITION OF messages FOR VALUES FROM (%L) TO (%L)',
            partition, month AT TIME ZONE 'UTC', (month + interval '1 month') AT TIME ZONE 'UTC'
        );
        EXECUTE format('ALTER TABLE %I ENABLE ROW LEVEL SECURITY', partition);
        EXECUTE format('ALTER TABLE %I FORCE ROW LEVEL SECURITY', partition);
        EXECUTE format(
            'CREATE POLICY tenant_isolation ON %I AS PERMISSIVE FOR ALL TO {where.policy_roles} '
            'USING {tenant} WITH CHECK {tenant}', partition
        );
        EXECUTE format('REVOKE ALL ON %I FROM {where.writers}', partition);
        created := created + 1;
    END LOOP;
    RETURN created;
END $$"""
    )
    op.execute(f"REVOKE ALL ON FUNCTION {where.schema}.ensure_partitions() FROM PUBLIC")
    op.execute(
        f"GRANT EXECUTE ON FUNCTION {where.schema}.ensure_partitions() TO {where.roles.maintenance_role}"
    )


def upgrade() -> None:
    where = target()
    create_tables(where, DDL, TABLES)
    _create_partition_function(where)
    op.execute("SELECT ensure_partitions()")


def downgrade() -> None:
    target()
    drop_tables(revision, TABLES)  # the partitions go with messages
    op.execute("DROP FUNCTION ensure_partitions()")
