"""ORM models mirroring docs/architecture/database-design.md.

The Alembic migrations are the source of truth for the schema, including CHECK constraints,
the exclusion constraint, row-level security, grants and the audit trigger. These models carry
no schema name; the runtime schema is chosen with `schema_translate_map` (D-17).
`tests/integration/test_schema.py::test_models_match_the_migrated_schema` keeps both in step.

Every tenant table has tenant_id (data LLD 1.2). The database fills it from the transaction's tenant context
(clinic.current_tenant_id()).
"""

import uuid
from collections.abc import Callable
from datetime import date, datetime, time
from ipaddress import IPv4Address, IPv6Address
from typing import Any, ClassVar

from sqlalchemy import (
    ARRAY,
    BigInteger,
    Boolean,
    Constraint,
    Date,
    DateTime,
    FetchedValue,
    ForeignKey,
    ForeignKeyConstraint,
    Identity,
    Index,
    Integer,
    LargeBinary,
    MetaData,
    SmallInteger,
    Table,
    Text,
    Time,
    UniqueConstraint,
    Uuid,
    func,
    text,
)
from sqlalchemy.dialects.postgresql import INET, JSONB
from sqlalchemy.orm import DeclarativeBase, Mapped, declared_attr, mapped_column


def _reference_column(constraint: Constraint, _table: Table) -> str:
    """A composite key is named after its last column, the one that is not tenant_id (data LLD 1.1)."""
    if not isinstance(constraint, ForeignKeyConstraint):
        raise TypeError("reference_column names foreign keys only")
    return str(constraint.column_keys[-1])


NAMING_CONVENTION: dict[str, str | Callable[[Constraint, Table], str]] = {
    "reference_column": _reference_column,
    "ix": "ix_%(table_name)s_%(column_0_N_name)s",
    "uq": "uq_%(table_name)s_%(column_0_N_name)s",
    "fk": "fk_%(table_name)s_%(reference_column)s",
    "pk": "pk_%(table_name)s",
    "ck": "ck_%(table_name)s_%(constraint_name)s",
}


class Base(DeclarativeBase):
    metadata = MetaData(naming_convention=NAMING_CONVENTION)
    type_annotation_map: ClassVar[dict[Any, Any]] = {
        str: Text(),
        datetime: DateTime(timezone=True),
        uuid.UUID: Uuid(),
        dict[str, Any]: JSONB(),
        list[str]: ARRAY(Text()),
        bytes: LargeBinary(),
    }


def _uuid_pk() -> Mapped[uuid.UUID]:
    return mapped_column(primary_key=True, default=uuid.uuid7, server_default=text("gen_random_uuid()"))


def _created_at() -> Mapped[datetime]:
    return mapped_column(server_default=func.now())


def _updated_at() -> Mapped[datetime]:
    return mapped_column(server_default=func.now(), onupdate=func.now())


def _tenant_id() -> Mapped[uuid.UUID]:
    # FetchedValue: the ORM leaves the column out of INSERT and reads it back; the database fills it from the
    # transaction's tenant context (data LLD 2.4).
    return mapped_column(server_default=FetchedValue())


def _version() -> Mapped[int]:
    return mapped_column(Integer, server_default=text("1"))


def _tenant_fk(table: str, column: str, parent: str, ondelete: str | None = None) -> ForeignKeyConstraint:
    """(tenant_id, column) -> parent (tenant_id, id), named after the non-tenant column (data LLD 1.1;
    revision 0006)."""
    return ForeignKeyConstraint(
        ["tenant_id", column],
        [f"{parent}.tenant_id", f"{parent}.id"],
        name=f"fk_{table}_{column}",
        ondelete=ondelete,
    )


def _organisation_fk() -> ForeignKeyConstraint:
    """A root table's key to its tenant's organisations row (data LLD 4.3; revision 0006)."""
    return ForeignKeyConstraint(["tenant_id"], ["organisations.tenant_id"], ondelete="RESTRICT")


class StaffUser(Base):
    __tablename__ = "staff_users"
    __table_args__ = (
        UniqueConstraint("tenant_id", "id"),
        _organisation_fk(),
        # use_alter: doctors will name staff users too, and the two tables must still sort (revision 0011).
        ForeignKeyConstraint(
            ["tenant_id", "doctor_id"],
            ["doctors.tenant_id", "doctors.id"],
            name="fk_staff_users_doctor_id",
            ondelete="RESTRICT",
            use_alter=True,
        ),
        Index("ux_staff_users_tenant_username", "tenant_id", func.lower(text("username")), unique=True),
        Index(
            "ux_staff_users_tenant_cognito_sub",
            "tenant_id",
            "cognito_sub",
            unique=True,
            postgresql_where=text("cognito_sub IS NOT NULL"),
        ),
        Index(
            "ux_staff_users_tenant_email",
            "tenant_id",
            func.lower(text("email")),
            unique=True,
            postgresql_where=text("email IS NOT NULL"),
        ),
        Index(
            "ux_staff_users_tenant_doctor",
            "tenant_id",
            "doctor_id",
            unique=True,
            postgresql_where=text("doctor_id IS NOT NULL"),
        ),
        Index(
            "ux_staff_users_tenant_federated",
            "tenant_id",
            "federated_provider",
            "federated_subject",
            unique=True,
            postgresql_where=text("federated_subject IS NOT NULL"),
        ),
    )

    id: Mapped[uuid.UUID] = _uuid_pk()
    tenant_id: Mapped[uuid.UUID] = _tenant_id()
    # username, password_hash and role are Phase 1's sign-in; an account of revision 0010 can have none.
    username: Mapped[str | None]
    display_name: Mapped[str]
    password_hash: Mapped[str | None]
    role: Mapped[str | None]
    active: Mapped[bool] = mapped_column(Boolean, server_default=text("true"))
    failed_attempts: Mapped[int] = mapped_column(SmallInteger, server_default=text("0"))
    first_failed_at: Mapped[datetime | None]
    locked_until: Mapped[datetime | None]
    last_login_at: Mapped[datetime | None]
    cognito_sub: Mapped[str | None]
    email: Mapped[str | None]
    doctor_id: Mapped[uuid.UUID | None]
    preferred_locale: Mapped[str] = mapped_column(server_default=text("'en'"))
    invited_at: Mapped[datetime | None]
    mfa_factor: Mapped[str | None]
    mfa_enrolled_at: Mapped[datetime | None]
    work_phone: Mapped[str | None]
    work_phone_verified_at: Mapped[datetime | None]
    federated_provider: Mapped[str | None]
    federated_subject: Mapped[str | None]
    deprovisioned_at: Mapped[datetime | None]
    created_by: Mapped[uuid.UUID | None]
    updated_by: Mapped[uuid.UUID | None]
    created_at: Mapped[datetime] = _created_at()
    updated_at: Mapped[datetime] = _updated_at()
    version: Mapped[int] = _version()


