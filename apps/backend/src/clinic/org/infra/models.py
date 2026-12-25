"""Tables of the organisation context (data LLD 3.4), created by tenant revision 0011.

Doctors, their rosters and leaves are Phase 1's `clinic.db.models`. Not described here, because Alembic does
not compare them: the exclusion constraint `ex_fee_schedules_no_overlap`, and the triggers that keep an
emergency department from asking for payment to confirm.
"""

import uuid
from datetime import date, datetime, time
from decimal import Decimal

from sqlalchemy import (
    CHAR,
    BigInteger,
    CheckConstraint,
    Date,
    Index,
    Numeric,
    SmallInteger,
    Time,
    UniqueConstraint,
    func,
    text,
)
from sqlalchemy.orm import Mapped, mapped_column

from clinic.db.models import Base
from clinic.db.profiles import MutableRow, mutable_keys, organisation_fk, tenant_fk, tenant_id_column


class Branch(MutableRow, Base):
    """A site of the tenant. `main` is tenant 1's Phase 1 clinic, the only branch that may lack a city, state
    and PIN code: Phase 1 kept one free-text address."""

    __tablename__ = "branches"
    __table_args__ = (
        *mutable_keys(),
        UniqueConstraint("tenant_id", "code"),
        organisation_fk(),
        Index(
            "ux_branches_tenant_external", "tenant_id", "external_id", unique=True,
            postgresql_where=text("external_id IS NOT NULL"),
        ),
        Index(
            "ux_branches_tenant_hfr", "tenant_id", "hfr_id", unique=True,
            postgresql_where=text("hfr_id IS NOT NULL"),
        ),
        CheckConstraint("code ~ '^[a-z0-9_]{2,20}$'", name="code"),
        CheckConstraint("kind IN ('hospital', 'clinic', 'satellite', 'diagnostic_centre')", name="kind"),
        CheckConstraint("status IN ('setup', 'active', 'inactive')", name="status"),
        CheckConstraint("slot_master IN ('slotsense', 'his')", name="slot_master"),
        CheckConstraint("price_master IN ('slotsense', 'his')", name="price_master"),
        CheckConstraint(
            "(city IS NOT NULL AND state_code IS NOT NULL AND pincode IS NOT NULL) "
            "OR id = '00000000-0000-7000-8000-000000000002'",
            name="location",
        ),
        CheckConstraint("state_code ~ '^[A-Z]{2}$'", name="state_code"),
        CheckConstraint("pincode ~ '^[1-9][0-9]{5}$'", name="pincode"),
        CheckConstraint("phone ~ '^\\+[1-9][0-9]{6,14}$'", name="phone"),
        CheckConstraint(
            "(latitude IS NULL) = (longitude IS NULL) AND (latitude IS NULL "
            "OR (latitude BETWEEN -90 AND 90 AND longitude BETWEEN -180 AND 180))",
            name="geo",
        ),
        CheckConstraint("map_url LIKE 'https://%' AND char_length(map_url) <= 2048", name="map_url"),
        CheckConstraint(
            "char_length(name) BETWEEN 1 AND 120 AND char_length(address) BETWEEN 1 AND 500 "
            "AND char_length(city) BETWEEN 1 AND 80 AND char_length(timezone) BETWEEN 1 AND 64 "
            "AND char_length(hfr_id) BETWEEN 1 AND 64 AND char_length(external_id) BETWEEN 1 AND 100 "
            "AND char_length(legal_entity_code) BETWEEN 1 AND 40",
            name="lengths",
        ),
    )  # fmt: skip

    code: Mapped[str]
    name: Mapped[str]
    kind: Mapped[str]
    hfr_id: Mapped[str | None]
    address: Mapped[str]
    city: Mapped[str | None]
    state_code: Mapped[str | None] = mapped_column(CHAR(2))
    pincode: Mapped[str | None]
    phone: Mapped[str]
    timezone: Mapped[str | None]
    status: Mapped[str] = mapped_column(server_default=text("'setup'"))
    patient_channels_paused: Mapped[bool] = mapped_column(server_default=text("false"))
    legal_entity_code: Mapped[str] = mapped_column(server_default=text("'default'"))
    slot_master: Mapped[str] = mapped_column(server_default=text("'slotsense'"))
    price_master: Mapped[str] = mapped_column(server_default=text("'slotsense'"))
    went_live_at: Mapped[datetime | None]
    latitude: Mapped[Decimal | None] = mapped_column(Numeric(9, 6))
    longitude: Mapped[Decimal | None] = mapped_column(Numeric(9, 6))
    map_url: Mapped[str | None]
    external_id: Mapped[str | None]


