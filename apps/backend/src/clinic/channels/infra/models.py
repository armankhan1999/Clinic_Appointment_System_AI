"""Tables of the channels context (data LLD 3.7); notifications, handoff_tickets and emergency_alerts are in
clinic.db.models (Phase 1)."""

import uuid
from datetime import datetime
from typing import Any

from sqlalchemy import (
    Boolean,
    CheckConstraint,
    FetchedValue,
    ForeignKeyConstraint,
    Index,
    Integer,
    SmallInteger,
    UniqueConstraint,
    func,
    text,
)
from sqlalchemy.orm import Mapped, mapped_column

from clinic.db.models import Base
from clinic.db.profiles import AppendOnlyRow, MutableRow, mutable_keys, organisation_fk, tenant_fk


class WorkQueue(MutableRow, Base):
    """A queue of work for people: front desk, contact centre, billing, clinical call-backs (E12-S12)."""

    __tablename__ = "work_queues"
    __table_args__ = (
        *mutable_keys(),
        UniqueConstraint(
            "tenant_id", "branch_id", "name", name="uq_work_queues_name", postgresql_nulls_not_distinct=True
        ),
        CheckConstraint(
            "kind IN ('front_desk', 'contact_centre', 'billing', 'clinical_callback', "
            "'his_exceptions', 'compliance')",
            name="kind",
        ),
        CheckConstraint("status IN ('active', 'inactive')", name="status"),
        CheckConstraint("priority BETWEEN 1 AND 5", name="priority"),
        CheckConstraint("NOT recording_enabled OR recording_notice_key IS NOT NULL", name="recording"),
        CheckConstraint("recording_retention_days BETWEEN 1 AND 3650", name="recording_retention_days"),
        CheckConstraint("sla_minutes >= 1", name="sla_minutes"),
        CheckConstraint(
            "char_length(name) BETWEEN 1 AND 80 AND char_length(recording_notice_key) BETWEEN "
            "1 AND 120 AND octet_length(hours_doc::text) <= 65536",
            name="text",
        ),
        tenant_fk("branch_id", "branches"),
        organisation_fk(),
    )

    branch_id: Mapped[uuid.UUID | None]
    name: Mapped[str]
    kind: Mapped[str]
    sla_minutes: Mapped[int] = mapped_column(SmallInteger, server_default=text("30"))
    hours_doc: Mapped[dict[str, Any]] = mapped_column(server_default=text("'{\"schema_version\": 1}'::jsonb"))
    recording_retention_days: Mapped[int] = mapped_column(SmallInteger, server_default=text("90"))
    recording_enabled: Mapped[bool] = mapped_column(Boolean, server_default=text("false"))
    recording_notice_key: Mapped[str | None]
    priority: Mapped[int] = mapped_column(SmallInteger, server_default=text("3"))
    required_skills: Mapped[list[str]] = mapped_column(server_default=text("'{}'::text[]"))
    status: Mapped[str] = mapped_column(server_default=text("'active'"))


class WorkQueueMember(MutableRow, Base):
    """A staff member who works a queue, with the skills used for routing (E12-S12)."""

    __tablename__ = "work_queue_members"
    __table_args__ = (
        *mutable_keys(),
        UniqueConstraint("tenant_id", "work_queue_id", "staff_user_id", name="uq_work_queue_members_once"),
        CheckConstraint("status IN ('active', 'inactive')", name="status"),
        tenant_fk("work_queue_id", "work_queues", ondelete="CASCADE"),
        tenant_fk("staff_user_id", "staff_users"),
    )

    work_queue_id: Mapped[uuid.UUID]
    staff_user_id: Mapped[uuid.UUID]
    skills: Mapped[list[str]] = mapped_column(server_default=text("'{}'::text[]"))
    is_supervisor: Mapped[bool] = mapped_column(Boolean, server_default=text("false"))
    status: Mapped[str] = mapped_column(server_default=text("'active'"))