class StaffSession(Base):
    __tablename__ = "staff_sessions"
    __table_args__ = (
        UniqueConstraint("tenant_id", "id"),
        _tenant_fk("staff_sessions", "staff_user_id", "staff_users", ondelete="CASCADE"),
        Index("ix_staff_sessions_staff_user_id", "staff_user_id"),
    )

    id: Mapped[uuid.UUID] = _uuid_pk()
    tenant_id: Mapped[uuid.UUID] = _tenant_id()
    staff_user_id: Mapped[uuid.UUID]
    token_hash: Mapped[bytes] = mapped_column(unique=True)
    created_at: Mapped[datetime] = _created_at()
    expires_at: Mapped[datetime]
    last_seen_at: Mapped[datetime] = mapped_column(server_default=func.now())
    revoked_at: Mapped[datetime | None]


class ClinicSettings(Base):
    __tablename__ = "clinic_settings"
    __table_args__ = (
        UniqueConstraint("tenant_id", "id"),
        _organisation_fk(),
        _tenant_fk("clinic_settings", "updated_by", "staff_users"),
    )

    @declared_attr.directive
    @classmethod
    def __mapper_args__(cls) -> dict[str, Any]:
        """The table's key is tenant_id since revision 0011. Phase 1 code asks for row 1, which is the
        tenant's own: each row has id 1 and row-level security shows no other (data LLD 3.4)."""
        return {"primary_key": ["id"]}

    id: Mapped[int] = mapped_column(SmallInteger, server_default=text("1"))
    tenant_id: Mapped[uuid.UUID] = mapped_column(primary_key=True, server_default=FetchedValue())
    clinic_name: Mapped[str]
    phone: Mapped[str]
    address: Mapped[str]
    staff_hours_text: Mapped[str]
    timezone: Mapped[str]
    emergency_number: Mapped[str]
    emergency_phrases: Mapped[list[str]] = mapped_column(server_default=text("'{}'::text[]"))
    cutoff_minutes: Mapped[int] = mapped_column(Integer, server_default=text("120"))
    booking_window_days: Mapped[int] = mapped_column(Integer, server_default=text("30"))
    max_upcoming_per_patient: Mapped[int] = mapped_column(Integer, server_default=text("3"))
    max_per_doctor_per_day: Mapped[int] = mapped_column(Integer, server_default=text("1"))
    morning_end: Mapped[time] = mapped_column(Time, server_default=text("'12:00'"))
    afternoon_end: Mapped[time] = mapped_column(Time, server_default=text("'17:00'"))
    default_locale: Mapped[str] = mapped_column(server_default=text("'en'"))
    enabled_locales: Mapped[list[str]] = mapped_column(server_default=text("'{en}'"))
    settings_doc: Mapped[dict[str, Any]] = mapped_column(server_default=text("""'{"schema_version": 1}'"""))
    updated_by: Mapped[uuid.UUID | None]
    updated_at: Mapped[datetime] = _updated_at()
    version: Mapped[int] = _version()


