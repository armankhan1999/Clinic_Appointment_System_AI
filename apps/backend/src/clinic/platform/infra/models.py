"""Tenant tables the platform context owns (data LLD 3.4), created by tenant revision 0011: settings,
branding, translations and onboarding. The tenant's settings row is Phase 1's
`clinic.db.models.ClinicSettings`.
"""

import uuid
from datetime import date, datetime
from typing import Any

from sqlalchemy import CheckConstraint, Date, FetchedValue, Index, Integer, UniqueConstraint, func, text
from sqlalchemy.orm import Mapped, mapped_column

from clinic.db.models import Base
from clinic.db.profiles import MutableRow, mutable_keys, organisation_fk, tenant_fk


class BranchSettings(MutableRow, Base):
    """A branch's overrides of the clinic settings: only the keys that differ."""

    __tablename__ = "branch_settings"
    __table_args__ = (
        *mutable_keys(),
        UniqueConstraint("tenant_id", "branch_id"),
        tenant_fk("branch_id", "branches", ondelete="CASCADE"),
        CheckConstraint(
            "jsonb_typeof(overrides_doc) = 'object' AND octet_length(overrides_doc::text) <= 65536",
            name="overrides_doc",
        ),
        CheckConstraint(
            "CASE WHEN jsonb_typeof(overrides_doc -> 'cutoff_minutes') = 'number' "
            "THEN (overrides_doc ->> 'cutoff_minutes')::numeric BETWEEN 0 AND 1440 "
            "ELSE (overrides_doc -> 'cutoff_minutes') IS NULL END",
            name="cutoff",
        ),
        CheckConstraint(
            "CASE WHEN jsonb_typeof(overrides_doc -> 'booking_window_days') = 'number' "
            "THEN (overrides_doc ->> 'booking_window_days')::numeric BETWEEN 1 AND 365 "
            "ELSE (overrides_doc -> 'booking_window_days') IS NULL END",
            name="window",
        ),
    )

    branch_id: Mapped[uuid.UUID]
    overrides_doc: Mapped[dict[str, Any]] = mapped_column(server_default=text("""'{"schema_version": 1}'"""))


class FeatureSwitch(MutableRow, Base):
    """A feature turned on or off for one branch, or for every branch when `branch_id` is NULL."""

    __tablename__ = "feature_switches"
    __table_args__ = (
        *mutable_keys(),
        UniqueConstraint(
            "tenant_id", "feature_code", "branch_id",
            name="uq_feature_switches_scope", postgresql_nulls_not_distinct=True,
        ),
        organisation_fk(),
        tenant_fk("branch_id", "branches"),
        CheckConstraint("char_length(feature_code) BETWEEN 1 AND 80", name="feature_code"),
        CheckConstraint("octet_length(config_doc::text) <= 65536", name="config_doc"),
    )  # fmt: skip

    feature_code: Mapped[str]
    branch_id: Mapped[uuid.UUID | None]
    enabled: Mapped[bool] = mapped_column(server_default=text("false"))
    config_doc: Mapped[dict[str, Any] | None]


class TenantBranding(Base):
    """The tenant's logo and colours; patients see them once an approver has checked the contrast."""

    __tablename__ = "tenant_branding"
    __table_args__ = (
        organisation_fk(),
        CheckConstraint("status IN ('draft', 'approved')", name="status"),
        CheckConstraint("primary_colour ~ '^#[0-9a-f]{6}$'", name="primary_colour"),
        CheckConstraint("accent_colour ~ '^#[0-9a-f]{6}$'", name="accent_colour"),
        CheckConstraint(
            "(logo_object_key IS NULL) = (logo_sha256 IS NULL) AND octet_length(logo_sha256) = 32 "
            "AND char_length(logo_object_key) BETWEEN 1 AND 1024",
            name="logo",
        ),
        CheckConstraint(
            "status <> 'approved' OR (approved_by IS NOT NULL AND contrast_checked_at IS NOT NULL)",
            name="approval",
        ),
        CheckConstraint("version >= 1", name="version"),
    )

    tenant_id: Mapped[uuid.UUID] = mapped_column(primary_key=True, server_default=FetchedValue())
    logo_object_key: Mapped[str | None]
    logo_sha256: Mapped[bytes | None]
    primary_colour: Mapped[str] = mapped_column(server_default=text("'#0b5cad'"))
    accent_colour: Mapped[str] = mapped_column(server_default=text("'#0f766e'"))
    contrast_checked_at: Mapped[datetime | None]
    status: Mapped[str] = mapped_column(server_default=text("'draft'"))
    approved_by: Mapped[uuid.UUID | None]
    updated_at: Mapped[datetime] = mapped_column(server_default=func.now(), onupdate=func.now())
    version: Mapped[int] = mapped_column(Integer, server_default=text("1"))


