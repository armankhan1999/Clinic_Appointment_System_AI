"""Tables of the integration context (data LLD 3.14), created by tenant revision 0026: connector instances,
rotating credentials, mappings, sync runs and signed outbound webhooks. connector_types and the code systems
are platform tables.
"""

import uuid
from datetime import datetime
from typing import Any

from sqlalchemy import CheckConstraint, Index, SmallInteger, UniqueConstraint, func, text
from sqlalchemy.orm import Mapped, mapped_column

from clinic.db.models import Base
from clinic.db.profiles import MutableRow, mutable_keys, organisation_fk, tenant_fk


class Connector(MutableRow, Base):
    """A tenant's connector instance on a pinned adapter version (data LLD 3.14)."""

    __tablename__ = "connectors"
    __table_args__ = (
        *mutable_keys(),
        UniqueConstraint("tenant_id", "name"),
        tenant_fk("branch_id", "branches"),
        organisation_fk(),
        CheckConstraint("endpoint_url IS NULL OR endpoint_url LIKE 'https://%'", name="https"),
        CheckConstraint("connector_type_code ~ '^[a-z0-9_]{1,40}$'", name="connector_type_code"),
        CheckConstraint("environment IN ('sandbox', 'production')", name="environment"),
        CheckConstraint("octet_length(settings_doc::text) <= 65536", name="settings_doc"),
        CheckConstraint("octet_length(masters_doc::text) <= 65536", name="masters_doc"),
        CheckConstraint("octet_length(schedule_doc::text) <= 65536", name="schedule_doc"),
        CheckConstraint(
            "status IN ('draft', 'testing', 'active', 'paused', 'disabled', 'error')", name="status"
        ),
        CheckConstraint("circuit_state IN ('closed', 'open', 'half_open')", name="circuit_state"),
        CheckConstraint("mapping_version >= 1", name="mapping_version"),
        CheckConstraint(
            "char_length(adapter_version) BETWEEN 1 AND 40 AND char_length(name) BETWEEN 1 AND 120 "
            "AND char_length(endpoint_url) BETWEEN 9 AND 2048 AND char_length(last_error_code) "
            "BETWEEN 1 AND 100",
            name="text",
        ),
        Index("ix_connectors_status", "tenant_id", "status"),
    )

    connector_type_code: Mapped[str]
    adapter_version: Mapped[str]
    mapping_version: Mapped[int] = mapped_column(server_default=text("1"))
    name: Mapped[str]
    environment: Mapped[str]
    branch_id: Mapped[uuid.UUID | None]
    endpoint_url: Mapped[str | None]
    settings_doc: Mapped[dict[str, Any]] = mapped_column(
        server_default=text("'{\"schema_version\": 1}'::jsonb")
    )
    masters_doc: Mapped[dict[str, Any]] = mapped_column(
        server_default=text("'{\"schema_version\": 1}'::jsonb")
    )
    schedule_doc: Mapped[dict[str, Any]] = mapped_column(
        server_default=text("'{\"schema_version\": 1}'::jsonb")
    )
    status: Mapped[str] = mapped_column(server_default=text("'draft'"))
    circuit_state: Mapped[str] = mapped_column(server_default=text("'closed'"))
    last_success_at: Mapped[datetime | None]
    last_error_at: Mapped[datetime | None]
    last_error_code: Mapped[str | None]
    activated_at: Mapped[datetime | None]


class ConnectorCredential(MutableRow, Base):
    """A connector's secrets, versioned for rotation without downtime (data LLD 3.14)."""

    __tablename__ = "connector_credentials"
    __table_args__ = (
        *mutable_keys(),
        UniqueConstraint("tenant_id", "connector_id", "version_no", name="uq_connector_credentials_version"),
        tenant_fk("connector_id", "connectors", ondelete="CASCADE"),
        tenant_fk("rotated_by", "staff_users"),
        CheckConstraint(
            "kind IN ('client_secret', 'api_key', 'basic', 'certificate', 'db_password', 'sftp_key')",
            name="kind",
        ),
        CheckConstraint("status IN ('active', 'previous', 'retired')", name="status"),
        CheckConstraint("version_no >= 1", name="version_no"),
        CheckConstraint("enc_key_version >= 1", name="enc_key_version"),
        CheckConstraint("char_length(fingerprint) BETWEEN 1 AND 100", name="text"),
        Index(
            "ux_connector_credentials_active",
            "tenant_id",
            "connector_id",
            "kind",
            unique=True,
            postgresql_where=text("status = 'active'"),
        ),
    )

    connector_id: Mapped[uuid.UUID]
    version_no: Mapped[int]
    kind: Mapped[str]
    secret_ct: Mapped[bytes]
    enc_key_version: Mapped[int] = mapped_column(SmallInteger)
    fingerprint: Mapped[str]
    status: Mapped[str] = mapped_column(server_default=text("'active'"))
    retire_after: Mapped[datetime | None]
    tested_at: Mapped[datetime | None]
    rotated_by: Mapped[uuid.UUID | None]