class Department(MutableRow, Base):
    """The tenant's department catalogue; a branch offers those it has a BranchDepartment for."""

    __tablename__ = "departments"
    __table_args__ = (
        *mutable_keys(),
        UniqueConstraint("tenant_id", "code"),
        organisation_fk(),
        CheckConstraint("code ~ '^[a-z0-9_]{2,40}$'", name="code"),
        CheckConstraint("specialty_code ~ '^[a-z0-9_]{1,40}$'", name="specialty_code"),
        CheckConstraint("char_length(name) BETWEEN 1 AND 120", name="name"),
        CheckConstraint("status IN ('active', 'inactive')", name="status"),
    )

    code: Mapped[str]
    name: Mapped[str]
    specialty_code: Mapped[str | None]
    is_emergency: Mapped[bool] = mapped_column(server_default=text("false"))
    status: Mapped[str] = mapped_column(server_default=text("'active'"))


class BranchDepartment(MutableRow, Base):
    """A department at a branch, with its switches for payment and video."""

    __tablename__ = "branch_departments"
    __table_args__ = (
        *mutable_keys(),
        UniqueConstraint("tenant_id", "branch_id", "department_id"),
        tenant_fk("branch_id", "branches"),
        tenant_fk("department_id", "departments"),
        CheckConstraint("status IN ('active', 'inactive')", name="status"),
        CheckConstraint("payment_hold_minutes BETWEEN 15 AND 30", name="hold"),
    )

    branch_id: Mapped[uuid.UUID]
    department_id: Mapped[uuid.UUID]
    status: Mapped[str] = mapped_column(server_default=text("'active'"))
    pay_to_confirm: Mapped[bool] = mapped_column(server_default=text("false"))
    video_enabled: Mapped[bool] = mapped_column(server_default=text("false"))
    payment_hold_minutes: Mapped[int | None] = mapped_column(SmallInteger)
    is_sensitive: Mapped[bool] = mapped_column(server_default=text("false"))


class DoctorBranch(Base):
    """A branch a doctor works at; a roster row needs one."""

    __tablename__ = "doctor_branches"
    __table_args__ = (
        UniqueConstraint("tenant_id", "doctor_id", "branch_id"),
        tenant_fk("doctor_id", "doctors", ondelete="CASCADE"),
        tenant_fk("branch_id", "branches"),
        CheckConstraint("status IN ('active', 'ended')", name="status"),
        # The transfer room's rule (E13-S03-AC2, D-96): no dot, so it cannot read as a link.
        CheckConstraint("room ~ '^[A-Za-z0-9][A-Za-z0-9 /-]{0,19}$'", name="room"),
        Index("ix_doctor_branches_tenant_branch", "tenant_id", "branch_id"),
    )

    tenant_id: Mapped[uuid.UUID] = tenant_id_column()
    doctor_id: Mapped[uuid.UUID] = mapped_column(primary_key=True)
    branch_id: Mapped[uuid.UUID] = mapped_column(primary_key=True)
    status: Mapped[str] = mapped_column(server_default=text("'active'"))
    created_at: Mapped[datetime] = mapped_column(server_default=func.now())
    room: Mapped[str | None]  # where the doctor sees patients here; Call next puts it on the token