class ChannelAccount(MutableRow, Base):
    """A tenant's own WhatsApp number, Telegram bot, SMS sender, voice number, mailbox or web chat (E03-S01).
    Credentials are encrypted."""

    __tablename__ = "channel_accounts"
    __table_args__ = (
        *mutable_keys(),
        UniqueConstraint("tenant_id", "channel", "external_account_id", name="uq_channel_accounts_external"),
        tenant_fk("dlt_evidence_document_id", "documents"),
        CheckConstraint("status IN ('setup', 'active', 'suspended', 'disabled')", name="status"),
        CheckConstraint(
            "channel = 'voice' OR (call_hours_doc IS NULL AND failover_number IS NULL AND "
            "dlt_evidence_document_id IS NULL AND outbound_enabled_at IS NULL AND "
            "outbound_suspended_at IS NULL)",
            name="voice_only",
        ),
        CheckConstraint(
            "outbound_enabled_at IS NULL OR (outbound_cli_declared_at IS NOT NULL AND "
            "dlt_evidence_document_id IS NOT NULL)",
            name="outbound",
        ),
        CheckConstraint(
            "(flows_private_key_ct IS NULL AND flows_previous_private_key_ct IS NULL) OR "
            "channel = 'whatsapp'",
            name="flows",
        ),
        CheckConstraint(
            "channel IN ('whatsapp', 'telegram', 'sms', 'voice', 'email', 'webchat')", name="channel"
        ),
        CheckConstraint(
            "business_account_id IS NULL OR (business_account_id ~ '^[0-9]{5,30}$' AND channel = 'whatsapp')",
            name="business_account",
        ),
        CheckConstraint(
            "status <> 'active' OR channel IN ('email', 'webchat') OR credentials_ct IS NOT NULL",
            name="active_secret",
        ),
        CheckConstraint(
            "enc_key_version >= 1 AND (enc_key_version IS NOT NULL OR (credentials_ct IS NULL "
            "AND webhook_secret_ct IS NULL AND flows_private_key_ct IS NULL AND "
            "flows_previous_private_key_ct IS NULL))",
            name="key_version",
        ),
        CheckConstraint(
            "provider ~ '^[a-z][a-z0-9_]{0,39}$' AND char_length(external_account_id) BETWEEN "
            "1 AND 120 AND char_length(display_number) BETWEEN 1 AND 20 AND "
            "char_length(quality_rating) BETWEEN 1 AND 40 AND char_length(messaging_tier) "
            "BETWEEN 1 AND 40 AND char_length(outbound_suspended_reason) BETWEEN 1 AND 60 AND "
            "octet_length(call_hours_doc::text) <= 65536",
            name="text",
        ),
        CheckConstraint("failover_number ~ '^[+]91[0-9]{10}$'", name="failover"),
        tenant_fk("branch_id", "branches"),
        organisation_fk(),
    )

    branch_id: Mapped[uuid.UUID | None]
    channel: Mapped[str]
    provider: Mapped[str]
    external_account_id: Mapped[str]
    business_account_id: Mapped[str | None]  # WhatsApp only: the number's business account (revision 0033)
    display_number: Mapped[str | None]
    credentials_ct: Mapped[bytes | None]
    webhook_secret_ct: Mapped[bytes | None]
    flows_private_key_ct: Mapped[bytes | None]
    flows_previous_private_key_ct: Mapped[bytes | None]
    enc_key_version: Mapped[int | None] = mapped_column(SmallInteger)
    inr_billing_confirmed_at: Mapped[datetime | None]
    outbound_cli_declared_at: Mapped[datetime | None]
    quality_rating: Mapped[str | None]
    messaging_tier: Mapped[str | None]
    call_hours_doc: Mapped[dict[str, Any] | None]
    failover_number: Mapped[str | None]
    dlt_evidence_document_id: Mapped[uuid.UUID | None]
    outbound_enabled_at: Mapped[datetime | None]
    outbound_suspended_at: Mapped[datetime | None]
    outbound_suspended_reason: Mapped[str | None]
    status: Mapped[str] = mapped_column(server_default=text("'setup'"))


