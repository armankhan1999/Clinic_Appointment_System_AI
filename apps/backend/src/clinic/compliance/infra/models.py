"""Tables of the compliance context (data LLD 3.15), of revisions 0011 and 0012."""

import uuid
from datetime import datetime

from sqlalchemy import Boolean, CheckConstraint, Index, Integer, UniqueConstraint, func, text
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
