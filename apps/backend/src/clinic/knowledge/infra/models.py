"""Tables of the knowledge context (data LLD 3.9), created by tenant revision 0020. The short answers by
topic are Phase 1's `clinic.db.models.ClinicInfo`.
"""

import uuid
from datetime import date, datetime
from typing import Any

from sqlalchemy import (
    ARRAY,
    CheckConstraint,
    Computed,
    FetchedValue,
    ForeignKeyConstraint,
    Index,
    SmallInteger,
    UniqueConstraint,
    Uuid,
    func,
    text,
)
from sqlalchemy.dialects.postgresql import TSVECTOR
from sqlalchemy.orm import Mapped, mapped_column
from sqlalchemy.types import UserDefinedType

from clinic.db.models import Base
from clinic.db.profiles import AppendOnlyRow, MutableRow, mutable_keys, tenant_fk

TEXT_SEARCH = (
    "CASE ts_config WHEN 'english' THEN to_tsvector('english'::regconfig, content) "
    "ELSE to_tsvector('simple'::regconfig, content) END"
)


class HalfVec(UserDefinedType[str]):
    """pgvector's half-precision vector, as its text form `[1,2,3]`. The type lives in the schema
    `extensions`, which is not on the search path."""

    cache_ok = True

    def __init__(self, dimensions: int) -> None:
        self.dimensions = dimensions

    def get_col_spec(self, **_: Any) -> str:
        return f"extensions.halfvec({self.dimensions})"


class KnowledgeDocument(MutableRow, Base):
    """A controlled document in the knowledge hub (data LLD 3.9)."""

    __tablename__ = "knowledge_documents"
    __table_args__ = (
        *mutable_keys(),
        UniqueConstraint("tenant_id", "doc_code"),
        tenant_fk("branch_id", "branches"),
        tenant_fk("department_id", "departments"),
        tenant_fk("owner_staff_user_id", "staff_users"),
        tenant_fk("approver_role_id", "roles"),
        # use_alter: each version names its document too, and the two tables must still sort.
        ForeignKeyConstraint(
            ["tenant_id", "current_version_id"],
            ["knowledge_document_versions.tenant_id", "knowledge_document_versions.id"],
            name="fk_knowledge_documents_current_version_id",
            ondelete="RESTRICT",
            use_alter=True,
        ),
        CheckConstraint("review_cycle_months BETWEEN 1 AND 36", name="review_cycle"),
        CheckConstraint("category IN ('sop', 'policy', 'rule', 'faq', 'patient_info')", name="category"),
        CheckConstraint("audience IN ('staff', 'patient', 'both')", name="audience"),
        CheckConstraint("status IN ('draft', 'active', 'archived')", name="status"),
        CheckConstraint(
            "char_length(doc_code) BETWEEN 1 AND 40 AND char_length(title) BETWEEN 1 AND 200", name="text"
        ),
    )

    branch_id: Mapped[uuid.UUID | None]
    department_id: Mapped[uuid.UUID | None]
    doc_code: Mapped[str]
    title: Mapped[str]
    category: Mapped[str]
    audience: Mapped[str]
    owner_staff_user_id: Mapped[uuid.UUID]
    current_version_id: Mapped[uuid.UUID | None]
    requires_acknowledgement: Mapped[bool] = mapped_column(server_default=text("false"))
    approver_role_id: Mapped[uuid.UUID | None]
    review_cycle_months: Mapped[int] = mapped_column(SmallInteger, server_default=text("12"))
    review_due_date: Mapped[date | None]
    status: Mapped[str] = mapped_column(server_default=text("'draft'"))


class KnowledgeDocumentVersion(MutableRow, Base):
    """One version of a document, searchable once a second person approves it (data LLD 3.9)."""

    __tablename__ = "knowledge_document_versions"
    __table_args__ = (
        *mutable_keys(),
        UniqueConstraint("tenant_id", "document_id", "version_no", name="uq_knowledge_document_versions_no"),
        tenant_fk("document_id", "knowledge_documents"),
        tenant_fk("author_id", "staff_users"),
        tenant_fk("approver_id", "staff_users"),
        CheckConstraint("status <> 'rejected' OR rejection_comment IS NOT NULL", name="rejection"),
        CheckConstraint("approver_id IS NULL OR approver_id <> author_id", name="four_eyes"),
        CheckConstraint(
            "status <> 'approved' OR (approver_id IS NOT NULL AND approved_at IS NOT NULL)", name="approved"
        ),
        CheckConstraint(
            "status IN ('draft', 'pending_approval', 'approved', 'superseded', 'rejected')", name="status"
        ),
        CheckConstraint("octet_length(content_sha256) = 32", name="content_sha256"),
        CheckConstraint("version_no >= 1", name="version_no"),
        CheckConstraint(
            "char_length(language) BETWEEN 2 AND 35 AND char_length(source_object_key) BETWEEN 1 "
            "AND 1024 AND char_length(change_note) BETWEEN 1 AND 500 AND "
            "char_length(rejection_comment) BETWEEN 1 AND 2000",
            name="text",
        ),
        Index(
            "ux_knowledge_document_versions_approved",
            "tenant_id",
            "document_id",
            unique=True,
            postgresql_where=text("status = 'approved'"),
        ),
    )

    document_id: Mapped[uuid.UUID]
    version_no: Mapped[int]
    language: Mapped[str] = mapped_column(server_default=text("'en'"))
    source_object_key: Mapped[str]
    content_sha256: Mapped[bytes]
    author_id: Mapped[uuid.UUID]
    approver_id: Mapped[uuid.UUID | None]
    approved_at: Mapped[datetime | None]
    status: Mapped[str] = mapped_column(server_default=text("'draft'"))
    effective_from: Mapped[date | None]
    change_note: Mapped[str | None]
    rejection_comment: Mapped[str | None]