class MessageTemplate(MutableRow, Base):
    """An approved WhatsApp template or SMS text in one language (E03-S04)."""

    __tablename__ = "message_templates"
    __table_args__ = (
        *mutable_keys(),
        UniqueConstraint(
            "tenant_id", "channel_account_id", "name", "locale", name="uq_message_templates_name"
        ),
        CheckConstraint(
            "approval_status IN ('draft', 'submitted', 'approved', 'rejected', 'paused', 'disabled')",
            name="approval_status",
        ),
        CheckConstraint("category IN ('utility', 'authentication', 'marketing')", name="category"),
        CheckConstraint(
            "char_length(name) BETWEEN 1 AND 512 AND char_length(locale) BETWEEN 2 AND 35 AND "
            "char_length(body_text) BETWEEN 1 AND 4096 AND char_length(provider_template_id) "
            "BETWEEN 1 AND 120 AND char_length(rejected_reason) BETWEEN 1 AND 500 AND "
            "octet_length(variables_doc::text) <= 65536",
            name="text",
        ),
        tenant_fk("channel_account_id", "channel_accounts"),
    )

    channel_account_id: Mapped[uuid.UUID]
    name: Mapped[str]
    locale: Mapped[str]
    category: Mapped[str]
    body_text: Mapped[str]
    variables_doc: Mapped[dict[str, Any]] = mapped_column(
        server_default=text("'{\"schema_version\": 1}'::jsonb")
    )
    provider_template_id: Mapped[str | None]
    approval_status: Mapped[str] = mapped_column(server_default=text("'draft'"))
    rejected_reason: Mapped[str | None]
    last_synced_at: Mapped[datetime | None]


class Conversation(MutableRow, Base):
    """One thread with a contact on one channel account (E03-S02)."""

    __tablename__ = "conversations"
    __table_args__ = (
        *mutable_keys(),
        CheckConstraint(
            "status IN ('open', 'waiting_patient', 'waiting_staff', 'handed_off', 'closed')", name="status"
        ),
        CheckConstraint(
            "(external_thread_key_ct IS NULL) = (external_thread_key_bidx IS NULL) AND "
            "(status = 'closed' OR external_thread_key_bidx IS NOT NULL)",
            name="thread_key",
        ),
        CheckConstraint(
            "channel IN ('whatsapp', 'telegram', 'sms', 'voice', 'email', 'webchat')", name="channel"
        ),
        CheckConstraint("octet_length(external_thread_key_bidx) = 32", name="bidx"),
        CheckConstraint(
            "enc_key_version >= 1 AND bidx_key_version >= 1 AND (external_thread_key_ct IS "
            "NULL OR (enc_key_version IS NOT NULL AND bidx_key_version IS NOT NULL))",
            name="key_versions",
        ),
        CheckConstraint(
            "char_length(locale) BETWEEN 2 AND 35 AND char_length(close_reason) BETWEEN 1 AND 60", name="text"
        ),
        tenant_fk("channel_account_id", "channel_accounts"),
        tenant_fk("account_holder_id", "account_holders"),
        tenant_fk("patient_id", "patients"),
        tenant_fk("branch_id", "branches"),
        tenant_fk("work_queue_id", "work_queues"),
        tenant_fk("assigned_staff_user_id", "staff_users"),
        Index(
            "ux_conversations_open",
            "tenant_id",
            "channel_account_id",
            "external_thread_key_bidx",
            unique=True,
            postgresql_where=text("status <> 'closed'"),
        ),
        Index("ix_conversations_inbox", "tenant_id", "status", text("last_inbound_at DESC")),
        Index("ix_conversations_holder", "tenant_id", "account_holder_id", text("created_at DESC")),
    )

    channel_account_id: Mapped[uuid.UUID]
    channel: Mapped[str]
    external_thread_key_ct: Mapped[bytes | None]
    external_thread_key_bidx: Mapped[bytes | None]
    enc_key_version: Mapped[int | None] = mapped_column(SmallInteger)
    bidx_key_version: Mapped[int | None] = mapped_column(SmallInteger)
    account_holder_id: Mapped[uuid.UUID | None]
    patient_id: Mapped[uuid.UUID | None]
    branch_id: Mapped[uuid.UUID | None]
    status: Mapped[str] = mapped_column(server_default=text("'open'"))
    ai_active: Mapped[bool] = mapped_column(Boolean, server_default=text("true"))
    work_queue_id: Mapped[uuid.UUID | None]
    assigned_staff_user_id: Mapped[uuid.UUID | None]
    locale: Mapped[str | None]
    last_inbound_at: Mapped[datetime | None]
    last_outbound_at: Mapped[datetime | None]
    service_window_ends_at: Mapped[datetime | None]
    closed_at: Mapped[datetime | None]
    close_reason: Mapped[str | None]