class Doctor(Base):
    __tablename__ = "doctors"
    __table_args__ = (
        UniqueConstraint("tenant_id", "id"),
        _organisation_fk(),
        _tenant_fk("doctors", "bio_approved_by", "staff_users", ondelete="RESTRICT"),
        _tenant_fk("doctors", "profile_submitted_by", "staff_users", ondelete="RESTRICT"),
        _tenant_fk("doctors", "profile_published_by", "staff_users", ondelete="RESTRICT"),
        _tenant_fk("doctors", "registration_checked_by", "staff_users", ondelete="RESTRICT"),
        _tenant_fk("doctors", "name_entered_by", "staff_users", ondelete="RESTRICT"),
        _tenant_fk("doctors", "registration_council_entered_by", "staff_users", ondelete="RESTRICT"),
        _tenant_fk("doctors", "registration_number_entered_by", "staff_users", ondelete="RESTRICT"),
        _tenant_fk("doctors", "hpr_id_entered_by", "staff_users", ondelete="RESTRICT"),
        Index("ix_doctors_tenant_id_active", "tenant_id", "active"),
        Index(
            "ux_doctors_tenant_hpr",
            "tenant_id",
            "hpr_id",
            unique=True,
            postgresql_where=text("hpr_id IS NOT NULL"),
        ),
        Index(
            "ux_doctors_tenant_slug",
            "tenant_id",
            "slug",
            unique=True,
            postgresql_where=text("slug IS NOT NULL"),
        ),
        Index(
            "ux_doctors_tenant_external",
            "tenant_id",
            "external_id",
            unique=True,
            postgresql_where=text("external_id IS NOT NULL"),
        ),
    )

    id: Mapped[uuid.UUID] = _uuid_pk()
    tenant_id: Mapped[uuid.UUID] = _tenant_id()
    name: Mapped[str]
    specialty: Mapped[str]
    active: Mapped[bool] = mapped_column(Boolean, server_default=text("true"))
    specialty_code: Mapped[str | None]
    hpr_id: Mapped[str | None]
    registration_council: Mapped[str | None]
    registration_number: Mapped[str | None]
    qualifications: Mapped[str | None]
    languages: Mapped[list[str]] = mapped_column(server_default=text("'{}'"))
    consult_modes: Mapped[list[str]] = mapped_column(server_default=text("'{in_person}'"))
    bio: Mapped[str | None]
    bio_status: Mapped[str] = mapped_column(server_default=text("'draft'"))
    bio_approved_by: Mapped[uuid.UUID | None]
    bio_approved_at: Mapped[datetime | None]
    bio_ai_assisted: Mapped[bool] = mapped_column(server_default=text("false"))
    # Revision 0045: when an AI bio draft was last issued; the mark follows only a bio saved after it.
    bio_draft_issued_at: Mapped[datetime | None]
    # Revision 0051: an edit removed the AI-assisted label since the last publish; the publisher sees it.
    bio_ai_unmarked_at: Mapped[datetime | None]
    photo_object_key: Mapped[str | None]
    profile_status: Mapped[str] = mapped_column(server_default=text("'draft'"))
    profile_submitted_by: Mapped[uuid.UUID | None]
    profile_submitted_at: Mapped[datetime | None]
    profile_published_by: Mapped[uuid.UUID | None]
    profile_published_at: Mapped[datetime | None]
    registration_checked_by: Mapped[uuid.UUID | None]
    registration_checked_at: Mapped[datetime | None]
    registration_check_register: Mapped[str | None]
    # Revision 0036 (E09-S01-AC1, AC3): who last entered the name and each registration value, and everyone
    # who edited the profile since it was last published. Neither may approve what they entered or edited.
    name_entered_by: Mapped[uuid.UUID | None]
    registration_council_entered_by: Mapped[uuid.UUID | None]
    registration_number_entered_by: Mapped[uuid.UUID | None]
    hpr_id_entered_by: Mapped[uuid.UUID | None]
    profile_editors: Mapped[list[uuid.UUID]] = mapped_column(
        ARRAY(Uuid()), server_default=text("'{}'::uuid[]")
    )
    slug: Mapped[str | None]
    roster_role: Mapped[str] = mapped_column(server_default=text("'consultant'"))
    video_follow_up_window_days: Mapped[int | None] = mapped_column(SmallInteger)
    external_id: Mapped[str | None]
    created_by: Mapped[uuid.UUID | None]
    updated_by: Mapped[uuid.UUID | None]
    created_at: Mapped[datetime] = _created_at()
    updated_at: Mapped[datetime] = _updated_at()
    version: Mapped[int] = _version()


class DoctorSchedule(Base):
    __tablename__ = "doctor_schedules"
    __table_args__ = (
        UniqueConstraint("tenant_id", "id"),
        _tenant_fk("doctor_schedules", "doctor_id", "doctors", ondelete="RESTRICT"),
        _tenant_fk("doctor_schedules", "branch_id", "branches", ondelete="RESTRICT"),
        _tenant_fk("doctor_schedules", "department_id", "departments", ondelete="RESTRICT"),
        # Only at a branch the doctor is linked to.
        ForeignKeyConstraint(
            ["tenant_id", "doctor_id", "branch_id"],
            ["doctor_branches.tenant_id", "doctor_branches.doctor_id", "doctor_branches.branch_id"],
            name="fk_doctor_schedules_doctor_branch",
            ondelete="RESTRICT",
        ),
        Index("ix_doctor_schedules_tenant_doctor_weekday", "tenant_id", "doctor_id", "weekday"),
        Index(
            "ux_doctor_schedules_tenant_external",
            "tenant_id",
            "external_id",
            unique=True,
            postgresql_where=text("external_id IS NOT NULL"),
        ),
    )

    id: Mapped[uuid.UUID] = _uuid_pk()
    tenant_id: Mapped[uuid.UUID] = _tenant_id()
    doctor_id: Mapped[uuid.UUID]
    weekday: Mapped[int] = mapped_column(SmallInteger)
    start_time: Mapped[time] = mapped_column(Time)
    end_time: Mapped[time] = mapped_column(Time)
    slot_minutes: Mapped[int] = mapped_column(SmallInteger, server_default=text("15"))
    branch_id: Mapped[uuid.UUID | None]
    department_id: Mapped[uuid.UUID | None]
    consult_mode: Mapped[str] = mapped_column(server_default=text("'in_person'"))
    valid_from: Mapped[date | None] = mapped_column(Date)
    valid_to: Mapped[date | None] = mapped_column(Date)
    source: Mapped[str] = mapped_column(server_default=text("'local'"))
    synced_at: Mapped[datetime | None]
    overbook_limit: Mapped[int] = mapped_column(SmallInteger, server_default=text("0"))
    external_id: Mapped[str | None]
    created_at: Mapped[datetime] = _created_at()
    updated_at: Mapped[datetime] = _updated_at()
    version: Mapped[int] = _version()


class DoctorLeave(Base):
    __tablename__ = "doctor_leaves"
    __table_args__ = (
        UniqueConstraint("tenant_id", "id"),
        _tenant_fk("doctor_leaves", "doctor_id", "doctors", ondelete="RESTRICT"),
        _tenant_fk("doctor_leaves", "branch_id", "branches", ondelete="RESTRICT"),
        _tenant_fk("doctor_leaves", "created_by", "staff_users"),
        Index(
            "ux_doctor_leaves_branch_day",  # revision 0032; branch_id NULL is the leave at every branch
            "tenant_id",
            "doctor_id",
            "leave_date",
            "branch_id",
            unique=True,
            postgresql_nulls_not_distinct=True,
            postgresql_where=text("from_time IS NULL"),
        ),
    )

    id: Mapped[uuid.UUID] = _uuid_pk()
    tenant_id: Mapped[uuid.UUID] = _tenant_id()
    doctor_id: Mapped[uuid.UUID]
    leave_date: Mapped[date] = mapped_column(Date)
    branch_id: Mapped[uuid.UUID | None]
    from_time: Mapped[time | None] = mapped_column(Time)
    to_time: Mapped[time | None] = mapped_column(Time)
    reason: Mapped[str] = mapped_column(server_default=text("''"))
    created_by: Mapped[uuid.UUID | None]
    created_at: Mapped[datetime] = _created_at()


