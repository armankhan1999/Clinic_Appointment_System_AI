"""Tables of the compliance context (data LLD 3.15), of revisions 0011, 0012 and 0022."""

import uuid
from datetime import date, datetime
from typing import Any

from sqlalchemy import (
    BigInteger,
    Boolean,
    CheckConstraint,
    FetchedValue,
    Index,
    Integer,
    SmallInteger,
    UniqueConstraint,
    func,
    text,
)
from sqlalchemy.orm import Mapped, mapped_column

from clinic.db.models import Base
from clinic.db.profiles import AppendOnlyRow, MutableRow, mutable_keys, tenant_fk


class NoticeVersion(MutableRow, Base):
    """A versioned notice or consent text in one language (E02-S01). A published version never changes: a
    correction is a new version."""

    __tablename__ = "notice_versions"
    __table_args__ = (
        *mutable_keys(),
        UniqueConstraint("tenant_id", "kind", "locale", "version_no", name="uq_notice_versions_version"),
        CheckConstraint(
            "kind IN ('privacy_notice', 'consent_text', 'recording_notice', "
            "'teleconsult_consent', 'guardian_consent')",
            name="kind",
        ),
        CheckConstraint("version_no >= 1 OR source = 'phase1_migration'", name="version_no"),
        CheckConstraint("octet_length(body_sha256) = 32", name="body_sha256"),
        CheckConstraint("status IN ('draft', 'published', 'retired')", name="status"),
        CheckConstraint("source IN ('tenant', 'phase1_migration')", name="source"),
        CheckConstraint(
            "status = 'draft' OR (published_at IS NOT NULL AND (approved_by IS NOT NULL OR "
            "source = 'phase1_migration'))",
            name="published",
        ),
        CheckConstraint(
            "source = 'tenant' OR (source = 'phase1_migration' AND kind = 'consent_text' AND version_no = 0)",
            name="migrated",
        ),
        CheckConstraint(
            "char_length(locale) BETWEEN 2 AND 35 AND char_length(body_text) BETWEEN 1 AND 20000", name="text"
        ),
        tenant_fk("approved_by", "staff_users"),
        Index(
            "ux_notice_versions_published",
            "tenant_id",
            "kind",
            "locale",
            unique=True,
            postgresql_where=text("status = 'published'"),
        ),
    )

    kind: Mapped[str]
    locale: Mapped[str]
    version_no: Mapped[int] = mapped_column(Integer)
    body_text: Mapped[str]
    body_sha256: Mapped[bytes]
    status: Mapped[str] = mapped_column(server_default=text("'draft'"))
    approved_by: Mapped[uuid.UUID | None]
    published_at: Mapped[datetime | None]
    source: Mapped[str] = mapped_column(server_default=text("'tenant'"))


class ConsentRecord(AppendOnlyRow, Base):
    """One consent given or withdrawn, per person and purpose (E02-S02). Append-only: the current state is the
    newest row, and a withdrawal is a row of its own."""

    __tablename__ = "consent_records"
    __table_args__ = (
        UniqueConstraint("tenant_id", "id"),
        CheckConstraint("patient_id IS NOT NULL OR account_holder_id IS NOT NULL", name="subject"),
        CheckConstraint(
            "purpose IN ('booking_and_reminders', 'abdm_linking', 'teleconsult', "
            "'call_recording', 'video_recording', 'family_document_access', 'pharmacy_share', "
            "'journey', 'survey', 'referrer_update', 'waitlist_offers', 'marketing')",
            name="purpose",
        ),
        CheckConstraint("action IN ('given', 'withdrawn')", name="action"),
        CheckConstraint("channel IN ('whatsapp', 'telegram', 'web', 'voice', 'desk', 'sms')", name="channel"),
        CheckConstraint(
            "actor_kind IN ('patient', 'account_holder', 'guardian', 'staff_verbal')", name="actor_kind"
        ),
        CheckConstraint(
            "actor_kind <> 'staff_verbal' OR actor_id IS NOT NULL OR (source = "
            "'phase1_migration' AND evidence_ref = 'phase1:actor-unknown')",
            name="staff",
        ),
        CheckConstraint("NOT on_behalf_of_minor OR actor_kind = 'guardian'", name="guardian"),
        CheckConstraint("source IN ('live', 'phase1_migration')", name="source"),
        CheckConstraint(
            "char_length(locale) BETWEEN 2 AND 35 AND char_length(evidence_ref) BETWEEN 1 AND 255",
            name="text",
        ),
        tenant_fk("patient_id", "patients"),
        tenant_fk("notice_version_id", "notice_versions"),
        tenant_fk("account_holder_id", "account_holders"),
        tenant_fk("actor_id", "staff_users"),
        Index("ix_consent_records_current", "tenant_id", "patient_id", "purpose", text("recorded_at DESC")),
        Index(
            "ix_consent_records_holder", "tenant_id", "account_holder_id", "purpose", text("recorded_at DESC")
        ),
    )

    patient_id: Mapped[uuid.UUID | None]
    account_holder_id: Mapped[uuid.UUID | None]
    purpose: Mapped[str]
    action: Mapped[str]
    notice_version_id: Mapped[uuid.UUID]
    locale: Mapped[str]
    channel: Mapped[str]
    actor_kind: Mapped[str]
    actor_id: Mapped[uuid.UUID | None]
    on_behalf_of_minor: Mapped[bool] = mapped_column(Boolean, server_default=text("false"))
    evidence_ref: Mapped[str | None]
    recorded_at: Mapped[datetime] = mapped_column(server_default=func.now())
    source: Mapped[str] = mapped_column(server_default=text("'live'"))