class Message(Base):
    """Every inbound and outbound message (E03-S02), partitioned by month of created_at in UTC. The encrypted
    body is purged after the tenant's period; the row stays until its partition is dropped."""

    __tablename__ = "messages"
    __table_args__ = (
        UniqueConstraint("tenant_id", "id", "created_at", name="uq_messages_tenant_id_id_created_at"),
        CheckConstraint("direction IN ('inbound', 'outbound')", name="direction"),
        CheckConstraint("sender_kind IN ('patient', 'agent', 'staff', 'system')", name="sender_kind"),
        CheckConstraint(
            "kind IN ('text', 'template', 'interactive', 'media', 'location', 'system_note')", name="kind"
        ),
        CheckConstraint(
            "status IN ('received', 'queued', 'sent', 'delivered', 'read', 'failed')", name="status"
        ),
        CheckConstraint("(sender_kind = 'staff') = (sender_staff_user_id IS NOT NULL)", name="staff_sender"),
        CheckConstraint(
            "(direction = 'outbound') = (purpose IS NOT NULL) AND (purpose IS NULL OR purpose "
            "IN ('conversation', 'booking', 'reminder', 'queue_update', 'delay_alert', "
            "'waitlist_offer', 'survey', 'journey', 'document_delivery', 'payment', 'otp', "
            "'complaint', 'referral', 'estimate', 'insurance', 'notification', 'other'))",
            name="purpose",
        ),
        CheckConstraint(
            "fallback_of_message_id IS DISTINCT FROM id AND (fallback_of_message_id IS NULL "
            "OR direction = 'outbound')",
            name="fallback",
        ),
        CheckConstraint(
            "enc_key_version >= 1 AND (body_ct IS NULL OR enc_key_version IS NOT NULL)", name="key_version"
        ),
        CheckConstraint(
            "char_length(provider_message_id) BETWEEN 1 AND 255 AND char_length(error_code) BETWEEN 1 AND 60",
            name="text",
        ),
        CheckConstraint("version >= 1", name="version"),
        tenant_fk("conversation_id", "conversations"),
        tenant_fk("template_id", "message_templates"),
        tenant_fk("sender_staff_user_id", "staff_users"),
        tenant_fk("media_document_id", "documents"),
        Index(
            "ix_messages_provider_id",
            "tenant_id",
            "provider_message_id",
            postgresql_where=text("provider_message_id IS NOT NULL"),
        ),
        Index("ix_messages_conversation", "tenant_id", "conversation_id", "created_at"),
        Index("ix_messages_purge", "body_purge_after", postgresql_where=text("body_purged_at IS NULL")),
        Index(
            "ix_messages_fallback",
            "tenant_id",
            "fallback_of_message_id",
            postgresql_where=text("fallback_of_message_id IS NOT NULL"),
        ),
        {"postgresql_partition_by": "RANGE (created_at)"},
    )

    id: Mapped[uuid.UUID] = mapped_column(
        primary_key=True, default=uuid.uuid7, server_default=text("gen_random_uuid()")
    )
    tenant_id: Mapped[uuid.UUID] = mapped_column(server_default=FetchedValue())
    created_at: Mapped[datetime] = mapped_column(primary_key=True, server_default=func.now())
    updated_at: Mapped[datetime] = mapped_column(server_default=func.now(), onupdate=func.now())
    version: Mapped[int] = mapped_column(Integer, server_default=text("1"))
    conversation_id: Mapped[uuid.UUID]
    direction: Mapped[str]
    sender_kind: Mapped[str]
    sender_staff_user_id: Mapped[uuid.UUID | None]
    provider_message_id: Mapped[str | None]
    kind: Mapped[str]
    purpose: Mapped[str | None]
    template_id: Mapped[uuid.UUID | None]
    fallback_of_message_id: Mapped[uuid.UUID | None]
    body_ct: Mapped[bytes | None]
    media_document_id: Mapped[uuid.UUID | None]
    enc_key_version: Mapped[int | None] = mapped_column(SmallInteger)
    status: Mapped[str]
    error_code: Mapped[str | None]
    sent_at: Mapped[datetime | None]
    delivered_at: Mapped[datetime | None]
    read_at: Mapped[datetime | None]
    body_purge_after: Mapped[datetime]
    body_purged_at: Mapped[datetime | None]