class KnowledgeChunk(Base):
    """A searchable chunk in its tenant's own partition, which holds the indexes (data LLD 3.9)."""

    __tablename__ = "knowledge_chunks"
    __table_args__ = (
        UniqueConstraint(
            "tenant_id", "document_version_id", "chunk_no", name="uq_knowledge_chunks_version_chunk"
        ),
        tenant_fk("document_version_id", "knowledge_document_versions", ondelete="CASCADE"),
        CheckConstraint("(embedding IS NULL) = (embedding_model IS NULL)", name="embedding"),
        CheckConstraint("audience IN ('staff', 'patient', 'both')", name="audience"),
        CheckConstraint("ts_config IN ('simple', 'english')", name="ts_config"),
        CheckConstraint("chunk_no >= 0 AND token_count >= 0", name="numbers"),
        CheckConstraint(
            "char_length(locale) BETWEEN 2 AND 35 AND char_length(content) BETWEEN 1 AND 4000 AND "
            "char_length(embedding_model) BETWEEN 1 AND 100",
            name="text",
        ),
    )

    id: Mapped[uuid.UUID] = mapped_column(
        primary_key=True, default=uuid.uuid7, server_default=text("gen_random_uuid()")
    )
    tenant_id: Mapped[uuid.UUID] = mapped_column(primary_key=True, server_default=FetchedValue())
    document_version_id: Mapped[uuid.UUID]
    chunk_no: Mapped[int]
    branch_id: Mapped[uuid.UUID | None]
    department_id: Mapped[uuid.UUID | None]
    audience: Mapped[str]
    locale: Mapped[str]
    is_active: Mapped[bool] = mapped_column(server_default=text("false"))
    content: Mapped[str]
    token_count: Mapped[int]
    embedding: Mapped[str | None] = mapped_column(HalfVec(768))
    embedding_model: Mapped[str | None]
    ts_config: Mapped[str] = mapped_column(server_default=text("'simple'"))
    tsv: Mapped[str] = mapped_column(TSVECTOR, Computed(TEXT_SEARCH, persisted=True))
    created_at: Mapped[datetime] = mapped_column(server_default=func.now())


class KnowledgeAcknowledgement(AppendOnlyRow, Base):
    """Evidence that a staff member accepted a document version, append-only (data LLD 3.9)."""

    __tablename__ = "knowledge_acknowledgements"
    __table_args__ = (
        UniqueConstraint("tenant_id", "id"),
        UniqueConstraint(
            "tenant_id", "document_version_id", "staff_user_id", name="uq_knowledge_acknowledgements_once"
        ),
        tenant_fk("document_version_id", "knowledge_document_versions"),
        tenant_fk("staff_user_id", "staff_users"),
    )

    document_version_id: Mapped[uuid.UUID]
    staff_user_id: Mapped[uuid.UUID]
    acknowledged_at: Mapped[datetime] = mapped_column(server_default=func.now())


class KnowledgeAssignment(MutableRow, Base):
    """Which role must read and acknowledge a document (data LLD 3.9)."""

    __tablename__ = "knowledge_assignments"
    __table_args__ = (
        *mutable_keys(),
        UniqueConstraint(
            "tenant_id",
            "document_id",
            "role_id",
            "branch_id",
            "department_id",
            name="uq_knowledge_assignments_scope",
            postgresql_nulls_not_distinct=True,
        ),
        tenant_fk("document_id", "knowledge_documents", ondelete="CASCADE"),
        tenant_fk("role_id", "roles"),
        tenant_fk("branch_id", "branches"),
        tenant_fk("department_id", "departments"),
        CheckConstraint("due_days >= 0", name="due_days"),
    )

    document_id: Mapped[uuid.UUID]
    role_id: Mapped[uuid.UUID]
    branch_id: Mapped[uuid.UUID | None]
    department_id: Mapped[uuid.UUID | None]
    due_days: Mapped[int] = mapped_column(SmallInteger, server_default=text("14"))