class TenantIdentifierPattern(MutableRow, Base):
    """A tenant's own identifier, such as its UHID format, that the redactor removes from text."""

    __tablename__ = "tenant_identifier_patterns"
    __table_args__ = (
        *mutable_keys(),
        UniqueConstraint("tenant_id", "entity_label"),
        CheckConstraint("status IN ('draft', 'tested', 'active', 'disabled')", name="status"),
        CheckConstraint("char_length(regex) BETWEEN 1 AND 200", name="regex"),
        CheckConstraint("status <> 'active' OR tested_at IS NOT NULL", name="active"),
        CheckConstraint(
            "char_length(name) BETWEEN 1 AND 80 AND char_length(entity_label) BETWEEN 1 AND 60 "
            "AND cardinality(context_words) <= 50",
            name="lengths",
        ),
    )

    name: Mapped[str]
    entity_label: Mapped[str]
    regex: Mapped[str]
    context_words: Mapped[list[str]] = mapped_column(server_default=text("'{}'"))
    status: Mapped[str] = mapped_column(server_default=text("'draft'"))
    tested_at: Mapped[datetime | None]


class PrivacyContact(MutableRow, Base):
    """The tenant's data protection, grievance and breach contacts (data LLD 3.15)."""

    __tablename__ = "privacy_contacts"
    __table_args__ = (
        *mutable_keys(),
        UniqueConstraint("tenant_id", "role", "email"),
        CheckConstraint("role IN ('dpo', 'grievance_officer', 'breach_contact')", name="role"),
        CheckConstraint(r"phone ~ '^\+[1-9][0-9]{6,14}$'", name="phone"),
        CheckConstraint("email = lower(email)", name="email_lower"),
        CheckConstraint(
            "char_length(name) BETWEEN 1 AND 120 AND char_length(email) BETWEEN 3 AND 254", name="text"
        ),
    )

    role: Mapped[str]
    name: Mapped[str]
    email: Mapped[str]
    phone: Mapped[str | None]
    is_public: Mapped[bool] = mapped_column(server_default=text("true"))


class RightsRequest(MutableRow, Base):
    """A data principal's request with its 90-day timer (data LLD 3.15)."""

    __tablename__ = "rights_requests"
    __table_args__ = (
        *mutable_keys(),
        UniqueConstraint("tenant_id", "reference"),
        tenant_fk("patient_id", "patients"),
        tenant_fk("account_holder_id", "account_holders"),
        tenant_fk("decided_by", "staff_users"),
        tenant_fk("export_id", "export_jobs"),
        CheckConstraint("status NOT IN ('approved', 'rejected') OR decided_by IS NOT NULL", name="decided"),
        CheckConstraint("status <> 'rejected' OR decision_reason IS NOT NULL", name="reason"),
        CheckConstraint(
            "kind IN ('access', 'correction', 'erasure', 'grievance', 'nomination', 'withdrawal')",
            name="kind",
        ),
        CheckConstraint("channel ~ '^[a-z0-9_]{1,40}$'", name="channel"),
        CheckConstraint(
            "status IN ('awaiting_verification', 'verified', 'in_progress', 'approved', 'rejected', "
            "'completed', 'closed')",
            name="status",
        ),
        CheckConstraint("escalation_level >= 0", name="escalation_level"),
        CheckConstraint(
            "char_length(reference) BETWEEN 1 AND 40 AND char_length(decision_reason) BETWEEN 1 AND 2000",
            name="text",
        ),
        Index(
            "ix_rights_requests_open",
            "tenant_id",
            "due_at",
            postgresql_where=text("status NOT IN ('completed', 'closed', 'rejected')"),
        ),
    )

    reference: Mapped[str]
    kind: Mapped[str]
    patient_id: Mapped[uuid.UUID | None]
    account_holder_id: Mapped[uuid.UUID | None]
    channel: Mapped[str]
    received_at: Mapped[datetime] = mapped_column(server_default=func.now())
    due_at: Mapped[datetime]
    target_at: Mapped[datetime]
    status: Mapped[str] = mapped_column(server_default=text("'awaiting_verification'"))
    verified_at: Mapped[datetime | None]
    decided_by: Mapped[uuid.UUID | None]
    decision_reason: Mapped[str | None]
    export_id: Mapped[uuid.UUID | None]
    completed_at: Mapped[datetime | None]
    escalation_level: Mapped[int] = mapped_column(SmallInteger, server_default=text("0"))