class ChannelOptOut(MutableRow, Base):
    """A contact's opt-out from one channel (E03-S06). Consent per purpose stays in consent_records."""

    __tablename__ = "channel_opt_outs"
    __table_args__ = (
        *mutable_keys(),
        CheckConstraint(
            "channel IN ('whatsapp', 'telegram', 'sms', 'voice', 'email') AND source IN "
            "('stop_keyword', 'bot_blocked', 'unsubscribe_link', 'staff', 'provider')",
            name="channel",
        ),
        CheckConstraint("char_length(evidence_ref) BETWEEN 1 AND 255", name="text"),
        tenant_fk("account_holder_id", "account_holders"),
        Index(
            "ux_channel_opt_outs_active",
            "tenant_id",
            "account_holder_id",
            "channel",
            unique=True,
            postgresql_where=text("opted_in_at IS NULL"),
        ),
    )

    account_holder_id: Mapped[uuid.UUID]
    channel: Mapped[str]
    source: Mapped[str]
    evidence_ref: Mapped[str | None]
    opted_out_at: Mapped[datetime] = mapped_column(server_default=func.now())
    opted_in_at: Mapped[datetime | None]


class Call(MutableRow, Base):
    """A phone call handled by the voice assistant or by staff (E11, E12). The transcript is encrypted."""

    __tablename__ = "calls"
    __table_args__ = (
        *mutable_keys(),
        UniqueConstraint("tenant_id", "provider", "provider_call_id", name="uq_calls_provider"),
        CheckConstraint("direction IN ('inbound', 'outbound')", name="direction"),
        CheckConstraint(
            "outcome IN ('resolved_by_ai', 'transferred', 'callback_requested', 'abandoned', 'failed')",
            name="outcome",
        ),
        CheckConstraint(
            "recording_object_key IS NULL OR recording_notice_played_at IS NOT NULL", name="recording"
        ),
        CheckConstraint(
            "(remote_number_ct IS NULL) = (remote_number_bidx IS NULL) AND (remote_number_ct "
            "IS NULL) = (remote_number_last4 IS NULL)",
            name="remote",
        ),
        CheckConstraint(
            "(outcome IS NOT DISTINCT FROM 'failed') = (failure_class IS NOT NULL)", name="failure"
        ),
        CheckConstraint(
            "failure_class IS NULL OR failure_class IN ('telephony', 'stt', 'tts', 'llm', "
            "'tool_error', 'silence_timeout', 'room_closed', 'breaker_open', 'other')",
            name="failure_class",
        ),
        CheckConstraint(
            "octet_length(remote_number_bidx) = 32 AND remote_number_last4 ~ '^[0-9]{1,4}$'", name="bidx"
        ),
        CheckConstraint(
            "enc_key_version >= 1 AND bidx_key_version >= 1 AND (enc_key_version IS NOT NULL "
            "OR (remote_number_ct IS NULL AND transcript_ct IS NULL)) AND (bidx_key_version "
            "IS NOT NULL OR remote_number_bidx IS NULL)",
            name="key_versions",
        ),
        CheckConstraint("duration_seconds >= 0", name="duration_seconds"),
        CheckConstraint(
            "provider ~ '^[a-z][a-z0-9_]{0,39}$' AND char_length(did_number) BETWEEN 3 AND 20 "
            "AND char_length(provider_call_id) BETWEEN 1 AND 120 AND "
            "char_length(livekit_room) BETWEEN 1 AND 120 AND char_length(disposition) BETWEEN "
            "1 AND 60 AND char_length(recording_object_key) BETWEEN 1 AND 1024",
            name="text",
        ),
        tenant_fk("conversation_id", "conversations"),
        tenant_fk("account_holder_id", "account_holders"),
        tenant_fk("branch_id", "branches"),
        tenant_fk("handled_by_staff_user_id", "staff_users"),
        # use_alter: a callback names its missed call, so the two tables still have to sort.
        ForeignKeyConstraint(
            ["tenant_id", "callback_id"],
            ["callbacks.tenant_id", "callbacks.id"],
            ondelete="RESTRICT",
            use_alter=True,
        ),
        Index(
            "ix_calls_callback", "tenant_id", "callback_id", postgresql_where=text("callback_id IS NOT NULL")
        ),
        Index("ix_calls_started", "tenant_id", text("started_at DESC")),
    )

    conversation_id: Mapped[uuid.UUID | None]
    account_holder_id: Mapped[uuid.UUID | None]
    branch_id: Mapped[uuid.UUID | None]
    direction: Mapped[str]
    did_number: Mapped[str]
    remote_number_ct: Mapped[bytes | None]
    remote_number_bidx: Mapped[bytes | None]
    remote_number_last4: Mapped[str | None]
    bidx_key_version: Mapped[int | None] = mapped_column(SmallInteger)
    provider: Mapped[str]
    provider_call_id: Mapped[str]
    livekit_room: Mapped[str | None]
    started_at: Mapped[datetime]
    answered_at: Mapped[datetime | None]
    ended_at: Mapped[datetime | None]
    duration_seconds: Mapped[int | None] = mapped_column(Integer)
    outcome: Mapped[str | None]
    failure_class: Mapped[str | None]
    disposition: Mapped[str | None]
    handled_by_staff_user_id: Mapped[uuid.UUID | None]
    callback_id: Mapped[uuid.UUID | None]
    recording_notice_played_at: Mapped[datetime | None]
    recording_object_key: Mapped[str | None]
    recording_purge_after: Mapped[datetime | None]
    transcript_ct: Mapped[bytes | None]
    enc_key_version: Mapped[int | None] = mapped_column(SmallInteger)