class KnowledgeGap(MutableRow, Base):
    """Redacted questions the assistant could not answer, grouped and counted (data LLD 3.9)."""

    __tablename__ = "knowledge_gaps"
    __table_args__ = (
        *mutable_keys(),
        tenant_fk("resolved_document_id", "knowledge_documents"),
        CheckConstraint("channel ~ '^[a-z0-9_]{1,40}$'", name="channel"),
        CheckConstraint("status IN ('open', 'answered', 'dismissed')", name="status"),
        CheckConstraint("occurrences >= 1", name="occurrences"),
        CheckConstraint(
            "char_length(question_redacted) BETWEEN 1 AND 500 AND char_length(locale) BETWEEN 2 AND 35",
            name="text",
        ),
        Index(
            "ix_knowledge_gaps_open",
            "tenant_id",
            text("occurrences DESC"),
            postgresql_where=text("status = 'open'"),
        ),
    )

    question_redacted: Mapped[str]
    locale: Mapped[str]
    channel: Mapped[str]
    occurrences: Mapped[int] = mapped_column(server_default=text("1"))
    first_seen_at: Mapped[datetime] = mapped_column(server_default=func.now())
    last_seen_at: Mapped[datetime] = mapped_column(server_default=func.now())
    status: Mapped[str] = mapped_column(server_default=text("'open'"))
    resolved_document_id: Mapped[uuid.UUID | None]


class KnowledgeQuestion(MutableRow, Base):
    """A staff question routed to a document owner, with a response target (data LLD 3.9)."""

    __tablename__ = "knowledge_questions"
    __table_args__ = (
        *mutable_keys(),
        tenant_fk("knowledge_gap_id", "knowledge_gaps"),
        tenant_fk("asked_by", "staff_users"),
        tenant_fk("agent_run_id", "agent_runs"),
        tenant_fk("matched_document_id", "knowledge_documents"),
        tenant_fk("routed_to", "staff_users"),
        tenant_fk("answered_by", "staff_users"),
        tenant_fk("faq_version_id", "knowledge_document_versions"),
        CheckConstraint(
            "status <> 'answered' OR (answer_redacted IS NOT NULL AND answered_by IS NOT NULL AND "
            "answered_at IS NOT NULL)",
            name="answered",
        ),
        CheckConstraint("(status = 'escalated') <= (escalated_at IS NOT NULL)", name="escalated"),
        CheckConstraint("status IN ('open', 'answered', 'escalated', 'closed')", name="status"),
        CheckConstraint(
            "char_length(question_redacted) BETWEEN 1 AND 500 AND char_length(answer_redacted) "
            "BETWEEN 1 AND 2000",
            name="text",
        ),
        Index(
            "ix_knowledge_questions_inbox",
            "tenant_id",
            "routed_to",
            "status",
            "respond_by",
            postgresql_where=text("status IN ('open', 'escalated')"),
        ),
    )

    knowledge_gap_id: Mapped[uuid.UUID | None]
    asked_by: Mapped[uuid.UUID]
    agent_run_id: Mapped[uuid.UUID | None]
    question_redacted: Mapped[str]
    matched_document_id: Mapped[uuid.UUID | None]
    routed_to: Mapped[uuid.UUID]
    respond_by: Mapped[datetime]
    status: Mapped[str] = mapped_column(server_default=text("'open'"))
    escalated_at: Mapped[datetime | None]
    answer_redacted: Mapped[str | None]
    answered_by: Mapped[uuid.UUID | None]
    answered_at: Mapped[datetime | None]
    faq_version_id: Mapped[uuid.UUID | None]


class AnswerFeedback(AppendOnlyRow, Base):
    """A staff member's rating of a staff-assistant answer, append-only (data LLD 3.9)."""

    __tablename__ = "answer_feedback"
    __table_args__ = (
        UniqueConstraint("tenant_id", "id"),
        tenant_fk("agent_run_id", "agent_runs"),
        tenant_fk("staff_user_id", "staff_users"),
        CheckConstraint("cardinality(cited_version_ids) <= 50", name="cited_version_ids"),
        CheckConstraint("char_length(comment_redacted) BETWEEN 1 AND 500", name="text"),
        Index("ix_answer_feedback_run", "tenant_id", "agent_run_id"),
    )

    agent_run_id: Mapped[uuid.UUID]
    staff_user_id: Mapped[uuid.UUID]
    helpful: Mapped[bool]
    cited_version_ids: Mapped[list[uuid.UUID]] = mapped_column(
        ARRAY(Uuid()), server_default=text("'{}'::uuid[]")
    )
    comment_redacted: Mapped[str | None]