class ConnectorMapping(MutableRow, Base):
    """Field and code mappings between the HIS and SlotSense AI (data LLD 3.14)."""

    __tablename__ = "connector_mappings"
    __table_args__ = (
        *mutable_keys(),
        UniqueConstraint(
            "tenant_id",
            "connector_id",
            "entity",
            "external_system",
            "external_code",
            name="uq_connector_mappings_external",
        ),
        tenant_fk("connector_id", "connectors", ondelete="CASCADE"),
        CheckConstraint(
            "validation_status IN ('not_applicable', 'validated', 'unvalidated') AND "
            "(validation_status = 'validated') = (code_system_version IS NOT NULL)",
            name="validation",
        ),
        CheckConstraint("internal_id IS NOT NULL OR internal_code IS NOT NULL", name="target"),
        CheckConstraint(
            "entity IN ('doctor', 'department', 'branch', 'schedule', 'visit_type', 'test', "
            "'tariff', 'payer', 'field')",
            name="entity",
        ),
        CheckConstraint("direction IN ('inbound', 'outbound', 'both')", name="direction"),
        CheckConstraint("status IN ('active', 'retired')", name="status"),
        CheckConstraint("octet_length(content_hash) = 32", name="content_hash"),
        CheckConstraint(
            "char_length(external_system) BETWEEN 1 AND 200 AND char_length(external_code) BETWEEN "
            "1 AND 255 AND char_length(internal_code) BETWEEN 1 AND 255 AND "
            "char_length(code_system_version) BETWEEN 1 AND 100",
            name="text",
        ),
        Index(
            "ix_connector_mappings_internal",
            "tenant_id",
            "connector_id",
            "entity",
            "internal_id",
            postgresql_where=text("internal_id IS NOT NULL"),
        ),
    )

    connector_id: Mapped[uuid.UUID]
    entity: Mapped[str]
    external_system: Mapped[str]
    external_code: Mapped[str]
    internal_id: Mapped[uuid.UUID | None]
    internal_code: Mapped[str | None]
    direction: Mapped[str] = mapped_column(server_default=text("'both'"))
    status: Mapped[str] = mapped_column(server_default=text("'active'"))
    validated_at: Mapped[datetime | None]
    content_hash: Mapped[bytes | None]
    validation_status: Mapped[str] = mapped_column(server_default=text("'not_applicable'"))
    code_system_version: Mapped[str | None]
    last_synced_at: Mapped[datetime | None]


class SyncRun(MutableRow, Base):
    """One sync of one entity through one connector, counts only (data LLD 3.14)."""

    __tablename__ = "sync_runs"
    __table_args__ = (
        *mutable_keys(),
        tenant_fk("connector_id", "connectors"),
        CheckConstraint("(source_object_key IS NULL) = (file_sha256 IS NULL)", name="file"),
        CheckConstraint(
            "entity IN ('doctors', 'schedules', 'slots', 'patients', 'tariffs', 'reports')", name="entity"
        ),
        CheckConstraint("trigger IN ('schedule', 'manual', 'inbound', 'import')", name="trigger"),
        CheckConstraint(
            "status IN ('queued', 'running', 'succeeded', 'partial', 'failed', 'cancelled')", name="status"
        ),
        CheckConstraint("octet_length(counts_doc::text) <= 65536", name="counts_doc"),
        CheckConstraint("octet_length(cursor_doc::text) <= 65536", name="cursor_doc"),
        CheckConstraint("octet_length(file_sha256) = 32", name="file_sha256"),
        CheckConstraint("lag_seconds >= 0", name="lag_seconds"),
        CheckConstraint(
            "char_length(error_code) BETWEEN 1 AND 100 AND char_length(errors_object_key) BETWEEN 1 "
            "AND 1024 AND char_length(source_object_key) BETWEEN 1 AND 1024",
            name="text",
        ),
        Index(
            "ix_sync_runs_file",
            "tenant_id",
            "connector_id",
            "file_sha256",
            postgresql_where=text("file_sha256 IS NOT NULL"),
        ),
        Index("ix_sync_runs_connector", "tenant_id", "connector_id", text("started_at DESC")),
    )

    connector_id: Mapped[uuid.UUID]
    entity: Mapped[str]
    trigger: Mapped[str]
    dry_run: Mapped[bool] = mapped_column(server_default=text("false"))
    status: Mapped[str] = mapped_column(server_default=text("'queued'"))
    started_at: Mapped[datetime | None]
    finished_at: Mapped[datetime | None]
    counts_doc: Mapped[dict[str, Any]] = mapped_column(server_default=text("'{}'::jsonb"))
    cursor_doc: Mapped[dict[str, Any] | None]
    lag_seconds: Mapped[int | None]
    error_code: Mapped[str | None]
    errors_object_key: Mapped[str | None]
    source_object_key: Mapped[str | None]
    file_sha256: Mapped[bytes | None]