class TranslationString(MutableRow, Base):
    """A tenant's own wording of one message in one language; one approved text per message."""

    __tablename__ = "translation_strings"
    __table_args__ = (
        *mutable_keys(),
        organisation_fk(),
        CheckConstraint(
            "kind IN ('ui_override', 'message_phrase', 'medicine_phrase', 'answer')", name="kind"
        ),
        CheckConstraint("status IN ('draft', 'machine_draft', 'approved', 'retired')", name="status"),
        CheckConstraint("status <> 'approved' OR approved_by IS NOT NULL", name="approval"),
        # Revision 0027: an approved answer is approved by someone other than its author (E10-S12).
        CheckConstraint(
            "kind <> 'answer' OR status <> 'approved' OR approved_by IS DISTINCT FROM created_by",
            name="answer_approver",
        ),
        CheckConstraint(
            "char_length(message_key) BETWEEN 1 AND 200 AND char_length(locale) BETWEEN 2 AND 35 "
            "AND char_length(text_value) BETWEEN 1 AND 2000",
            name="lengths",
        ),
        Index(
            "ux_translation_strings_approved", "tenant_id", "kind", "message_key", "locale", unique=True,
            postgresql_where=text("status = 'approved'"),
        ),
    )  # fmt: skip

    kind: Mapped[str]
    message_key: Mapped[str]
    locale: Mapped[str]
    text_value: Mapped[str]
    status: Mapped[str] = mapped_column(server_default=text("'draft'"))
    approved_by: Mapped[uuid.UUID | None]
    approved_at: Mapped[datetime | None]


class OnboardingChecklistItem(MutableRow, Base):
    """One item of the go-live checklist of a branch, or of the tenant when `branch_id` is NULL."""

    __tablename__ = "onboarding_checklists"
    __table_args__ = (
        *mutable_keys(),
        UniqueConstraint(
            "tenant_id", "branch_id", "item_code",
            name="uq_onboarding_checklists_item", postgresql_nulls_not_distinct=True,
        ),
        organisation_fk(),
        tenant_fk("branch_id", "branches", ondelete="CASCADE"),
        CheckConstraint("status IN ('pending', 'done', 'blocked', 'waived')", name="status"),
        CheckConstraint(
            "char_length(item_code) BETWEEN 1 AND 80 AND char_length(detail) <= 500", name="lengths"
        ),
    )  # fmt: skip

    branch_id: Mapped[uuid.UUID | None]
    item_code: Mapped[str]
    status: Mapped[str] = mapped_column(server_default=text("'pending'"))
    detail: Mapped[str | None]
    due_date: Mapped[date | None] = mapped_column(Date)
    checked_at: Mapped[datetime | None]


class OnboardingImport(MutableRow, Base):
    """One import of master data, from upload to preview to apply."""

    __tablename__ = "onboarding_imports"
    __table_args__ = (
        *mutable_keys(),
        organisation_fk(),
        tenant_fk("sync_run_id", "sync_runs"),
        CheckConstraint(
            "kind IN ('branches', 'departments', 'doctors', 'schedules', 'fees', 'faq')", name="kind"
        ),
        CheckConstraint("source IN ('csv', 'connector')", name="source"),
        CheckConstraint(
            "status IN ('uploaded', 'validating', 'previewed', 'applied', 'failed', 'discarded')",
            name="status",
        ),
        CheckConstraint("octet_length(counts_doc::text) <= 65536", name="counts_doc"),
        CheckConstraint(
            "char_length(object_key) BETWEEN 1 AND 1024 "
            "AND char_length(errors_object_key) BETWEEN 1 AND 1024",
            name="object_keys",
        ),
    )

    kind: Mapped[str]
    source: Mapped[str]
    object_key: Mapped[str | None]
    sync_run_id: Mapped[uuid.UUID | None]
    status: Mapped[str] = mapped_column(server_default=text("'uploaded'"))
    counts_doc: Mapped[dict[str, Any]] = mapped_column(server_default=text("'{}'"))
    errors_object_key: Mapped[str | None]
    applied_by: Mapped[uuid.UUID | None]
    applied_at: Mapped[datetime | None]
