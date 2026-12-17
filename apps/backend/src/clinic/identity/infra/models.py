"""Tables of the identity context (data LLD 3.3), created by tenant revision 0010.

The staff account itself is Phase 1's `clinic.db.models.StaffUser`. Revision 0011 added the keys of the branch
and department columns; those of the account-holder columns come with 0013 (rule M-15).
"""

import uuid
from datetime import date, datetime
from typing import Any

from sqlalchemy import CheckConstraint, Date, Index, SmallInteger, UniqueConstraint, func, text
from sqlalchemy.dialects.postgresql import INET
from sqlalchemy.orm import Mapped, mapped_column

from clinic.db.models import Base
from clinic.db.profiles import (
    MutableRow,
    TenantRow,
    mutable_keys,
    organisation_fk,
    tenant_fk,
    tenant_id_column,
)


class Role(MutableRow, Base):
    """A tenant's role, seeded from platform.role_templates and editable by the tenant's admin."""

    __tablename__ = "roles"
    __table_args__ = (
        *mutable_keys(),
        UniqueConstraint("tenant_id", "code"),
        organisation_fk(),
        CheckConstraint("code ~ '^[a-z0-9_]{2,40}$'", name="code"),
        CheckConstraint(
            "char_length(name) BETWEEN 1 AND 80 AND char_length(description) <= 500 "
            "AND char_length(template_code) BETWEEN 1 AND 40",
            name="lengths",
        ),
    )

    code: Mapped[str]
    name: Mapped[str]
    description: Mapped[str] = mapped_column(server_default=text("''"))
    is_system: Mapped[bool] = mapped_column(server_default=text("false"))
    template_code: Mapped[str | None]


class RolePermission(Base):
    """One permission code a role grants; the service rejects codes outside the code catalogue."""

    __tablename__ = "role_permissions"
    __table_args__ = (
        tenant_fk("role_id", "roles", ondelete="CASCADE"),
        CheckConstraint(
            "permission_code ~ '^[a-z][a-z0-9_]*([.][a-z][a-z0-9_]*)+$' "
            "AND char_length(permission_code) <= 100",
            name="permission_code",
        ),
    )

    tenant_id: Mapped[uuid.UUID] = tenant_id_column()
    role_id: Mapped[uuid.UUID] = mapped_column(primary_key=True)
    permission_code: Mapped[str] = mapped_column(primary_key=True)
    created_at: Mapped[datetime] = mapped_column(server_default=func.now())


class IdpGroupMapping(MutableRow, Base):
    """The role and scope that a group of the tenant's own identity provider gives at sign-in."""

    __tablename__ = "idp_group_mappings"
    __table_args__ = (
        *mutable_keys(),
        UniqueConstraint(
            "tenant_id", "idp_connection_id", "group_name", "role_id", "branch_id", "department_id",
            name="uq_idp_group_mappings_scope", postgresql_nulls_not_distinct=True,
        ),
        tenant_fk("role_id", "roles"),
        tenant_fk("branch_id", "branches"),
        tenant_fk("department_id", "departments"),
        CheckConstraint("status IN ('active', 'disabled')", name="status"),
        CheckConstraint("char_length(group_name) BETWEEN 1 AND 256", name="group_name"),
        Index(
            "ix_idp_group_mappings_lookup", "tenant_id", "idp_connection_id", "group_name",
            postgresql_where=text("status = 'active'"),
        ),
    )  # fmt: skip

    # A platform.idp_connections row: another schema and, for a dedicated tenant, another database, so no key.
    idp_connection_id: Mapped[uuid.UUID]
    group_name: Mapped[str]
    role_id: Mapped[uuid.UUID]
    branch_id: Mapped[uuid.UUID | None]
    department_id: Mapped[uuid.UUID | None]
    status: Mapped[str] = mapped_column(server_default=text("'active'"))


class Membership(MutableRow, Base):
    """A role of a staff user for the whole tenant, one branch or one department (NULL means every one).

    Only rows with `idp_group_mapping_id` belong to the sign-in sync; an admin granted the others."""

    __tablename__ = "memberships"
    __table_args__ = (
        *mutable_keys(),
        UniqueConstraint(
            "tenant_id", "staff_user_id", "role_id", "branch_id", "department_id",
            name="uq_memberships_scope", postgresql_nulls_not_distinct=True,
        ),
        tenant_fk("staff_user_id", "staff_users"),
        tenant_fk("role_id", "roles"),
        tenant_fk("idp_group_mapping_id", "idp_group_mappings"),
        tenant_fk("branch_id", "branches"),
        tenant_fk("department_id", "departments"),
        CheckConstraint("status IN ('active', 'suspended', 'ended')", name="status"),
        Index(
            "ix_memberships_tenant_id_staff_user_id", "tenant_id", "staff_user_id",
            postgresql_where=text("status = 'active'"),
        ),
    )  # fmt: skip

    staff_user_id: Mapped[uuid.UUID]
    role_id: Mapped[uuid.UUID]
    branch_id: Mapped[uuid.UUID | None]
    department_id: Mapped[uuid.UUID | None]
    status: Mapped[str] = mapped_column(server_default=text("'active'"))
    valid_from: Mapped[datetime] = mapped_column(server_default=func.now())
    valid_to: Mapped[datetime | None]
    idp_group_mapping_id: Mapped[uuid.UUID | None]