class RightsRequestEvent(AppendOnlyRow, Base):
    """Append-only history of a rights request (data LLD 3.15)."""

    __tablename__ = "rights_request_events"
    __table_args__ = (
        UniqueConstraint("tenant_id", "id"),
        tenant_fk("rights_request_id", "rights_requests"),
        CheckConstraint("event ~ '^[a-z0-9_]{1,40}$'", name="event"),
        CheckConstraint(
            "char_length(actor) BETWEEN 1 AND 100 AND char_length(note) BETWEEN 1 AND 2000", name="text"
        ),
        Index("ix_rights_request_events_request", "tenant_id", "rights_request_id", "created_at"),
    )

    rights_request_id: Mapped[uuid.UUID]
    event: Mapped[str]
    actor: Mapped[str]
    note: Mapped[str | None]


class LegalHold(MutableRow, Base):
    """A hold that stops retention and erasure (data LLD 3.15)."""

    __tablename__ = "legal_holds"
    __table_args__ = (
        *mutable_keys(),
        tenant_fk("patient_id", "patients"),
        tenant_fk("placed_by", "staff_users"),
        tenant_fk("released_by", "staff_users"),
        tenant_fk("complaint_id", "complaints"),
        tenant_fk("insurance_case_id", "insurance_cases"),
        CheckConstraint("num_nonnulls(patient_id, insurance_case_id, complaint_id) = 1", name="one"),
        CheckConstraint("scope IN ('patient', 'insurance_case', 'complaint')", name="scope"),
        CheckConstraint("status IN ('active', 'released')", name="status"),
        CheckConstraint("char_length(reason) BETWEEN 1 AND 500", name="text"),
        CheckConstraint("char_length(release_reason) BETWEEN 1 AND 500", name="release_reason"),  # 0055
        Index(
            "ix_legal_holds_patient", "tenant_id", "patient_id", postgresql_where=text("status = 'active'")
        ),
    )

    scope: Mapped[str]
    patient_id: Mapped[uuid.UUID | None]
    insurance_case_id: Mapped[uuid.UUID | None]
    complaint_id: Mapped[uuid.UUID | None]
    reason: Mapped[str]
    placed_by: Mapped[uuid.UUID]
    status: Mapped[str] = mapped_column(server_default=text("'active'"))
    released_by: Mapped[uuid.UUID | None]
    released_at: Mapped[datetime | None]
    release_reason: Mapped[str | None]


class RetentionPolicy(MutableRow, Base):
    """The tenant's retention period per data category (data LLD 3.15)."""

    __tablename__ = "retention_policies"
    __table_args__ = (
        *mutable_keys(),
        UniqueConstraint("tenant_id", "data_category"),
        tenant_fk("enabled_by", "staff_users"),
        CheckConstraint(
            "status <> 'enabled' OR (dry_run_at IS NOT NULL AND enabled_by IS NOT NULL)", name="enabled"
        ),
        CheckConstraint("data_category ~ '^[a-z0-9_]{1,40}$'", name="data_category"),
        CheckConstraint("action IN ('delete', 'anonymise')", name="action"),
        CheckConstraint("status IN ('draft', 'dry_run_done', 'enabled', 'disabled')", name="status"),
        CheckConstraint("octet_length(dry_run_counts_doc::text) <= 65536", name="dry_run_counts_doc"),
        CheckConstraint("period_days >= 1", name="period_days"),
        CheckConstraint("char_length(retention_class_code) BETWEEN 1 AND 20", name="text"),
        # Revision 0044: audit and security logs are kept at least 365 days (E02-S01-AC2, NFR-PRIV-2).
        CheckConstraint(
            "period_days >= 365 OR (retention_class_code NOT IN ('RC-AUDIT', 'RC-SEC') "
            "AND data_category NOT IN ('audit_log', 'security_log'))",
            name="log_floor",
        ),
    )

    data_category: Mapped[str]
    retention_class_code: Mapped[str]
    period_days: Mapped[int]
    action: Mapped[str] = mapped_column(server_default=text("'delete'"))
    status: Mapped[str] = mapped_column(server_default=text("'draft'"))
    dry_run_at: Mapped[datetime | None]
    dry_run_counts_doc: Mapped[dict[str, Any] | None]
    enabled_by: Mapped[uuid.UUID | None]
    enabled_at: Mapped[datetime | None]


