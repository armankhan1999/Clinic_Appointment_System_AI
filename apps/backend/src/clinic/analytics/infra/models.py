"""Tables of the analytics context in the tenant schema (data LLD 3.16), created by tenant revision 0026: KPI
targets, branch groups and scheduled exports. The roll-ups live in the analytics schema of the run, which
this metadata does not map; the analytics service names that schema from the settings, as the platform
context does for its own schema.
"""

import uuid
from datetime import date, datetime, time
from decimal import Decimal
from typing import Any

from sqlalchemy import BigInteger, CheckConstraint, Index, Numeric, UniqueConstraint, func, text
from sqlalchemy.orm import Mapped, mapped_column

from clinic.db.models import Base
from clinic.db.profiles import MutableRow, mutable_keys, organisation_fk, tenant_fk, tenant_id_column


class KpiTarget(MutableRow, Base):
    """A KPI target, tenant-wide or per branch (data LLD 3.16)."""

    __tablename__ = "kpi_targets"
    __table_args__ = (
        *mutable_keys(),
        UniqueConstraint(
            "tenant_id",
            "kpi_code",
            "branch_id",
            "effective_from",
            name="uq_kpi_targets_scope",
            postgresql_nulls_not_distinct=True,
        ),
        tenant_fk("branch_id", "branches"),
        CheckConstraint("kpi_code ~ '^[a-z0-9_]{1,40}$'", name="kpi_code"),
        CheckConstraint("direction IN ('higher_is_better', 'lower_is_better')", name="direction"),
    )

    kpi_code: Mapped[str]
    branch_id: Mapped[uuid.UUID | None]
    target_value: Mapped[Decimal] = mapped_column(Numeric(12, 4))
    direction: Mapped[str]
    effective_from: Mapped[date]


class BranchGroup(MutableRow, Base):
    """A grouping of branches for league tables and chain views (data LLD 3.16)."""

    __tablename__ = "branch_groups"
    __table_args__ = (
        *mutable_keys(),
        UniqueConstraint("tenant_id", "name"),
        organisation_fk(),
        CheckConstraint("kind IN ('region', 'cluster', 'legal_entity', 'custom')", name="kind"),
        CheckConstraint("char_length(name) BETWEEN 1 AND 120", name="text"),
    )

    name: Mapped[str]
    kind: Mapped[str]


class BranchGroupMember(Base):
    """A branch in a group (data LLD 3.16)."""

    __tablename__ = "branch_group_members"
    __table_args__ = (
        tenant_fk("branch_group_id", "branch_groups", ondelete="CASCADE"),
        tenant_fk("branch_id", "branches", ondelete="CASCADE"),
    )

    tenant_id: Mapped[uuid.UUID] = tenant_id_column()
    branch_group_id: Mapped[uuid.UUID] = mapped_column(primary_key=True)
    branch_id: Mapped[uuid.UUID] = mapped_column(primary_key=True)
    created_at: Mapped[datetime] = mapped_column(server_default=func.now())


class ExportSchedule(MutableRow, Base):
    """A report sent on a schedule to named staff only (data LLD 3.16)."""

    __tablename__ = "export_schedules"
    __table_args__ = (
        *mutable_keys(),
        tenant_fk("owner_staff_user_id", "staff_users"),
        CheckConstraint("report_code ~ '^[a-z0-9_]{1,40}$'", name="report_code"),
        CheckConstraint("octet_length(params_doc::text) <= 65536", name="params_doc"),
        CheckConstraint("format IN ('csv', 'xlsx', 'pdf')", name="format"),
        CheckConstraint("frequency IN ('daily', 'weekly', 'monthly')", name="frequency"),
        CheckConstraint("status IN ('active', 'paused')", name="status"),
        CheckConstraint("char_length(name) BETWEEN 1 AND 120", name="text"),
    )

    name: Mapped[str]
    report_code: Mapped[str]
    params_doc: Mapped[dict[str, Any]] = mapped_column(
        server_default=text("'{\"schema_version\": 1}'::jsonb")
    )
    format: Mapped[str] = mapped_column(server_default=text("'csv'"))
    frequency: Mapped[str]
    run_at_local: Mapped[time] = mapped_column(server_default=text("'07:00'"))
    status: Mapped[str] = mapped_column(server_default=text("'active'"))
    owner_staff_user_id: Mapped[uuid.UUID]


class ExportRecipient(Base):
    """A named staff member who receives a scheduled export (data LLD 3.16)."""

    __tablename__ = "export_recipients"
    __table_args__ = (
        tenant_fk("export_schedule_id", "export_schedules", ondelete="CASCADE"),
        tenant_fk("staff_user_id", "staff_users", ondelete="CASCADE"),
    )

    tenant_id: Mapped[uuid.UUID] = tenant_id_column()
    export_schedule_id: Mapped[uuid.UUID] = mapped_column(primary_key=True)
    staff_user_id: Mapped[uuid.UUID] = mapped_column(primary_key=True)
    created_at: Mapped[datetime] = mapped_column(server_default=func.now())


class ExportJob(MutableRow, Base):
    """One export file and its state (data LLD 3.16)."""

    __tablename__ = "export_jobs"
    __table_args__ = (
        *mutable_keys(),
        tenant_fk("export_schedule_id", "export_schedules"),
        tenant_fk("requested_by", "staff_users"),
        tenant_fk("document_id", "documents"),
        CheckConstraint(
            "kind IN ('report', 'scheduled_report', 'rights_access', 'audit_export', 'tenant_data_export')",
            name="kind",
        ),
        CheckConstraint("report_code ~ '^[a-z0-9_]{1,40}$'", name="report_code"),
        CheckConstraint("octet_length(params_doc::text) <= 65536", name="params_doc"),
        CheckConstraint(
            "status IN ('queued', 'running', 'ready', 'delivered', 'failed', 'expired')", name="status"
        ),
        CheckConstraint("row_count >= 0 AND suppressed_cells >= 0", name="numbers"),
        Index("ix_export_jobs_status", "tenant_id", "status", "created_at"),
    )

    kind: Mapped[str]
    report_code: Mapped[str | None]
    export_schedule_id: Mapped[uuid.UUID | None]
    requested_by: Mapped[uuid.UUID | None]
    params_doc: Mapped[dict[str, Any]] = mapped_column(server_default=text("'{}'::jsonb"))
    status: Mapped[str] = mapped_column(server_default=text("'queued'"))
    document_id: Mapped[uuid.UUID | None]
    row_count: Mapped[int | None] = mapped_column(BigInteger)
    suppressed_cells: Mapped[int] = mapped_column(server_default=text("0"))
    expires_at: Mapped[datetime | None]