class Patient(Base):
    __tablename__ = "patients"
    __table_args__ = (
        UniqueConstraint("tenant_id", "id"),
        _organisation_fk(),
        Index(
            "ux_patients_tenant_phone",
            "tenant_id",
            "phone",
            unique=True,
            postgresql_where=text("phone IS NOT NULL"),
        ),
        Index(
            "ux_patients_tenant_telegram",
            "tenant_id",
            "telegram_user_id",
            unique=True,
            postgresql_where=text("telegram_user_id IS NOT NULL"),
        ),
        _tenant_fk("patients", "merged_into_id", "patients", ondelete="RESTRICT"),
        # The duplicate guard, the search by number and the matcher's blocking keys (revision 0013).
        Index(
            "ix_patients_tenant_name_dob",
            "tenant_id",
            "record_group",
            func.lower(text("full_name")),
            "date_of_birth",
            postgresql_where=text("deleted_at IS NULL"),
        ),
        Index(
            "ix_patients_phone_bidx",
            "tenant_id",
            "phone_bidx",
            postgresql_where=text("phone_bidx IS NOT NULL"),
        ),
        Index(
            "ix_patients_match_dob",
            "tenant_id",
            "record_group",
            "date_of_birth",
            postgresql_where=text("deleted_at IS NULL"),
        ),
        Index(
            "ix_patients_match_phonetic",
            "tenant_id",
            "record_group",
            "name_phonetic",
            postgresql_where=text("deleted_at IS NULL AND name_phonetic IS NOT NULL"),
        ),
        Index(
            "ix_patients_match_pincode",
            "tenant_id",
            "record_group",
            "pincode",
            postgresql_where=text("deleted_at IS NULL AND pincode IS NOT NULL"),
        ),
        Index(
            "ix_patients_consent_review",
            "tenant_id",
            postgresql_where=text("consent_review_due_at IS NOT NULL"),
        ),
    )

    id: Mapped[uuid.UUID] = _uuid_pk()
    tenant_id: Mapped[uuid.UUID] = _tenant_id()
    telegram_user_id: Mapped[int | None] = mapped_column(BigInteger)
    phone: Mapped[str | None]
    # phone again, encrypted, with its blind index: written by the job backfill_account_holders (E06-S01-T03).
    phone_ct: Mapped[bytes | None]
    phone_bidx: Mapped[bytes | None]
    phone_last4: Mapped[str | None]
    enc_key_version: Mapped[int | None] = mapped_column(SmallInteger)
    bidx_key_version: Mapped[int | None] = mapped_column(SmallInteger)
    full_name: Mapped[str | None]
    name_phonetic: Mapped[str | None]
    name_translit: Mapped[str | None]
    date_of_birth: Mapped[date | None] = mapped_column(Date)
    sex: Mapped[str | None]
    pincode: Mapped[str | None]
    preferred_locale: Mapped[str | None]
    consent_at: Mapped[datetime | None]
    consent_source: Mapped[str | None]
    consent_review_due_at: Mapped[datetime | None]
    registered_via: Mapped[str]
    his_match_status: Mapped[str] = mapped_column(server_default=text("'none'"))
    abha_status: Mapped[str] = mapped_column(server_default=text("'none'"))
    record_group: Mapped[str] = mapped_column(server_default=text("'default'"))
    merged_into_id: Mapped[uuid.UUID | None]
    merged_at: Mapped[datetime | None]
    created_by: Mapped[uuid.UUID | None]
    updated_by: Mapped[uuid.UUID | None]
    created_at: Mapped[datetime] = _created_at()
    updated_at: Mapped[datetime] = _updated_at()
    deleted_at: Mapped[datetime | None]
    version: Mapped[int] = _version()