class RetentionRun(MutableRow, Base):
    """One retention run or dry run, with counts and a resume cursor (data LLD 3.15)."""

    __tablename__ = "retention_runs"
    __table_args__ = (
        *mutable_keys(),
        CheckConstraint("kind IN ('dry_run', 'apply')", name="kind"),
        CheckConstraint("status IN ('running', 'completed', 'failed')", name="status"),
        CheckConstraint("octet_length(counts_doc::text) <= 65536", name="counts_doc"),
        CheckConstraint("octet_length(held_doc::text) <= 65536", name="held_doc"),
        CheckConstraint("octet_length(cursor_doc::text) <= 65536", name="cursor_doc"),
        CheckConstraint("char_length(error_code) BETWEEN 1 AND 100", name="text"),
        Index("ix_retention_runs_started", "tenant_id", text("started_at DESC")),
    )

    kind: Mapped[str]
    status: Mapped[str] = mapped_column(server_default=text("'running'"))
    started_at: Mapped[datetime] = mapped_column(server_default=func.now())
    finished_at: Mapped[datetime | None]
    counts_doc: Mapped[dict[str, Any]] = mapped_column(server_default=text("'{}'::jsonb"))
    held_doc: Mapped[dict[str, Any]] = mapped_column(server_default=text("'{}'::jsonb"))
    cursor_doc: Mapped[dict[str, Any] | None]
    job_run_id: Mapped[uuid.UUID | None]
    error_code: Mapped[str | None]


class ErasureJob(MutableRow, Base):
    """An approved erasure of one person across every store (data LLD 3.15)."""

    __tablename__ = "erasure_jobs"
    __table_args__ = (
        *mutable_keys(),
        tenant_fk("rights_request_id", "rights_requests"),
        tenant_fk("patient_id", "patients"),
        tenant_fk("account_holder_id", "account_holders"),
        tenant_fk("approved_by", "staff_users"),
        tenant_fk("certificate_document_id", "documents"),
        CheckConstraint("patient_id IS NOT NULL OR account_holder_id IS NOT NULL", name="subject"),
        CheckConstraint("status <> 'completed' OR certificate_document_id IS NOT NULL", name="certificate"),
        CheckConstraint(
            "status IN ('pending', 'running', 'completed', 'failed', 'blocked_by_hold')", name="status"
        ),
        CheckConstraint("octet_length(certificate_sha256) = 32", name="certificate_sha256"),
        Index("ux_erasure_jobs_request", "tenant_id", "rights_request_id", unique=True),
    )

    rights_request_id: Mapped[uuid.UUID]
    patient_id: Mapped[uuid.UUID | None]
    account_holder_id: Mapped[uuid.UUID | None]
    status: Mapped[str] = mapped_column(server_default=text("'pending'"))
    approved_by: Mapped[uuid.UUID]
    started_at: Mapped[datetime | None]
    completed_at: Mapped[datetime | None]
    certificate_document_id: Mapped[uuid.UUID | None]
    certificate_sha256: Mapped[bytes | None]


class ErasureStep(MutableRow, Base):
    """One store in an erasure, with its evidence (data LLD 3.15)."""

    __tablename__ = "erasure_steps"
    __table_args__ = (
        *mutable_keys(),
        UniqueConstraint("tenant_id", "erasure_job_id", "step", name="uq_erasure_steps_once"),
        tenant_fk("erasure_job_id", "erasure_jobs", ondelete="CASCADE"),
        CheckConstraint(
            "step IN ('db_rows', 's3_objects', 'vectors', 'checkpoints', 'langfuse_traces', "
            "'eval_cases', 'recordings', 'transcripts', 'caches', 'his_notice')",
            name="step",
        ),
        CheckConstraint(
            "status IN ('pending', 'running', 'done', 'failed', 'skipped_legal_hold', 'not_applicable')",
            name="status",
        ),
        CheckConstraint("octet_length(evidence_doc::text) <= 65536", name="evidence_doc"),
        CheckConstraint("attempts >= 0 AND items_affected >= 0", name="numbers"),
        CheckConstraint("char_length(error_code) BETWEEN 1 AND 100", name="text"),
    )

    erasure_job_id: Mapped[uuid.UUID]
    step: Mapped[str]
    status: Mapped[str] = mapped_column(server_default=text("'pending'"))
    attempts: Mapped[int] = mapped_column(SmallInteger, server_default=text("0"))
    items_affected: Mapped[int | None]
    evidence_doc: Mapped[dict[str, Any]] = mapped_column(server_default=text("'{}'::jsonb"))
    error_code: Mapped[str | None]
    started_at: Mapped[datetime | None]
    finished_at: Mapped[datetime | None]