class OutboundWebhookSubscription(MutableRow, Base):
    """A hospital system subscribed to events by signed webhook (data LLD 3.14)."""

    __tablename__ = "outbound_webhook_subscriptions"
    __table_args__ = (
        *mutable_keys(),
        tenant_fk("fields_approved_by", "staff_users"),
        organisation_fk(),
        CheckConstraint("url LIKE 'https://%'", name="https"),
        CheckConstraint(
            "(previous_secret_ct IS NULL) = (previous_secret_expires_at IS NULL)", name="rotation"
        ),
        CheckConstraint(
            "approved_fields_doc IS NULL OR (fields_approved_by IS NOT NULL AND fields_approved_at "
            "IS NOT NULL)",
            name="fields",
        ),
        CheckConstraint("cardinality(event_types) BETWEEN 1 AND 50", name="event_types"),
        CheckConstraint("octet_length(approved_fields_doc::text) <= 65536", name="approved_fields_doc"),
        CheckConstraint("status IN ('active', 'paused', 'disabled')", name="status"),
        CheckConstraint("consecutive_failures >= 0", name="consecutive_failures"),
        CheckConstraint("enc_key_version >= 1", name="enc_key_version"),
        CheckConstraint(
            "char_length(name) BETWEEN 1 AND 120 AND char_length(url) BETWEEN 9 AND 2048 AND "
            "char_length(disabled_reason) BETWEEN 1 AND 500",
            name="text",
        ),
    )

    name: Mapped[str]
    url: Mapped[str]
    event_types: Mapped[list[str]]
    secret_ct: Mapped[bytes]
    previous_secret_ct: Mapped[bytes | None]
    previous_secret_expires_at: Mapped[datetime | None]
    enc_key_version: Mapped[int] = mapped_column(SmallInteger)
    approved_fields_doc: Mapped[dict[str, Any] | None]
    fields_approved_by: Mapped[uuid.UUID | None]
    fields_approved_at: Mapped[datetime | None]
    status: Mapped[str] = mapped_column(server_default=text("'active'"))
    consecutive_failures: Mapped[int] = mapped_column(server_default=text("0"))
    disabled_reason: Mapped[str | None]


class OutboundWebhookDelivery(MutableRow, Base):
    """One event delivered, or being retried, to one subscription (data LLD 3.14)."""

    __tablename__ = "outbound_webhook_deliveries"
    __table_args__ = (
        *mutable_keys(),
        UniqueConstraint(
            "tenant_id", "subscription_id", "outbox_event_id", name="uq_outbound_webhook_deliveries_once"
        ),
        tenant_fk("subscription_id", "outbound_webhook_subscriptions"),
        tenant_fk("outbox_event_id", "outbox_events"),
        CheckConstraint("status IN ('pending', 'delivered', 'failed', 'dead')", name="status"),
        CheckConstraint("attempts >= 0 AND last_status_code BETWEEN 100 AND 599", name="numbers"),
        CheckConstraint(
            "char_length(event_type) BETWEEN 1 AND 100 AND char_length(last_error) BETWEEN 1 AND 200",
            name="text",
        ),
        Index(
            "ix_outbound_webhook_deliveries_due",
            "next_attempt_at",
            postgresql_where=text("status = 'pending'"),
        ),
    )

    subscription_id: Mapped[uuid.UUID]
    outbox_event_id: Mapped[uuid.UUID]
    event_type: Mapped[str]
    status: Mapped[str] = mapped_column(server_default=text("'pending'"))
    attempts: Mapped[int] = mapped_column(SmallInteger, server_default=text("0"))
    next_attempt_at: Mapped[datetime] = mapped_column(server_default=func.now())
    last_status_code: Mapped[int | None] = mapped_column(SmallInteger)
    last_error: Mapped[str | None]
    delivered_at: Mapped[datetime | None]