class Appointment(Base):
    __tablename__ = "appointments"
    __table_args__ = (
        UniqueConstraint("tenant_id", "id"),
        _tenant_fk("appointments", "patient_id", "patients", ondelete="RESTRICT"),
        _tenant_fk("appointments", "doctor_id", "doctors", ondelete="RESTRICT"),
        _tenant_fk("appointments", "rescheduled_from", "appointments"),
        _tenant_fk("appointments", "created_by_staff_id", "staff_users"),
        _tenant_fk("appointments", "attendance_marked_by", "staff_users"),
        _tenant_fk("appointments", "branch_id", "branches", ondelete="RESTRICT"),
        _tenant_fk("appointments", "department_id", "departments", ondelete="RESTRICT"),
        _tenant_fk("appointments", "booked_by_account_holder_id", "account_holders", ondelete="RESTRICT"),
        _tenant_fk("appointments", "fee_schedule_id", "fee_schedules", ondelete="RESTRICT"),
        _tenant_fk("appointments", "overbook_approved_by", "staff_users", ondelete="RESTRICT"),
        Index("ux_appointments_tenant_ref", "tenant_id", "ref", unique=True),
        # The double-booking guard, with the exclusion constraint ex_appointments_no_overlap (data LLD 4.7).
        Index(
            "ux_appointments_slot_active",
            "tenant_id",
            "doctor_id",
            "start_time",
            unique=True,
            postgresql_where=text(
                "status IN ('pending_payment', 'pending_his', 'booked', 'booked_pay_at_counter') "
                "AND NOT is_overbook"
            ),
        ),
        Index("ix_appointments_patient_id_status_start_time", "patient_id", "status", "start_time"),
        Index("ix_appointments_doctor_id_start_time", "doctor_id", "start_time"),
        Index(
            "ix_appointments_active_start",
            "tenant_id",
            "start_time",
            postgresql_where=text(
                "status IN ('pending_payment', 'pending_his', 'booked', 'booked_pay_at_counter')"
            ),
        ),
        Index("ix_appointments_branch_start", "tenant_id", "branch_id", "start_time"),
        # Revision 0034: one person's appointments at every branch, newest first (E01-S07-AC3).
        Index("ix_appointments_tenant_id_patient_id_start_time", "tenant_id", "patient_id", "start_time"),
        # Revision 0027: the future bookings of a branch, counted before it is deactivated (E01-S02-AC4).
        Index(
            "ix_appointments_tenant_id_branch_id_start_time",
            "tenant_id",
            "branch_id",
            "start_time",
            postgresql_where=text(
                "status IN ('pending_payment', 'pending_his', 'booked', 'booked_pay_at_counter')"
            ),
        ),
        Index(
            "ix_appointments_hold_expiry",
            "hold_expires_at",
            postgresql_where=text("status = 'pending_payment'"),
        ),
        Index(
            "ix_appointments_tenant_outcome",
            "tenant_id",
            "status",
            "start_time",
            postgresql_where=text("status IN ('completed', 'no_show')"),
        ),
    )

    id: Mapped[uuid.UUID] = _uuid_pk()
    tenant_id: Mapped[uuid.UUID] = _tenant_id()
    ref: Mapped[str] = mapped_column(
        server_default=text("format_appointment_ref(nextval('appointment_ref_seq'))")
    )
    patient_id: Mapped[uuid.UUID]
    doctor_id: Mapped[uuid.UUID]
    start_time: Mapped[datetime]
    end_time: Mapped[datetime]
    status: Mapped[str] = mapped_column(server_default=text("'booked'"))
    source: Mapped[str]
    rescheduled_from: Mapped[uuid.UUID | None]
    cancelled_at: Mapped[datetime | None]
    cancelled_by_kind: Mapped[str | None]
    cancel_reason: Mapped[str | None]
    patient_confirmed_at: Mapped[datetime | None]
    staff_attention_reason: Mapped[str | None]
    staff_attention_at: Mapped[datetime | None]
    created_by_staff_id: Mapped[uuid.UUID | None]
    attendance_marked_by: Mapped[uuid.UUID | None]
    attendance_marked_at: Mapped[datetime | None]
    branch_id: Mapped[uuid.UUID]
    department_id: Mapped[uuid.UUID | None]
    booked_by_account_holder_id: Mapped[uuid.UUID | None]
    visit_type: Mapped[str] = mapped_column(server_default=text("'new'"))
    consult_mode: Mapped[str] = mapped_column(server_default=text("'in_person'"))
    hold_expires_at: Mapped[datetime | None]
    fee_paise: Mapped[int | None] = mapped_column(BigInteger)
    fee_schedule_id: Mapped[uuid.UUID | None]
    is_overbook: Mapped[bool] = mapped_column(server_default=text("false"))
    overbook_approved_by: Mapped[uuid.UUID | None]
    overbook_reason: Mapped[str | None]
    his_appointment_id: Mapped[str | None]
    his_sync_status: Mapped[str] = mapped_column(server_default=text("'not_applicable'"))
    his_error_code: Mapped[str | None]
    booking_channel: Mapped[str | None]
    updated_by: Mapped[uuid.UUID | None]
    created_at: Mapped[datetime] = _created_at()
    updated_at: Mapped[datetime] = _updated_at()
    version: Mapped[int] = _version()


class Reminder(Base):
    __tablename__ = "reminders"
    __table_args__ = (
        UniqueConstraint("tenant_id", "id"),
        UniqueConstraint("appointment_id", "type"),
        _tenant_fk("reminders", "appointment_id", "appointments", ondelete="RESTRICT"),
        _tenant_fk("reminders", "notification_id", "notifications", ondelete="RESTRICT"),
        Index("ix_reminders_tenant_created", "tenant_id", "created_at"),
    )

    id: Mapped[uuid.UUID] = _uuid_pk()
    tenant_id: Mapped[uuid.UUID] = _tenant_id()
    appointment_id: Mapped[uuid.UUID]
    type: Mapped[str]
    status: Mapped[str] = mapped_column(server_default=text("'pending'"))
    attempts: Mapped[int] = mapped_column(SmallInteger, server_default=text("0"))
    last_error: Mapped[str | None]
    claimed_at: Mapped[datetime] = mapped_column(server_default=func.now())
    sent_at: Mapped[datetime | None]
    channel: Mapped[str | None]
    notification_id: Mapped[uuid.UUID | None]
    patient_action: Mapped[str | None]
    action_at: Mapped[datetime | None]
    created_at: Mapped[datetime] = _created_at()


class Notification(Base):
    __tablename__ = "notifications"
    __table_args__ = (
        UniqueConstraint("tenant_id", "id"),
        # Phase 1's rule of one cancellation notice per appointment; later kinds may repeat.
        Index(
            "ux_notifications_once",
            "tenant_id",
            "appointment_id",
            "kind",
            unique=True,
            postgresql_where=text("kind IN ('clinic_cancelled', 'doctor_leave')"),
        ),
        Index(
            "ux_notifications_idempotency",
            "tenant_id",
            "idempotency_key",
            unique=True,
            postgresql_where=text("idempotency_key IS NOT NULL"),
        ),
        _tenant_fk("notifications", "appointment_id", "appointments", ondelete="RESTRICT"),
        _tenant_fk("notifications", "patient_id", "patients", ondelete="RESTRICT"),
        _tenant_fk("notifications", "account_holder_id", "account_holders", ondelete="RESTRICT"),
        _tenant_fk("notifications", "staff_user_id", "staff_users", ondelete="RESTRICT"),
        _tenant_fk("notifications", "template_id", "message_templates", ondelete="RESTRICT"),
        Index(
            "ix_notifications_pending_next_attempt_at",
            "next_attempt_at",
            postgresql_where=text("status = 'pending'"),
        ),
    )

    id: Mapped[uuid.UUID] = _uuid_pk()
    tenant_id: Mapped[uuid.UUID] = _tenant_id()
    appointment_id: Mapped[uuid.UUID | None]
    patient_id: Mapped[uuid.UUID | None]
    account_holder_id: Mapped[uuid.UUID | None]
    staff_user_id: Mapped[uuid.UUID | None]
    kind: Mapped[str]
    reason: Mapped[str]
    status: Mapped[str] = mapped_column(server_default=text("'pending'"))
    attempts: Mapped[int] = mapped_column(SmallInteger, server_default=text("0"))
    next_attempt_at: Mapped[datetime] = mapped_column(server_default=func.now())
    last_error: Mapped[str | None]
    created_at: Mapped[datetime] = _created_at()
    sent_at: Mapped[datetime | None]
    channel: Mapped[str | None]
    fallback_chain: Mapped[list[str]] = mapped_column(server_default=text("'{whatsapp,sms}'::text[]"))
    template_id: Mapped[uuid.UUID | None]
    variables_ct: Mapped[bytes | None]
    enc_key_version: Mapped[int | None] = mapped_column(SmallInteger)
    message_id: Mapped[uuid.UUID | None]  # no foreign key: messages is partitioned
    idempotency_key: Mapped[str | None]
    urgency: Mapped[str] = mapped_column(server_default=text("'normal'"))
    not_before: Mapped[datetime | None]