class BreachIncident(MutableRow, Base):
    """A personal-data breach with its 6-hour and 72-hour clocks (data LLD 3.15)."""

    __tablename__ = "breach_incidents"
    __table_args__ = (
        *mutable_keys(),
        UniqueConstraint("tenant_id", "reference"),
        tenant_fk("owner_staff_user_id", "staff_users"),
        CheckConstraint(
            "certin_due_at = became_aware_at + interval '6 hours' AND board_due_at = "
            "became_aware_at + interval '72 hours'",
            name="clocks",
        ),
        CheckConstraint("category ~ '^[a-z0-9_]{1,40}$'", name="category"),
        CheckConstraint("cardinality(data_categories) <= 50", name="data_categories"),
        CheckConstraint("status IN ('open', 'assessing', 'reported', 'closed')", name="status"),
        CheckConstraint("affected_count_estimate >= 0", name="affected_count_estimate"),
        CheckConstraint(
            "char_length(reference) BETWEEN 1 AND 40 AND char_length(description) BETWEEN 1 AND 4000",
            name="text",
        ),
        Index("ix_breach_incidents_open", "tenant_id", "status", postgresql_where=text("status <> 'closed'")),
    )

    reference: Mapped[str]
    became_aware_at: Mapped[datetime]
    category: Mapped[str]
    description: Mapped[str]
    data_categories: Mapped[list[str]] = mapped_column(server_default=text("'{}'::text[]"))
    affected_count_estimate: Mapped[int | None]
    status: Mapped[str] = mapped_column(server_default=text("'open'"))
    certin_due_at: Mapped[datetime]
    certin_reported_at: Mapped[datetime | None]
    board_due_at: Mapped[datetime]
    board_reported_at: Mapped[datetime | None]
    individuals_notified_at: Mapped[datetime | None]
    platform_incident_id: Mapped[uuid.UUID | None]
    owner_staff_user_id: Mapped[uuid.UUID]


class AuditChain(Base):
    """The per-tenant hash chain over audit_log, written by the sealer job only (data LLD 3.15, 5.7)."""

    __tablename__ = "audit_chain"
    __table_args__ = (
        UniqueConstraint("audit_log_id"),
        tenant_fk("audit_log_id", "audit_log"),
        CheckConstraint("octet_length(prev_hash) = 32 AND octet_length(row_hash) = 32", name="hashes"),
        CheckConstraint("chain_seq >= 1", name="chain_seq"),
    )

    tenant_id: Mapped[uuid.UUID] = mapped_column(primary_key=True, server_default=FetchedValue())
    chain_seq: Mapped[int] = mapped_column(BigInteger, primary_key=True)
    audit_log_id: Mapped[int] = mapped_column(BigInteger)
    prev_hash: Mapped[bytes]
    row_hash: Mapped[bytes]
    sealed_at: Mapped[datetime] = mapped_column(server_default=func.now())


class RedactionCount(Base):
    """Daily counts of redacted identifiers per type and surface (data LLD 3.15)."""

    __tablename__ = "redaction_counts"
    __table_args__ = (
        CheckConstraint(
            "surface IN ('llm_prompt', 'trace', 'log', 'transcript', 'message_store')", name="surface"
        ),
        CheckConstraint("redacted >= 0", name="redacted"),
        CheckConstraint("char_length(entity_type) BETWEEN 1 AND 100", name="text"),
    )

    tenant_id: Mapped[uuid.UUID] = mapped_column(primary_key=True, server_default=FetchedValue())
    count_date: Mapped[date] = mapped_column(primary_key=True)
    entity_type: Mapped[str] = mapped_column(primary_key=True)
    surface: Mapped[str] = mapped_column(primary_key=True)
    redacted: Mapped[int] = mapped_column(BigInteger, server_default=text("0"))
