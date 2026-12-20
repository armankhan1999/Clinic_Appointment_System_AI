"""Tables of the assistant context (data LLD 3.8). `eval_cases` is of revision 0011, the others of 0019."""

import uuid
from datetime import datetime
from typing import Any

from sqlalchemy import BigInteger, CheckConstraint, Index, SmallInteger, UniqueConstraint, func, text
from sqlalchemy.orm import Mapped, mapped_column

from clinic.db.models import Base
from clinic.db.profiles import AppendOnlyRow, MutableRow, mutable_keys, tenant_fk


class EvalCase(MutableRow, Base):
    """A redacted, encrypted example for an evaluation suite; only approved ones are run."""

    __tablename__ = "eval_cases"
    __table_args__ = (
        *mutable_keys(),
        tenant_fk("patient_id", "patients"),
        tenant_fk("approved_by", "staff_users"),
        CheckConstraint("label_status IN ('draft', 'approved', 'retired')", name="label_status"),
        CheckConstraint(
            "suite IN ('patient_assistant', 'hindi', 'family_booking', 'whatsapp', 'department_guide', "
            "'emergency', 'complaint_tags', 'knowledge_answers', 'summaries', 'intent_tags', 'matcher', "
            "'bio_drafts')",
            name="suite",
        ),
        CheckConstraint(
            "source_kind IN ('staff_correction', 'answer_feedback', 'interaction_summary', "
            "'merge_decision', 'emergency_phrase', 'manual') "
            "AND (source_kind <> 'staff_correction' OR source_ref IS NOT NULL)",
            name="source",
        ),
        CheckConstraint(
            "octet_length(input_redacted_ct) <= 65536 AND octet_length(expected_ct) <= 65536 "
            "AND char_length(source_ref) BETWEEN 1 AND 200",
            name="lengths",
        ),
        Index(
            "ix_eval_cases_suite", "tenant_id", "suite", postgresql_where=text("label_status = 'approved'")
        ),
        Index(
            "ux_eval_cases_source_ref", "tenant_id", "source_kind", "source_ref", unique=True,
            postgresql_where=text("source_ref IS NOT NULL"),
        ),
        Index(
            "ix_eval_cases_patient", "tenant_id", "patient_id",
            postgresql_where=text("patient_id IS NOT NULL"),
        ),
    )  # fmt: skip

    suite: Mapped[str]
    source_kind: Mapped[str]
    source_id: Mapped[uuid.UUID | None]
    source_ref: Mapped[str | None]
    patient_id: Mapped[uuid.UUID | None]
    input_redacted_ct: Mapped[bytes]
    expected_ct: Mapped[bytes]
    enc_key_version: Mapped[int] = mapped_column(SmallInteger)
    label_status: Mapped[str] = mapped_column(server_default=text("'draft'"))
    approved_by: Mapped[uuid.UUID | None]


class AgentRun(MutableRow, Base):
    """One assistant turn or graph run (data LLD 3.8)."""

    __tablename__ = "agent_runs"
    __table_args__ = (
        *mutable_keys(),
        tenant_fk("conversation_id", "conversations"),
        tenant_fk("call_id", "calls"),
        CheckConstraint(
            "graph_name IN ('supervisor', 'booking', 'knowledge', 'family_identity', "
            "'payments_estimates', 'care_followup', 'handoff')",
            name="graph_name",
        ),
        CheckConstraint(
            "status IN ('running', 'completed', 'interrupted', 'failed', 'guard_blocked')", name="status"
        ),
        CheckConstraint(
            "tokens_in >= 0 AND tokens_out >= 0 AND cost_paise >= 0 AND latency_ms >= 0", name="numbers"
        ),
        CheckConstraint(
            "char_length(thread_id) BETWEEN 1 AND 200 AND char_length(model) BETWEEN 1 AND 100 AND "
            "char_length(guard_outcome) BETWEEN 1 AND 100 AND char_length(langfuse_trace_id) "
            "BETWEEN 1 AND 100 AND char_length(error_code) BETWEEN 1 AND 100",
            name="text",
        ),
        Index(
            "ux_agent_runs_input_message",
            "tenant_id",
            "input_message_id",
            unique=True,
            postgresql_where=text("input_message_id IS NOT NULL"),
        ),
        Index("ix_agent_runs_conversation", "tenant_id", "conversation_id", "started_at"),
        Index("ix_agent_runs_started", "tenant_id", "started_at"),
    )

    conversation_id: Mapped[uuid.UUID | None]
    call_id: Mapped[uuid.UUID | None]
    input_message_id: Mapped[uuid.UUID | None]
    thread_id: Mapped[str]
    graph_name: Mapped[str]
    prompt_version_id: Mapped[uuid.UUID | None]
    model: Mapped[str]
    status: Mapped[str] = mapped_column(server_default=text("'running'"))
    guard_outcome: Mapped[str | None]
    started_at: Mapped[datetime] = mapped_column(server_default=func.now())
    finished_at: Mapped[datetime | None]
    tokens_in: Mapped[int] = mapped_column(server_default=text("0"))
    tokens_out: Mapped[int] = mapped_column(server_default=text("0"))
    cost_paise: Mapped[int] = mapped_column(BigInteger, server_default=text("0"))
    latency_ms: Mapped[int | None]
    langfuse_trace_id: Mapped[str | None]
    error_code: Mapped[str | None]