class DoctorDepartment(Base):
    """A department a doctor belongs to; at most one is the primary one."""

    __tablename__ = "doctor_departments"
    __table_args__ = (
        tenant_fk("doctor_id", "doctors", ondelete="CASCADE"),
        tenant_fk("department_id", "departments", ondelete="CASCADE"),
        Index(
            "ux_doctor_departments_primary", "tenant_id", "doctor_id", unique=True,
            postgresql_where=text("is_primary"),
        ),
        Index("ix_doctor_departments_tenant_department", "tenant_id", "department_id"),
    )  # fmt: skip

    tenant_id: Mapped[uuid.UUID] = tenant_id_column()
    doctor_id: Mapped[uuid.UUID] = mapped_column(primary_key=True)
    department_id: Mapped[uuid.UUID] = mapped_column(primary_key=True)
    is_primary: Mapped[bool] = mapped_column(server_default=text("false"))
    created_at: Mapped[datetime] = mapped_column(server_default=func.now())


class Holiday(MutableRow, Base):
    """A closed or shortened day of one branch, or of every branch when `branch_id` is NULL."""

    __tablename__ = "holidays"
    __table_args__ = (
        *mutable_keys(),
        UniqueConstraint(
            "tenant_id",
            "branch_id",
            "holiday_date",
            name="uq_holidays_day",
            postgresql_nulls_not_distinct=True,
        ),
        organisation_fk(),
        tenant_fk("branch_id", "branches"),
        CheckConstraint("kind IN ('closed', 'reduced_hours')", name="kind"),
        CheckConstraint(
            "CASE WHEN kind = 'reduced_hours' THEN open_from IS NOT NULL AND open_to IS NOT NULL "
            "AND open_to > open_from ELSE open_from IS NULL AND open_to IS NULL END",
            name="hours",
        ),
        CheckConstraint("char_length(name) BETWEEN 1 AND 120", name="name"),
    )

    branch_id: Mapped[uuid.UUID | None]
    holiday_date: Mapped[date] = mapped_column(Date)
    name: Mapped[str]
    kind: Mapped[str] = mapped_column(server_default=text("'closed'"))
    open_from: Mapped[time | None] = mapped_column(Time)
    open_to: Mapped[time | None] = mapped_column(Time)


class FeeSchedule(MutableRow, Base):
    """The price of a visit type from a date, for a branch, department or doctor (NULL means every one).

    Validity periods of one scope never overlap; `effective_to` is the first day the price no longer holds."""

    __tablename__ = "fee_schedules"
    __table_args__ = (
        *mutable_keys(),
        tenant_fk("branch_id", "branches"),
        tenant_fk("department_id", "departments"),
        tenant_fk("doctor_id", "doctors"),
        CheckConstraint("visit_type IN ('new', 'follow_up', 'teleconsult', 'procedure')", name="visit_type"),
        CheckConstraint("source IN ('local', 'his')", name="source"),
        CheckConstraint(
            "fee_paise >= 0 AND tax_rate_bp BETWEEN 0 AND 10000 AND follow_up_window_days BETWEEN 1 AND 365",
            name="amounts",
        ),
        CheckConstraint("currency ~ '^[A-Z]{3}$'", name="currency"),
        CheckConstraint("effective_to > effective_from", name="validity"),
        Index(
            "ix_fee_schedules_lookup", "tenant_id", "visit_type", "branch_id", "doctor_id", "department_id",
            text("effective_from DESC"),
        ),
    )  # fmt: skip

    branch_id: Mapped[uuid.UUID | None]
    department_id: Mapped[uuid.UUID | None]
    doctor_id: Mapped[uuid.UUID | None]
    visit_type: Mapped[str]
    fee_paise: Mapped[int] = mapped_column(BigInteger)
    currency: Mapped[str] = mapped_column(CHAR(3), server_default=text("'INR'"))
    tax_rate_bp: Mapped[int] = mapped_column(SmallInteger, server_default=text("0"))
    follow_up_window_days: Mapped[int | None] = mapped_column(SmallInteger)
    effective_from: Mapped[date] = mapped_column(Date)
    effective_to: Mapped[date | None] = mapped_column(Date)
    source: Mapped[str] = mapped_column(server_default=text("'local'"))
    synced_at: Mapped[datetime | None]