class HandoffTicket(Base):
    __tablename__ = "handoff_tickets"
    __table_args__ = (
        UniqueConstraint("tenant_id", "id"),
        _tenant_fk("handoff_tickets", "patient_id", "patients", ondelete="RESTRICT"),
        _tenant_fk("handoff_tickets", "branch_id", "branches", ondelete="RESTRICT"),
        _tenant_fk("handoff_tickets", "resolved_by", "staff_users"),
        Index(
            "ux_handoff_tickets_open_per_patient",
            "tenant_id",
            "patient_id",
            unique=True,
            postgresql_where=text("status IN ('open', 'claimed') AND patient_id IS NOT NULL"),
        ),
        Index("ix_handoff_tickets_queue", "tenant_id", "work_queue_id", "status", "sla_due_at"),
        Index("ix_handoff_tickets_branch", "tenant_id", "branch_id", "status"),
        _tenant_fk("handoff_tickets", "conversation_id", "conversations", ondelete="RESTRICT"),
        _tenant_fk("handoff_tickets", "work_queue_id", "work_queues", ondelete="RESTRICT"),
        _tenant_fk("handoff_tickets", "assigned_staff_user_id", "staff_users", ondelete="RESTRICT"),
        _tenant_fk("handoff_tickets", "summary_id", "interaction_summaries", ondelete="RESTRICT"),
    )

    id: Mapped[uuid.UUID] = _uuid_pk()
    tenant_id: Mapped[uuid.UUID] = _tenant_id()
    patient_id: Mapped[uuid.UUID | None]
    conversation_id: Mapped[uuid.UUID | None]
    work_queue_id: Mapped[uuid.UUID | None]
    branch_id: Mapped[uuid.UUID | None]
    reason: Mapped[str]
    status: Mapped[str] = mapped_column(server_default=text("'open'"))
    priority: Mapped[str] = mapped_column(server_default=text("'normal'"))
    assigned_staff_user_id: Mapped[uuid.UUID | None]
    claimed_at: Mapped[datetime | None]
    sla_due_at: Mapped[datetime | None]
    sla_breached_at: Mapped[datetime | None]
    summary_id: Mapped[uuid.UUID | None]
    created_at: Mapped[datetime] = _created_at()
    resolved_by: Mapped[uuid.UUID | None]
    resolved_at: Mapped[datetime | None]
    version: Mapped[int] = _version()


class EmergencyAlert(Base):
    __tablename__ = "emergency_alerts"
    __table_args__ = (
        UniqueConstraint("tenant_id", "id"),
        _tenant_fk("emergency_alerts", "patient_id", "patients", ondelete="RESTRICT"),
        _tenant_fk("emergency_alerts", "branch_id", "branches", ondelete="RESTRICT"),
        _tenant_fk("emergency_alerts", "acknowledged_by", "staff_users"),
        _tenant_fk("emergency_alerts", "account_holder_id", "account_holders", ondelete="RESTRICT"),
        _tenant_fk("emergency_alerts", "conversation_id", "conversations", ondelete="RESTRICT"),
        _tenant_fk("emergency_alerts", "call_id", "calls", ondelete="RESTRICT"),
        Index(
            "ix_emergency_alerts_unacknowledged",
            "tenant_id",
            "created_at",
            postgresql_where=text("acknowledged_at IS NULL"),
        ),
    )

    id: Mapped[uuid.UUID] = _uuid_pk()
    tenant_id: Mapped[uuid.UUID] = _tenant_id()
    patient_id: Mapped[uuid.UUID | None]
    branch_id: Mapped[uuid.UUID | None]
    telegram_user_id: Mapped[int | None] = mapped_column(BigInteger)
    created_at: Mapped[datetime] = _created_at()
    acknowledged_by: Mapped[uuid.UUID | None]
    acknowledged_at: Mapped[datetime | None]
    account_holder_id: Mapped[uuid.UUID | None]
    conversation_id: Mapped[uuid.UUID | None]
    call_id: Mapped[uuid.UUID | None]
    trigger: Mapped[str] = mapped_column(server_default=text("'phrase_match'"))
    matched_phrase_code: Mapped[str | None]
    escalation_level: Mapped[int] = mapped_column(SmallInteger, server_default=text("0"))
    escalated_at: Mapped[datetime | None]


class ClinicInfo(Base):
    __tablename__ = "clinic_info"
    # The Phase 1 name, now per tenant, branch and language: services/admin.py maps it to "topic taken"
    # (rule M-10). Two answers without a branch are equal here.
    __table_args__ = (
        UniqueConstraint("tenant_id", "id"),
        UniqueConstraint(
            "tenant_id",
            "branch_id",
            "topic",
            "locale",
            name="uq_clinic_info_topic",
            postgresql_nulls_not_distinct=True,
        ),
        _organisation_fk(),
        _tenant_fk("clinic_info", "updated_by", "staff_users"),
        _tenant_fk("clinic_info", "branch_id", "branches", ondelete="RESTRICT"),
        _tenant_fk("clinic_info", "proposed_by", "staff_users", ondelete="RESTRICT"),
    )

    id: Mapped[uuid.UUID] = _uuid_pk()
    tenant_id: Mapped[uuid.UUID] = _tenant_id()
    topic: Mapped[str]
    aliases: Mapped[list[str]] = mapped_column(server_default=text("'{}'::text[]"))
    answer: Mapped[str]
    branch_id: Mapped[uuid.UUID | None]
    locale: Mapped[str] = mapped_column(server_default=text("'en'"))
    updated_by: Mapped[uuid.UUID | None]
    # Revision 0038: served only when approved; a new entry, or a change to an approved one's topic, aliases
    # or existence, waits for someone other than its proposer (E10-S12-AC4).
    status: Mapped[str] = mapped_column(server_default=text("'approved'"))
    pending_change: Mapped[dict[str, Any] | None] = mapped_column(JSONB)
    proposed_by: Mapped[uuid.UUID | None]
    created_at: Mapped[datetime] = _created_at()
    updated_at: Mapped[datetime] = _updated_at()
    version: Mapped[int] = _version()