class OutboundCliFlag(AppendOnlyRow, Base):
    """A complaint flag against one outbound caller ID, the evidence behind a suspension (E11-S07)."""

    __tablename__ = "outbound_cli_flags"
    __table_args__ = (
        UniqueConstraint("tenant_id", "id"),
        CheckConstraint(
            "source IN ('operator_notice', 'dlt_complaint', 'recipient_opt_out', "
            "'recipient_rejected') AND (source NOT IN ('operator_notice', 'dlt_complaint') OR "
            "entered_by IS NOT NULL)",
            name="source",
        ),
        CheckConstraint(
            "char_length(external_ref) BETWEEN 1 AND 120 AND char_length(notes) BETWEEN 1 AND 500",
            name="text",
        ),
        tenant_fk("channel_account_id", "channel_accounts"),
        tenant_fk("entered_by", "staff_users"),
        tenant_fk("call_id", "calls"),
        Index("ix_outbound_cli_flags_window", "tenant_id", "channel_account_id", text("noted_at DESC")),
    )

    channel_account_id: Mapped[uuid.UUID]
    source: Mapped[str]
    noted_at: Mapped[datetime]
    entered_by: Mapped[uuid.UUID | None]
    call_id: Mapped[uuid.UUID | None]
    external_ref: Mapped[str | None]
    notes: Mapped[str | None]


class CallTransfer(MutableRow, Base):
    """A warm transfer from the voice assistant to a person: offered, taken, outcome (E12-S03)."""

    __tablename__ = "call_transfers"
    __table_args__ = (
        *mutable_keys(),
        CheckConstraint("leg IN ('webrtc', 'desk_phone')", name="leg"),
        CheckConstraint("outcome IN ('accepted', 'missed', 'declined', 'failed')", name="outcome"),
        tenant_fk("call_id", "calls"),
        tenant_fk("work_queue_id", "work_queues"),
        tenant_fk("accepted_by", "staff_users"),
    )

    call_id: Mapped[uuid.UUID]
    work_queue_id: Mapped[uuid.UUID]
    offered_at: Mapped[datetime] = mapped_column(server_default=func.now())
    accepted_by: Mapped[uuid.UUID | None]
    accepted_at: Mapped[datetime | None]
    leg: Mapped[str | None]
    ended_at: Mapped[datetime | None]
    outcome: Mapped[str | None]