class AgentInterrupt(MutableRow, Base):
    """A human-in-the-loop pause of one thread until staff decide (data LLD 3.8)."""

    __tablename__ = "agent_interrupts"
    __table_args__ = (
        *mutable_keys(),
        tenant_fk("agent_run_id", "agent_runs"),
        tenant_fk("resolved_by", "staff_users"),
        CheckConstraint("kind <> 'staff_approval' OR exception_code IS NOT NULL", name="exception"),
        CheckConstraint(
            "enc_key_version >= 1 AND (enc_key_version IS NULL) = (payload_ct IS NULL)",
            name="enc_key_version",
        ),
        CheckConstraint("kind IN ('identity_check', 'staff_approval')", name="kind"),
        CheckConstraint("exception_code ~ '^[a-z0-9_]{1,40}$'", name="exception_code"),
        CheckConstraint("status IN ('pending', 'approved', 'rejected', 'expired', 'resumed')", name="status"),
        CheckConstraint(
            "char_length(thread_id) BETWEEN 1 AND 200 AND char_length(decision_code) BETWEEN 1 AND 100",
            name="text",
        ),
        Index("ux_agent_interrupts_run_kind", "tenant_id", "agent_run_id", "kind", unique=True),
        Index(
            "ix_agent_interrupts_pending",
            "tenant_id",
            "kind",
            "expires_at",
            postgresql_where=text("status = 'pending'"),
        ),
    )

    agent_run_id: Mapped[uuid.UUID]
    thread_id: Mapped[str]
    kind: Mapped[str]
    exception_code: Mapped[str | None]
    status: Mapped[str] = mapped_column(server_default=text("'pending'"))
    decision_code: Mapped[str | None]
    payload_ct: Mapped[bytes | None]
    enc_key_version: Mapped[int | None] = mapped_column(SmallInteger)
    expires_at: Mapped[datetime]
    resolved_by: Mapped[uuid.UUID | None]
    resolved_at: Mapped[datetime | None]


class AiUsage(AppendOnlyRow, Base):
    """One model call with its tokens, cost and latency, append-only (data LLD 3.8)."""

    __tablename__ = "ai_usage"
    __table_args__ = (
        UniqueConstraint("tenant_id", "id"),
        tenant_fk("agent_run_id", "agent_runs"),
        CheckConstraint(
            "purpose IN ('chat', 'voice', 'summary', 'embedding', 'translation', 'classification', "
            "'document_read', 'dictation', 'draft')",
            name="purpose",
        ),
        CheckConstraint("status IN ('ok', 'failed_billed', 'failed_unbilled')", name="status"),
        CheckConstraint(
            "tokens_in >= 0 AND tokens_out >= 0 AND audio_seconds >= 0 AND cost_paise >= 0 AND "
            "list_cost_usd_micros >= 0 AND latency_ms >= 0",
            name="numbers",
        ),
        CheckConstraint(
            "char_length(provider) BETWEEN 1 AND 40 AND char_length(model) BETWEEN 1 AND 100 AND "
            "char_length(region) BETWEEN 1 AND 40 AND char_length(price_table_version) BETWEEN 1 "
            "AND 40 AND char_length(thread_id) BETWEEN 1 AND 200",
            name="text",
        ),
        Index("ix_ai_usage_created", "tenant_id", "created_at"),
        Index(
            "ix_ai_usage_thread",
            "tenant_id",
            "thread_id",
            "created_at",
            postgresql_where=text("thread_id IS NOT NULL"),
        ),
    )

    agent_run_id: Mapped[uuid.UUID | None]
    purpose: Mapped[str]
    provider: Mapped[str] = mapped_column(server_default=text("'vertex_ai'"))
    model: Mapped[str]
    region: Mapped[str] = mapped_column(server_default=text("'asia-south1'"))
    tokens_in: Mapped[int] = mapped_column(server_default=text("0"))
    tokens_out: Mapped[int] = mapped_column(server_default=text("0"))
    audio_seconds: Mapped[int | None]
    cost_paise: Mapped[int] = mapped_column(BigInteger, server_default=text("0"))
    price_table_version: Mapped[str]
    list_cost_usd_micros: Mapped[int | None] = mapped_column(BigInteger)
    status: Mapped[str] = mapped_column(server_default=text("'ok'"))
    latency_ms: Mapped[int | None]
    thread_id: Mapped[str | None]