class AuditLog(Base):
    __tablename__ = "audit_log"
    __table_args__ = (
        UniqueConstraint("tenant_id", "id"),
        Index("ix_audit_log_tenant_ts", "tenant_id", text("ts DESC")),
        Index("ix_audit_log_tenant_patient_ts", "tenant_id", "patient_id", text("ts DESC")),
        Index("ix_audit_log_tenant_entity", "tenant_id", "entity_type", "entity_id"),
    )

    id: Mapped[int] = mapped_column(BigInteger, Identity(always=True), primary_key=True)
    tenant_id: Mapped[uuid.UUID] = _tenant_id()
    ts: Mapped[datetime] = mapped_column(server_default=func.now())
    actor_type: Mapped[str]
    actor_id: Mapped[str | None]
    patient_id: Mapped[uuid.UUID | None]
    action: Mapped[str]
    args_json: Mapped[dict[str, Any]] = mapped_column(server_default=text("'{}'::jsonb"))
    result: Mapped[str]
    latency_ms: Mapped[int | None] = mapped_column(Integer)
    request_id: Mapped[str | None]
    entity_type: Mapped[str | None]
    entity_id: Mapped[str | None]
    branch_id: Mapped[uuid.UUID | None]
    before_hash: Mapped[bytes | None]
    after_hash: Mapped[bytes | None]
    ip: Mapped[IPv4Address | IPv6Address | None] = mapped_column(INET)
    user_agent: Mapped[str | None]


class LoginFailure(Base):
    """Lockout state for staff usernames that do not exist, keyed by a hash (migration 0003)."""

    __tablename__ = "login_failures"
    __table_args__ = (_organisation_fk(), Index("ix_login_failures_updated_at", "updated_at"))

    username_hash: Mapped[bytes] = mapped_column(primary_key=True)
    tenant_id: Mapped[uuid.UUID] = _tenant_id()
    failed_attempts: Mapped[int] = mapped_column(SmallInteger, server_default=text("0"))
    first_failed_at: Mapped[datetime | None]
    locked_until: Mapped[datetime | None]
    updated_at: Mapped[datetime] = mapped_column(server_default=func.now())


class Organisation(Base):
    """The tenant's root row in the tenant cluster (data LLD 3.4); its key is the tenant ID."""

    __tablename__ = "organisations"

    tenant_id: Mapped[uuid.UUID] = mapped_column(primary_key=True)
    legal_name: Mapped[str]
    display_name: Mapped[str]
    kind: Mapped[str]
    created_at: Mapped[datetime] = _created_at()
    updated_at: Mapped[datetime] = _updated_at()
    version: Mapped[int] = _version()


class TenantCounter(Base):
    """Per-tenant reference numbers (data LLD 3.4)."""

    __tablename__ = "tenant_counters"

    tenant_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("organisations.tenant_id", ondelete="RESTRICT"),
        primary_key=True,
        server_default=FetchedValue(),
    )
    counter: Mapped[str] = mapped_column(primary_key=True)
    prefix: Mapped[str]
    next_value: Mapped[int] = mapped_column(BigInteger, server_default=text("1"))
    updated_at: Mapped[datetime] = _updated_at()


class OutboxEvent(Base):
    """The transactional outbox (data LLD 3.17, ADR-208)."""

    __tablename__ = "outbox_events"
    __table_args__ = (
        UniqueConstraint("tenant_id", "id"),
        UniqueConstraint("tenant_id", "idempotency_key", name="uq_outbox_events_idempotency"),
        Index(
            "ix_outbox_events_unpublished", "next_attempt_at", postgresql_where=text("published_at IS NULL")
        ),
        # The relay's per-tenant batch (revision 0005, backend LLD 8.3).
        Index(
            "ix_outbox_events_tenant_unpublished",
            "tenant_id",
            "next_attempt_at",
            postgresql_where=text("published_at IS NULL"),
        ),
    )

    id: Mapped[uuid.UUID] = _uuid_pk()
    tenant_id: Mapped[uuid.UUID] = _tenant_id()
    event_type: Mapped[str]
    event_version: Mapped[int] = mapped_column(SmallInteger, server_default=text("1"))
    aggregate_type: Mapped[str]
    aggregate_id: Mapped[uuid.UUID]
    payload: Mapped[dict[str, Any]]
    idempotency_key: Mapped[str]
    fifo_group: Mapped[str | None]
    trace_context: Mapped[str | None]
    occurred_at: Mapped[datetime] = mapped_column(server_default=func.now())
    published_at: Mapped[datetime | None]
    attempts: Mapped[int] = mapped_column(SmallInteger, server_default=text("0"))
    next_attempt_at: Mapped[datetime] = mapped_column(server_default=func.now())
    last_error: Mapped[str | None]