class PatientSession(TenantRow, Base):
    """A session of the patient web app; the cookie holds the token, the row only its SHA-256."""

    __tablename__ = "patient_sessions"
    __table_args__ = (
        UniqueConstraint("tenant_id", "id"),
        UniqueConstraint("token_hash"),
        CheckConstraint("verified_by IN ('otp_sms', 'otp_whatsapp', 'channel_link')", name="verified_by"),
        CheckConstraint("octet_length(token_hash) = 32", name="token_hash"),
        CheckConstraint("char_length(user_agent) <= 300", name="user_agent"),
        tenant_fk("account_holder_id", "account_holders"),
        Index("ix_patient_sessions_expires_at", "expires_at"),
    )

    account_holder_id: Mapped[uuid.UUID]
    token_hash: Mapped[bytes]
    verified_by: Mapped[str]
    created_at: Mapped[datetime] = mapped_column(server_default=func.now())
    expires_at: Mapped[datetime]
    last_seen_at: Mapped[datetime] = mapped_column(server_default=func.now())
    step_up_at: Mapped[datetime | None]
    step_up_expires_at: Mapped[datetime | None]
    created_ip: Mapped[str | None] = mapped_column(INET)
    user_agent: Mapped[str | None]
    revoked_at: Mapped[datetime | None]


class OtpChallenge(TenantRow, Base):
    """A one-time code sent to a patient's phone. Neither the code nor the full number is stored."""

    __tablename__ = "otp_challenges"
    __table_args__ = (
        CheckConstraint("attempts BETWEEN 0 AND max_attempts", name="attempts"),
        CheckConstraint("channel IN ('sms', 'whatsapp')", name="channel"),
        CheckConstraint(
            "purpose IN ('patient_login', 'document_access', 'abha_link', 'erasure_confirm', "
            "'payment_step_up', 'profile_claim', 'family_consent', 'family_change')",
            name="purpose",
        ),
        CheckConstraint(
            "octet_length(destination_bidx) = 32 AND octet_length(code_hash) = 32 "
            "AND octet_length(salt) = 16",
            name="hashes",
        ),
        CheckConstraint("destination_last4 ~ '^[0-9]{4}$'", name="destination_last4"),
        tenant_fk("account_holder_id", "account_holders"),
        Index("ix_otp_challenges_destination", "tenant_id", "destination_bidx", text("created_at DESC")),
    )

    account_holder_id: Mapped[uuid.UUID | None]
    destination_bidx: Mapped[bytes]
    destination_last4: Mapped[str]
    channel: Mapped[str]
    purpose: Mapped[str]
    code_hash: Mapped[bytes]
    salt: Mapped[bytes]
    attempts: Mapped[int] = mapped_column(SmallInteger, server_default=text("0"))
    max_attempts: Mapped[int] = mapped_column(SmallInteger, server_default=text("3"))
    expires_at: Mapped[datetime]
    locked_until: Mapped[datetime | None]
    consumed_at: Mapped[datetime | None]
    created_ip: Mapped[str | None] = mapped_column(INET)
    created_at: Mapped[datetime] = mapped_column(server_default=func.now())


class StaffInvitation(MutableRow, Base):
    """A single-use link for a new staff member; consumed with one conditional UPDATE."""

    __tablename__ = "staff_invitations"
    __table_args__ = (
        *mutable_keys(),
        UniqueConstraint("token_hash"),
        tenant_fk("staff_user_id", "staff_users", ondelete="CASCADE"),
        CheckConstraint("octet_length(token_hash) = 32", name="token_hash"),
        CheckConstraint("email = lower(email) AND char_length(email) BETWEEN 3 AND 254", name="email"),
    )

    staff_user_id: Mapped[uuid.UUID]
    token_hash: Mapped[bytes]
    email: Mapped[str]
    expires_at: Mapped[datetime]
    consumed_at: Mapped[datetime | None]
    revoked_at: Mapped[datetime | None]


class AccessReview(MutableRow, Base):
    """A periodic access review of one branch, or of the tenant-wide roles (NULL)."""

    __tablename__ = "access_reviews"
    __table_args__ = (
        *mutable_keys(),
        UniqueConstraint(
            "tenant_id", "branch_id", "period_label",
            name="uq_access_reviews_scope", postgresql_nulls_not_distinct=True,
        ),
        tenant_fk("completed_by", "staff_users"),
        tenant_fk("branch_id", "branches"),
        CheckConstraint("status IN ('open', 'completed', 'overdue')", name="status"),
        CheckConstraint("char_length(period_label) BETWEEN 1 AND 40", name="period_label"),
    )  # fmt: skip

    branch_id: Mapped[uuid.UUID | None]
    period_label: Mapped[str]
    status: Mapped[str] = mapped_column(server_default=text("'open'"))
    due_date: Mapped[date] = mapped_column(Date)
    completed_by: Mapped[uuid.UUID | None]
    completed_at: Mapped[datetime | None]


class AccessReviewItem(MutableRow, Base):
    """One staff member's access as listed for a review, and the reviewer's decision."""

    __tablename__ = "access_review_items"
    __table_args__ = (
        *mutable_keys(),
        UniqueConstraint(
            "tenant_id", "access_review_id", "staff_user_id", name="uq_access_review_items_once"
        ),
        tenant_fk("access_review_id", "access_reviews", ondelete="CASCADE"),
        tenant_fk("staff_user_id", "staff_users"),
        tenant_fk("decided_by", "staff_users"),
        CheckConstraint("decision IN ('pending', 'confirmed', 'revoked', 'changed')", name="decision"),
        CheckConstraint("decided_by IS NULL OR decided_by <> staff_user_id", name="not_self"),
        CheckConstraint("octet_length(snapshot_doc::text) <= 65536", name="snapshot_doc"),
    )

    access_review_id: Mapped[uuid.UUID]
    staff_user_id: Mapped[uuid.UUID]
    snapshot_doc: Mapped[dict[str, Any]]
    decision: Mapped[str] = mapped_column(server_default=text("'pending'"))
    decided_by: Mapped[uuid.UUID | None]
    decided_at: Mapped[datetime | None]