class Callback(MutableRow, Base):
    """A promise to call a patient back, with attempts and outcome (E12-S04)."""

    __tablename__ = "callbacks"
    __table_args__ = (
        *mutable_keys(),
        CheckConstraint("requested_via IN ('voice', 'whatsapp', 'web', 'staff')", name="requested_via"),
        CheckConstraint(
            "status IN ('open', 'attempted', 'completed', 'cancelled', 'failed', 'unreachable')",
            name="status",
        ),
        CheckConstraint(
            "account_holder_id IS NOT NULL OR remote_number_bidx IS NOT NULL OR status IN "
            "('completed', 'cancelled', 'failed', 'unreachable')",
            name="contact",
        ),
        CheckConstraint(
            "(remote_number_ct IS NULL) = (remote_number_bidx IS NULL) AND (remote_number_ct "
            "IS NULL) = (remote_number_last4 IS NULL)",
            name="number",
        ),
        CheckConstraint("call_count >= 1 AND attempts >= 0", name="count"),
        CheckConstraint(
            "octet_length(remote_number_bidx) = 32 AND remote_number_last4 ~ '^[0-9]{1,4}$'", name="bidx"
        ),
        CheckConstraint(
            "enc_key_version >= 1 AND bidx_key_version >= 1 AND (remote_number_ct IS NULL OR "
            "(enc_key_version IS NOT NULL AND bidx_key_version IS NOT NULL))",
            name="key_versions",
        ),
        CheckConstraint("reason_code ~ '^[a-z][a-z0-9_]{0,59}$'", name="text"),
        CheckConstraint(
            "(window_start IS NULL) = (window_end IS NULL) AND window_end > window_start", name="window"
        ),
        tenant_fk("account_holder_id", "account_holders"),
        tenant_fk("patient_id", "patients"),
        tenant_fk("work_queue_id", "work_queues"),
        tenant_fk("call_id", "calls"),
        tenant_fk("branch_id", "branches"),
        Index(
            "ix_callbacks_open",
            "tenant_id",
            "work_queue_id",
            "due_at",
            postgresql_where=text("status IN ('open', 'attempted')"),
        ),
        Index(
            "ux_callbacks_open_caller",
            "tenant_id",
            "work_queue_id",
            "remote_number_bidx",
            unique=True,
            postgresql_where=text("status IN ('open', 'attempted') AND remote_number_bidx IS NOT NULL"),
        ),
    )

    account_holder_id: Mapped[uuid.UUID | None]
    remote_number_ct: Mapped[bytes | None]
    remote_number_bidx: Mapped[bytes | None]
    remote_number_last4: Mapped[str | None]
    enc_key_version: Mapped[int | None] = mapped_column(SmallInteger)
    bidx_key_version: Mapped[int | None] = mapped_column(SmallInteger)
    patient_id: Mapped[uuid.UUID | None]
    branch_id: Mapped[uuid.UUID | None]
    work_queue_id: Mapped[uuid.UUID]
    reason_code: Mapped[str]
    requested_via: Mapped[str]
    window_start: Mapped[datetime | None]
    window_end: Mapped[datetime | None]
    first_call_at: Mapped[datetime | None]
    call_count: Mapped[int] = mapped_column(SmallInteger, server_default=text("1"))
    due_at: Mapped[datetime]
    status: Mapped[str] = mapped_column(server_default=text("'open'"))
    attempts: Mapped[int] = mapped_column(SmallInteger, server_default=text("0"))
    last_attempt_at: Mapped[datetime | None]
    completed_by: Mapped[uuid.UUID | None]
    call_id: Mapped[uuid.UUID | None]


class InteractionSummary(MutableRow, Base):
    """The AI summary of a conversation or call for the staff member who takes over (E12-S09). Encrypted."""

    __tablename__ = "interaction_summaries"
    __table_args__ = (
        *mutable_keys(),
        CheckConstraint("kind IN ('handoff', 'call', 'conversation_close')", name="kind"),
        CheckConstraint("conversation_id IS NOT NULL OR call_id IS NOT NULL", name="subject"),
        CheckConstraint(
            "status NOT IN ('confirmed', 'corrected') OR (reviewed_by IS NOT NULL AND "
            "reviewed_at IS NOT NULL)",
            name="review",
        ),
        CheckConstraint(
            "status IN ('draft', 'needs_manual_summary', 'confirmed', 'corrected', 'discarded')",
            name="status",
        ),
        CheckConstraint("quality_score BETWEEN 0 AND 100", name="quality_score"),
        CheckConstraint("enc_key_version >= 1", name="key_version"),
        CheckConstraint("char_length(model) BETWEEN 1 AND 100", name="text"),
        tenant_fk("conversation_id", "conversations"),
        tenant_fk("call_id", "calls"),
        Index(
            "ix_interaction_summaries_call",
            "tenant_id",
            "call_id",
            postgresql_where=text("call_id IS NOT NULL"),
        ),
    )

    conversation_id: Mapped[uuid.UUID | None]
    call_id: Mapped[uuid.UUID | None]
    kind: Mapped[str]
    summary_ct: Mapped[bytes]
    enc_key_version: Mapped[int] = mapped_column(SmallInteger)
    model: Mapped[str]
    prompt_version_id: Mapped[uuid.UUID | None]
    intent_tags: Mapped[list[str]] = mapped_column(server_default=text("'{}'::text[]"))
    quality_score: Mapped[int | None] = mapped_column(SmallInteger)
    reviewed_by: Mapped[uuid.UUID | None]
    reviewed_at: Mapped[datetime | None]
    status: Mapped[str] = mapped_column(server_default=text("'draft'"))