class PredictionModel(MutableRow, Base):
    """A version of one of the tenant's classical models (data LLD 3.8)."""

    __tablename__ = "prediction_models"
    __table_args__ = (
        *mutable_keys(),
        UniqueConstraint("tenant_id", "kind", "model_version", name="uq_prediction_models_version"),
        tenant_fk("approved_by", "staff_users"),
        CheckConstraint("status <> 'active' OR approved_by IS NOT NULL", name="active"),
        CheckConstraint("kind IN ('no_show_risk', 'duplicate_matcher', 'opd_eta')", name="kind"),
        CheckConstraint("octet_length(training_window_doc::text) <= 65536", name="training_window_doc"),
        CheckConstraint("octet_length(metrics_doc::text) <= 65536", name="metrics_doc"),
        CheckConstraint("status IN ('candidate', 'active', 'retired', 'rejected')", name="status"),
        CheckConstraint("training_rows >= 0", name="training_rows"),
        CheckConstraint(
            "char_length(model_version) BETWEEN 1 AND 100 AND char_length(artifact_object_key) "
            "BETWEEN 1 AND 1024",
            name="text",
        ),
        Index(
            "ux_prediction_models_active",
            "tenant_id",
            "kind",
            unique=True,
            postgresql_where=text("status = 'active'"),
        ),
    )

    kind: Mapped[str]
    model_version: Mapped[str]
    trained_at: Mapped[datetime]
    training_rows: Mapped[int]
    training_window_doc: Mapped[dict[str, Any]] = mapped_column(server_default=text("'{}'::jsonb"))
    metrics_doc: Mapped[dict[str, Any]] = mapped_column(server_default=text("'{}'::jsonb"))
    artifact_object_key: Mapped[str]
    status: Mapped[str] = mapped_column(server_default=text("'candidate'"))
    approved_by: Mapped[uuid.UUID | None]
    activated_at: Mapped[datetime | None]


class ReplyDraft(MutableRow, Base):
    """An AI-suggested reply that a staff member sends or discards (data LLD 3.8)."""

    __tablename__ = "reply_drafts"
    __table_args__ = (
        *mutable_keys(),
        tenant_fk("conversation_id", "conversations"),
        tenant_fk("agent_run_id", "agent_runs"),
        tenant_fk("decided_by", "staff_users"),
        CheckConstraint("edit_distance IS NULL OR edit_distance >= 0", name="edit_distance"),
        CheckConstraint(
            "status NOT IN ('sent', 'edited_and_sent') OR (decided_by IS NOT NULL AND "
            "sent_message_id IS NOT NULL)",
            name="sent",
        ),
        CheckConstraint(
            "status IN ('suggested', 'sent', 'edited_and_sent', 'discarded', 'expired')", name="status"
        ),
        CheckConstraint("enc_key_version >= 1", name="enc_key_version"),
        Index("ix_reply_drafts_conversation", "tenant_id", "conversation_id", "created_at"),
    )

    conversation_id: Mapped[uuid.UUID]
    agent_run_id: Mapped[uuid.UUID | None]
    draft_ct: Mapped[bytes]
    enc_key_version: Mapped[int] = mapped_column(SmallInteger)
    status: Mapped[str] = mapped_column(server_default=text("'suggested'"))
    decided_by: Mapped[uuid.UUID | None]
    decided_at: Mapped[datetime | None]
    sent_message_id: Mapped[uuid.UUID | None]
    edit_distance: Mapped[int | None]