class WebhookInbox(Base):
    """Every verified inbound webhook, deduplicated on the provider's event ID (data LLD 3.17, ADR-209)."""

    __tablename__ = "webhook_inbox"
    __table_args__ = (
        UniqueConstraint("tenant_id", "id"),
        UniqueConstraint(
            "tenant_id", "provider", "provider_event_id", name="uq_webhook_inbox_provider_event"
        ),
        Index(
            "ix_webhook_inbox_pending",
            "received_at",
            postgresql_where=text("status IN ('received', 'failed')"),
        ),
        Index("ix_webhook_inbox_purge", "purge_after", postgresql_where=text("payload_ct IS NOT NULL")),
        # A replayed payment body under another event id (E19-S03; revision 0042).
        Index("ix_webhook_inbox_payload", "tenant_id", "provider", "payload_sha256"),
    )

    id: Mapped[uuid.UUID] = _uuid_pk()
    tenant_id: Mapped[uuid.UUID] = _tenant_id()
    provider: Mapped[str]
    provider_event_id: Mapped[str]
    event_type: Mapped[str | None]
    received_at: Mapped[datetime] = mapped_column(server_default=func.now())
    payload_ct: Mapped[bytes | None]
    enc_key_version: Mapped[int | None] = mapped_column(SmallInteger)
    payload_sha256: Mapped[bytes]
    status: Mapped[str] = mapped_column(server_default=text("'received'"))
    attempts: Mapped[int] = mapped_column(SmallInteger, server_default=text("0"))
    processed_at: Mapped[datetime | None]
    last_error: Mapped[str | None]
    purge_after: Mapped[datetime]


class ConsumedEvent(Base):
    """Consumer-side deduplication of at-least-once delivery (data LLD 3.17)."""

    __tablename__ = "consumed_events"
    __table_args__ = (Index("ix_consumed_events_consumed_at", "consumed_at"),)

    consumer: Mapped[str] = mapped_column(primary_key=True)
    event_id: Mapped[uuid.UUID] = mapped_column(primary_key=True)
    tenant_id: Mapped[uuid.UUID] = _tenant_id()
    consumed_at: Mapped[datetime] = mapped_column(server_default=func.now())


class IdempotencyKey(Base):
    """Stored results of POST requests that carry an Idempotency-Key (data LLD 3.17, ADR-222)."""

    __tablename__ = "idempotency_keys"
    __table_args__ = (Index("ix_idempotency_keys_expires_at", "expires_at"),)

    tenant_id: Mapped[uuid.UUID] = mapped_column(primary_key=True, server_default=FetchedValue())
    scope: Mapped[str] = mapped_column(primary_key=True)
    key: Mapped[str] = mapped_column(primary_key=True)
    actor: Mapped[str]
    request_hash: Mapped[bytes]
    status: Mapped[str] = mapped_column(server_default=text("'in_progress'"))
    response_status: Mapped[int | None] = mapped_column(SmallInteger)
    response_ct: Mapped[bytes | None]
    enc_key_version: Mapped[int | None] = mapped_column(SmallInteger)
    resource_type: Mapped[str | None]
    resource_id: Mapped[uuid.UUID | None]
    created_at: Mapped[datetime] = _created_at()
    expires_at: Mapped[datetime]


class ScheduledJob(Base):
    """One-off timers fired once, oldest first (data LLD 3.17)."""

    __tablename__ = "scheduled_jobs"
    __table_args__ = (
        UniqueConstraint("tenant_id", "idempotency_key", name="uq_scheduled_jobs_idempotency"),
        Index("ix_scheduled_jobs_due", "due_at", postgresql_where=text("status = 'scheduled'")),
        Index("ix_scheduled_jobs_claimed", "claimed_at", postgresql_where=text("status = 'claimed'")),
    )

    id: Mapped[uuid.UUID] = _uuid_pk()
    tenant_id: Mapped[uuid.UUID] = _tenant_id()
    job_kind: Mapped[str]
    branch_id: Mapped[uuid.UUID | None]
    subject_type: Mapped[str]
    subject_id: Mapped[uuid.UUID]
    due_at: Mapped[datetime]
    idempotency_key: Mapped[str]
    status: Mapped[str] = mapped_column(server_default=text("'scheduled'"))
    claimed_at: Mapped[datetime | None]
    attempts: Mapped[int] = mapped_column(SmallInteger, server_default=text("0"))
    last_error: Mapped[str | None]


class DeadLetter(Base):
    """Messages that failed after their retries, kept for diagnosis and replay (data LLD 3.17, profile M)."""

    __tablename__ = "dead_letters"
    __table_args__ = (
        UniqueConstraint("tenant_id", "id"),
        UniqueConstraint("tenant_id", "source", "message_id", name="uq_dead_letters_message"),
        # Revision 0026, which creates connectors (rule M-15).
        _tenant_fk("dead_letters", "connector_id", "connectors", ondelete="RESTRICT"),
        Index(
            "ix_dead_letters_purge",
            "tenant_id",
            "first_failed_at",
            postgresql_where=text("held_until IS NULL"),
        ),
        Index(
            "ix_dead_letters_open",
            "tenant_id",
            "source",
            "first_failed_at",
            postgresql_where=text("status = 'open'"),
        ),
    )

    id: Mapped[uuid.UUID] = _uuid_pk()
    tenant_id: Mapped[uuid.UUID] = _tenant_id()
    source: Mapped[str]
    queue_name: Mapped[str | None]
    connector_id: Mapped[uuid.UUID | None]
    message_id: Mapped[str]
    payload_ct: Mapped[bytes]
    enc_key_version: Mapped[int] = mapped_column(SmallInteger)
    error_code: Mapped[str]
    error_class: Mapped[str] = mapped_column(server_default=text("'transient'"))
    error_detail: Mapped[str | None]
    correlation_id: Mapped[str | None]
    payload_object_key: Mapped[str | None]
    held_until: Mapped[datetime | None]
    held_by: Mapped[uuid.UUID | None]
    first_failed_at: Mapped[datetime]
    attempts: Mapped[int] = mapped_column(SmallInteger)
    status: Mapped[str] = mapped_column(server_default=text("'open'"))
    replayed_at: Mapped[datetime | None]
    replayed_by: Mapped[uuid.UUID | None]
    discard_reason: Mapped[str | None]
    created_at: Mapped[datetime] = _created_at()
    updated_at: Mapped[datetime] = _updated_at()
    created_by: Mapped[uuid.UUID | None]
    updated_by: Mapped[uuid.UUID | None]
    version: Mapped[int] = _version()
