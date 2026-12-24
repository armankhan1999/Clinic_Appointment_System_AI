"""Tables of the patients context (data LLD 3.5); `patients` itself is in clinic.db.models (Phase 1)."""

import uuid
from datetime import datetime
from decimal import Decimal
from typing import Any

from sqlalchemy import (
    BigInteger,
    Boolean,
    CheckConstraint,
    Index,
    Integer,
    Numeric,
    SmallInteger,
    UniqueConstraint,
    func,
    text,
)
from sqlalchemy.orm import Mapped, mapped_column

from clinic.db.models import Base
from clinic.db.profiles import AppendOnlyRow, MutableRow, mutable_keys, organisation_fk, tenant_fk


class AccountHolder(MutableRow, Base):
    """The contact who books (E06-S01): a verified phone number with its WhatsApp, Telegram and email
    identities. Contact values are encrypted; the blind indexes find them."""

    __tablename__ = "account_holders"
    __table_args__ = (
        *mutable_keys(),
        CheckConstraint(
            "preferred_channel IN ('whatsapp', 'telegram', 'sms', 'voice')", name="preferred_channel"
        ),
        CheckConstraint("status IN ('active', 'blocked', 'erased')", name="status"),
        CheckConstraint(
            "(phone_ct IS NULL) = (phone_bidx IS NULL) AND (phone_ct IS NULL) = (phone_last4 "
            "IS NULL) AND (phone_last4 IS NULL OR phone_last4 ~ '^[0-9]{4}$')",
            name="phone",
        ),
        CheckConstraint("(whatsapp_wa_id_ct IS NULL) = (whatsapp_wa_id_bidx IS NULL)", name="wa"),
        CheckConstraint(
            "(email_ct IS NULL) = (email_bidx IS NULL) AND (email_verified_at IS NULL OR "
            "email_ct IS NOT NULL)",
            name="email",
        ),
        CheckConstraint(
            "(status = 'erased') = (erased_at IS NOT NULL) AND (status = 'erased' OR "
            "phone_bidx IS NOT NULL OR telegram_user_id IS NOT NULL)",
            name="erased",
        ),
        CheckConstraint(
            "octet_length(phone_bidx) = 32 AND octet_length(whatsapp_wa_id_bidx) = 32 AND "
            "octet_length(email_bidx) = 32",
            name="bidx",
        ),
        CheckConstraint(
            "enc_key_version >= 1 AND bidx_key_version >= 1 AND ((phone_ct IS NULL AND "
            "whatsapp_wa_id_ct IS NULL AND email_ct IS NULL) OR (enc_key_version IS NOT NULL "
            "AND bidx_key_version IS NOT NULL))",
            name="key_versions",
        ),
        CheckConstraint(
            "char_length(display_name) BETWEEN 1 AND 120 AND char_length(preferred_locale) "
            "BETWEEN 2 AND 35 AND char_length(record_group) BETWEEN 1 AND 60",
            name="text",
        ),
        organisation_fk(),
        Index(
            "ux_account_holders_tenant_phone",
            "tenant_id",
            "record_group",
            "phone_bidx",
            unique=True,
            postgresql_where=text("phone_bidx IS NOT NULL"),
        ),
        Index(
            "ux_account_holders_tenant_wa",
            "tenant_id",
            "record_group",
            "whatsapp_wa_id_bidx",
            unique=True,
            postgresql_where=text("whatsapp_wa_id_bidx IS NOT NULL"),
        ),
        Index(
            "ix_account_holders_email",
            "tenant_id",
            "email_bidx",
            postgresql_where=text("email_bidx IS NOT NULL"),
        ),
        Index(
            "ux_account_holders_tenant_telegram",
            "tenant_id",
            "record_group",
            "telegram_user_id",
            unique=True,
            postgresql_where=text("telegram_user_id IS NOT NULL"),
        ),
    )

    phone_ct: Mapped[bytes | None]
    phone_bidx: Mapped[bytes | None]
    phone_last4: Mapped[str | None]
    phone_verified_at: Mapped[datetime | None]
    whatsapp_wa_id_ct: Mapped[bytes | None]
    whatsapp_wa_id_bidx: Mapped[bytes | None]
    telegram_user_id: Mapped[int | None] = mapped_column(BigInteger)
    email_ct: Mapped[bytes | None]
    email_bidx: Mapped[bytes | None]
    email_verified_at: Mapped[datetime | None]
    enc_key_version: Mapped[int | None] = mapped_column(SmallInteger)
    bidx_key_version: Mapped[int | None] = mapped_column(SmallInteger)
    display_name: Mapped[str | None]
    preferred_locale: Mapped[str] = mapped_column(server_default=text("'en'"))
    preferred_channel: Mapped[str] = mapped_column(server_default=text("'whatsapp'"))
    status: Mapped[str] = mapped_column(server_default=text("'active'"))
    erased_at: Mapped[datetime | None]
    record_group: Mapped[str] = mapped_column(server_default=text("'default'"))


class FamilyLink(MutableRow, Base):
    """Who an account holder may book for, and what they may see (E06-S02)."""

    __tablename__ = "family_links"
    __table_args__ = (
        *mutable_keys(),
        CheckConstraint(
            "relationship IN ('self', 'spouse', 'child', 'parent', 'sibling', 'grandparent', 'other')",
            name="relationship",
        ),
        CheckConstraint("status IN ('active', 'revoked')", name="status"),
        CheckConstraint("(status = 'revoked') = (revoked_at IS NOT NULL)", name="state"),
        CheckConstraint(
            "NOT can_view_documents OR consent_record_id IS NOT NULL OR is_guardian", name="document_access"
        ),
        CheckConstraint(
            "cardinality(document_scope) >= 1 AND document_scope <@ ARRAY['lab', 'radiology', "
            "'prescription', 'other']",
            name="document_scope",
        ),
        tenant_fk("account_holder_id", "account_holders"),
        tenant_fk("patient_id", "patients"),
        tenant_fk("consent_record_id", "consent_records"),
        Index(
            "ux_family_links_active",
            "tenant_id",
            "account_holder_id",
            "patient_id",
            unique=True,
            postgresql_where=text("status = 'active'"),
        ),
        Index(
            "ux_family_links_self",
            "tenant_id",
            "account_holder_id",
            unique=True,
            postgresql_where=text("relationship = 'self' AND status = 'active'"),
        ),
        Index("ix_family_links_tenant_patient", "tenant_id", "patient_id"),
    )

    account_holder_id: Mapped[uuid.UUID]
    patient_id: Mapped[uuid.UUID]
    relationship: Mapped[str]
    is_guardian: Mapped[bool] = mapped_column(Boolean, server_default=text("false"))
    can_book: Mapped[bool] = mapped_column(Boolean, server_default=text("true"))
    can_view_documents: Mapped[bool] = mapped_column(Boolean, server_default=text("false"))
    document_scope: Mapped[list[str] | None]
    access_expires_at: Mapped[datetime | None]
    can_view_history: Mapped[bool] = mapped_column(Boolean, server_default=text("false"))
    receives_reminders: Mapped[bool] = mapped_column(Boolean, server_default=text("true"))
    consent_record_id: Mapped[uuid.UUID | None]
    status: Mapped[str] = mapped_column(server_default=text("'active'"))
    verified_at: Mapped[datetime | None]
    revoked_at: Mapped[datetime | None]


class PersonIdentifier(MutableRow, Base):
    """A patient's hospital UHID, HIS ID or ABHA, encrypted and found through a blind index (E07-S03).
    Never an Aadhaar number."""

    __tablename__ = "person_identifiers"
    __table_args__ = (
        *mutable_keys(),
        CheckConstraint(
            "kind IN ('uhid', 'his_patient_id', 'abha_number', 'abha_address', 'legacy_mrn')", name="kind"
        ),
        CheckConstraint("status IN ('active', 'superseded', 'revoked')", name="status"),
        CheckConstraint(
            "verified_via IN ('abdm_otp', 'abdm_demographic', 'his_match', 'staff_document')",
            name="verified_via",
        ),
        CheckConstraint("kind NOT IN ('abha_number', 'abha_address') OR issuer = 'abdm'", name="issuer"),
        CheckConstraint("octet_length(value_bidx) = 32", name="bidx"),
        CheckConstraint("enc_key_version >= 1 AND bidx_key_version >= 1", name="key_versions"),
        CheckConstraint(
            "char_length(issuer) BETWEEN 1 AND 60 AND char_length(value_last4) BETWEEN 1 AND 4", name="text"
        ),
        tenant_fk("patient_id", "patients"),
        Index(
            "ux_person_identifiers_value",
            "tenant_id",
            "kind",
            "issuer",
            "value_bidx",
            unique=True,
            postgresql_where=text("status = 'active'"),
        ),
        Index("ix_person_identifiers_tenant_patient", "tenant_id", "patient_id"),
    )

    patient_id: Mapped[uuid.UUID]
    kind: Mapped[str]
    issuer: Mapped[str]
    value_ct: Mapped[bytes]
    value_bidx: Mapped[bytes]
    value_last4: Mapped[str]
    enc_key_version: Mapped[int] = mapped_column(SmallInteger)
    bidx_key_version: Mapped[int] = mapped_column(SmallInteger)
    status: Mapped[str] = mapped_column(server_default=text("'active'"))
    verified_at: Mapped[datetime | None]
    verified_via: Mapped[str | None]


class AbdmTransaction(MutableRow, Base):
    """One exchange with the ABDM gateway: request IDs, outcome and timing, never the profile (E08)."""

    __tablename__ = "abdm_transactions"
    __table_args__ = (
        *mutable_keys(),
        CheckConstraint(
            "kind IN ('abha_verify_otp', 'abha_verify_demographic', 'abha_create', "
            "'scan_share', 'care_context_link', 'consent_request', 'data_transfer')",
            name="kind",
        ),
        CheckConstraint(
            "status IN ('started', 'otp_sent', 'succeeded', 'failed', 'timed_out', 'abdm_unavailable')",
            name="status",
        ),
        CheckConstraint("response_ms >= 0", name="response_ms"),
        CheckConstraint(
            "char_length(gateway_txn_id) BETWEEN 1 AND 120 AND char_length(error_code) BETWEEN 1 AND 60",
            name="text",
        ),
        tenant_fk("patient_id", "patients"),
        tenant_fk("account_holder_id", "account_holders"),
        tenant_fk("branch_id", "branches"),
        Index("ux_abdm_transactions_request", "tenant_id", "request_id", unique=True),
        Index("ix_abdm_transactions_kind_started", "tenant_id", "kind", "started_at"),
    )

    branch_id: Mapped[uuid.UUID | None]
    kind: Mapped[str]
    patient_id: Mapped[uuid.UUID | None]
    account_holder_id: Mapped[uuid.UUID | None]
    request_id: Mapped[uuid.UUID]
    gateway_txn_id: Mapped[str | None]
    status: Mapped[str] = mapped_column(server_default=text("'started'"))
    error_code: Mapped[str | None]
    started_at: Mapped[datetime] = mapped_column(server_default=func.now())
    completed_at: Mapped[datetime | None]
    response_ms: Mapped[int | None] = mapped_column(Integer)


class IdentityVerification(AppendOnlyRow, Base):
    """Evidence of one identity check, as matched fields and scores without the values (E07)."""

    __tablename__ = "identity_verifications"
    __table_args__ = (
        UniqueConstraint("tenant_id", "id"),
        CheckConstraint(
            "method IN ('name_dob_match', 'abha_otp', 'abha_demographic', 'his_match', "
            "'staff_document_check')",
            name="method",
        ),
        CheckConstraint("outcome IN ('passed', 'failed', 'partial')", name="outcome"),
        CheckConstraint("octet_length(evidence_doc::text) <= 65536", name="evidence_doc"),
        tenant_fk("patient_id", "patients"),
        tenant_fk("account_holder_id", "account_holders"),
        tenant_fk("abdm_transaction_id", "abdm_transactions"),
        Index("ix_identity_verifications_tenant_patient", "tenant_id", "patient_id", text("created_at DESC")),
    )

    patient_id: Mapped[uuid.UUID]
    account_holder_id: Mapped[uuid.UUID | None]
    method: Mapped[str]
    outcome: Mapped[str]
    performed_by: Mapped[uuid.UUID | None]
    abdm_transaction_id: Mapped[uuid.UUID | None]
    evidence_doc: Mapped[dict[str, Any]] = mapped_column(server_default=text("'{}'::jsonb"))


class MergeCandidate(MutableRow, Base):
    """A possible duplicate pair of patients waiting for staff review (E07-S05)."""

    __tablename__ = "merge_candidates"
    __table_args__ = (
        *mutable_keys(),
        UniqueConstraint("tenant_id", "patient_a_id", "patient_b_id", name="uq_merge_candidates_pair"),
        CheckConstraint("detected_by IN ('registration', 'nightly_job', 'his_sync')", name="detected_by"),
        CheckConstraint("status IN ('open', 'merged', 'not_duplicate', 'deferred')", name="status"),
        CheckConstraint("patient_a_id < patient_b_id", name="order"),
        CheckConstraint("status <> 'not_duplicate' OR suppressed_fields_hash IS NOT NULL", name="suppressed"),
        CheckConstraint("score BETWEEN 0 AND 1", name="score"),
        CheckConstraint(
            "cardinality(reasons) >= 1 AND reasons <@ ARRAY['name_dob_match', "
            "'same_account_holder', 'same_identifier', 'his_link']",
            name="reasons",
        ),
        CheckConstraint("octet_length(suppressed_fields_hash) = 32", name="hash"),
        CheckConstraint(
            "char_length(matcher_version) BETWEEN 1 AND 60 AND octet_length(field_scores_doc::text) <= 65536",
            name="text",
        ),
        tenant_fk("patient_a_id", "patients"),
        tenant_fk("patient_b_id", "patients"),
        Index(
            "ix_merge_candidates_open",
            "tenant_id",
            text("score DESC"),
            postgresql_where=text("status = 'open'"),
        ),
    )

    patient_a_id: Mapped[uuid.UUID]
    patient_b_id: Mapped[uuid.UUID]
    score: Mapped[Decimal] = mapped_column(Numeric(5, 4))
    reasons: Mapped[list[str]]
    detected_by: Mapped[str]
    status: Mapped[str] = mapped_column(server_default=text("'open'"))
    reviewed_by: Mapped[uuid.UUID | None]
    reviewed_at: Mapped[datetime | None]
    field_scores_doc: Mapped[dict[str, Any]] = mapped_column(server_default=text("'{}'::jsonb"))
    matcher_version: Mapped[str | None]
    suppressed_fields_hash: Mapped[bytes | None]


class MergeDecision(AppendOnlyRow, Base):
    """A merge, a not-a-duplicate decision or an unmerge, with the rows it re-pointed (E07-S06, E07-S07)."""

    __tablename__ = "merge_decisions"
    __table_args__ = (
        UniqueConstraint("tenant_id", "id"),
        CheckConstraint("decision IN ('merge', 'not_duplicate', 'unmerge')", name="decision"),
        CheckConstraint("(decision = 'unmerge') = (reverses_decision_id IS NOT NULL)", name="reversal"),
        CheckConstraint("survivor_patient_id <> merged_patient_id", name="patients"),
        CheckConstraint(
            "char_length(reason) BETWEEN 1 AND 500 AND octet_length(moved_doc::text) <= 1048576", name="text"
        ),
        tenant_fk("reverses_decision_id", "merge_decisions"),
        tenant_fk("merge_candidate_id", "merge_candidates"),
        tenant_fk("survivor_patient_id", "patients"),
        tenant_fk("merged_patient_id", "patients"),
        Index(
            "ux_merge_decisions_reversed",
            "tenant_id",
            "reverses_decision_id",
            unique=True,
            postgresql_where=text("reverses_decision_id IS NOT NULL"),
        ),
    )

    merge_candidate_id: Mapped[uuid.UUID | None]
    survivor_patient_id: Mapped[uuid.UUID]
    merged_patient_id: Mapped[uuid.UUID]
    decision: Mapped[str]
    decided_by: Mapped[uuid.UUID]
    reason: Mapped[str]
    moved_doc: Mapped[dict[str, Any]] = mapped_column(server_default=text("'{}'::jsonb"))
    reverses_decision_id: Mapped[uuid.UUID | None]


class PatientChangeRequest(MutableRow, Base):
    """A requested change of date of birth or identifier, waiting for the front desk (E06-S08)."""

    __tablename__ = "patient_change_requests"
    __table_args__ = (
        *mutable_keys(),
        CheckConstraint("status IN ('pending', 'approved', 'rejected')", name="status"),
        CheckConstraint(
            "field IN ('date_of_birth', 'identifier') AND (field = 'identifier') = "
            "(person_identifier_id IS NOT NULL)",
            name="field",
        ),
        CheckConstraint(
            "(status = 'pending') = (reviewed_by IS NULL AND reviewed_at IS NULL) AND (status "
            "<> 'rejected' OR reason IS NOT NULL)",
            name="review",
        ),
        CheckConstraint("enc_key_version >= 1", name="key_version"),
        CheckConstraint("char_length(reason) BETWEEN 1 AND 300", name="text"),
        tenant_fk("patient_id", "patients"),
        tenant_fk("person_identifier_id", "person_identifiers"),
        tenant_fk("requested_by", "account_holders"),
        tenant_fk("reviewed_by", "staff_users"),
        Index(
            "ux_patient_change_requests_pending",
            "tenant_id",
            "patient_id",
            "field",
            "person_identifier_id",
            unique=True,
            postgresql_nulls_not_distinct=True,
            postgresql_where=text("status = 'pending'"),
        ),
        Index(
            "ix_patient_change_requests_queue",
            "tenant_id",
            "created_at",
            postgresql_where=text("status = 'pending'"),
        ),
    )

    patient_id: Mapped[uuid.UUID]
    field: Mapped[str]
    person_identifier_id: Mapped[uuid.UUID | None]
    old_value_ct: Mapped[bytes | None]
    new_value_ct: Mapped[bytes]
    enc_key_version: Mapped[int] = mapped_column(SmallInteger)
    requested_by: Mapped[uuid.UUID]
    otp_verified_at: Mapped[datetime]
    status: Mapped[str] = mapped_column(server_default=text("'pending'"))
    reviewed_by: Mapped[uuid.UUID | None]
    reviewed_at: Mapped[datetime | None]
    reason: Mapped[str | None]


class ProfileClaim(MutableRow, Base):
    """An adult's claim of their own person, waiting out the dispute window (E06-S06, revision 0046). Its id
    is the claim's OTP challenge id; a claim refused after three mismatches has no person and waits for the
    front desk's review."""

    __tablename__ = "profile_claims"
    __table_args__ = (
        *mutable_keys(),
        CheckConstraint(
            "status IN ('pending', 'disputed', 'held', 'completed', 'cancelled', 'rejected', 'refused')",
            name="status",
        ),
        CheckConstraint("caregiver_notice IN ('none', 'queued', 'delivered')", name="caregiver_notice"),
        CheckConstraint(
            "(hold_reason IS NULL OR hold_reason IN ('caregivers_not_told', 'earlier_dispute', 'contested')) "
            "AND (status <> 'held' OR hold_reason IS NOT NULL)",
            name="hold",
        ),
        CheckConstraint(
            "(status = 'refused') = (patient_id IS NULL) AND (patient_id IS NULL) = (completes_at IS NULL)",
            name="subject",
        ),
        CheckConstraint(
            "(disputed_by IS NULL) = (disputed_at IS NULL) AND (status <> 'disputed' OR disputed_at IS NOT "
            "NULL)",
            name="dispute",
        ),
        CheckConstraint(
            "(reviewed_by IS NULL) = (reviewed_at IS NULL) AND (status <> 'rejected' OR (reviewed_by IS NOT "
            "NULL AND reason IS NOT NULL))",
            name="review",
        ),
        CheckConstraint(
            "(status IN ('completed', 'cancelled', 'rejected')) = (closed_at IS NOT NULL)", name="closed"
        ),
        CheckConstraint("char_length(reason) BETWEEN 1 AND 300", name="text"),
        tenant_fk("patient_id", "patients"),
        tenant_fk("claimant_id", "account_holders"),
        tenant_fk("disputed_by", "account_holders"),
        tenant_fk("reviewed_by", "staff_users"),
        Index(
            "ux_profile_claims_open_person",
            "tenant_id",
            "patient_id",
            unique=True,
            postgresql_where=text("status IN ('pending', 'disputed', 'held')"),
        ),
        Index(
            "ux_profile_claims_open_claimant",
            "tenant_id",
            "claimant_id",
            unique=True,
            postgresql_where=text("status IN ('pending', 'disputed', 'held')"),
        ),
        Index(
            "ix_profile_claims_due", "tenant_id", "completes_at", postgresql_where=text("status = 'pending'")
        ),
        Index(
            "ix_profile_claims_review",
            "tenant_id",
            "id",
            postgresql_where=text(
                "status IN ('disputed', 'held') OR (status = 'refused' AND reviewed_at IS NULL)"
            ),
        ),
    )

    patient_id: Mapped[uuid.UUID | None]
    claimant_id: Mapped[uuid.UUID]
    status: Mapped[str] = mapped_column(server_default=text("'pending'"))
    share_history: Mapped[bool] = mapped_column(Boolean, server_default=text("false"))
    caregiver_reminders: Mapped[bool] = mapped_column(Boolean, server_default=text("false"))
    notice_version_id: Mapped[uuid.UUID | None]
    completes_at: Mapped[datetime | None]
    disputed_by: Mapped[uuid.UUID | None]
    disputed_at: Mapped[datetime | None]
    reviewed_by: Mapped[uuid.UUID | None]
    reviewed_at: Mapped[datetime | None]
    reason: Mapped[str | None]
    closed_at: Mapped[datetime | None]
    # Revision 0049: the keyed hash of the matched name and birth date, whether a caregiver heard of the
    # claim, and why the desk must decide a claim nobody disputed.
    subject_bidx: Mapped[bytes | None]
    caregiver_notice: Mapped[str] = mapped_column(server_default=text("'none'"))
    hold_reason: Mapped[str | None]


class AbdmCounter(MutableRow, Base):
    """A registration counter with its Scan & Share QR code (E08-S01). Printing the QR freezes the code."""

    __tablename__ = "abdm_counters"
    __table_args__ = (
        *mutable_keys(),
        UniqueConstraint("tenant_id", "branch_id", "code", name="uq_abdm_counters_tenant_id_branch_id_code"),
        CheckConstraint("status IN ('active', 'inactive', 'retired')", name="status"),
        CheckConstraint("code ~ '^[A-Za-z0-9]{1,20}$'", name="code"),
        CheckConstraint("(status = 'retired') = (retired_at IS NOT NULL)", name="retired"),
        CheckConstraint("char_length(name) BETWEEN 1 AND 80", name="text"),
        tenant_fk("branch_id", "branches"),
    )

    branch_id: Mapped[uuid.UUID]
    code: Mapped[str]
    name: Mapped[str]
    status: Mapped[str] = mapped_column(server_default=text("'active'"))
    qr_issued_at: Mapped[datetime | None]
    retired_at: Mapped[datetime | None]


class ScanShareToken(MutableRow, Base):
    """The token a patient gets after scanning a counter's QR code (E08-S04)."""

    __tablename__ = "scan_share_tokens"
    __table_args__ = (
        *mutable_keys(),
        UniqueConstraint("tenant_id", "abdm_transaction_id", name="uq_scan_share_tokens_txn"),
        CheckConstraint("status IN ('issued', 'checked_in', 'expired')", name="status"),
        CheckConstraint(
            "on_share_status IN ('pending', 'acknowledged', 'missed') AND on_share_attempts >= 0",
            name="on_share",
        ),
        CheckConstraint(
            "enc_key_version >= 1 AND (profile_ct IS NULL OR enc_key_version IS NOT NULL)", name="key_version"
        ),
        CheckConstraint("char_length(token_label) BETWEEN 1 AND 20", name="text"),
        tenant_fk("abdm_counter_id", "abdm_counters"),
        tenant_fk("abdm_transaction_id", "abdm_transactions"),
        tenant_fk("patient_id", "patients"),
        tenant_fk("queue_token_id", "queue_tokens"),
        Index("ix_scan_share_tokens_counter", "tenant_id", "abdm_counter_id", "status"),
    )

    abdm_counter_id: Mapped[uuid.UUID]
    abdm_transaction_id: Mapped[uuid.UUID]
    patient_id: Mapped[uuid.UUID | None]
    token_label: Mapped[str]
    status: Mapped[str] = mapped_column(server_default=text("'issued'"))
    expires_at: Mapped[datetime]
    profile_ct: Mapped[bytes | None]
    enc_key_version: Mapped[int | None] = mapped_column(SmallInteger)
    received_at: Mapped[datetime] = mapped_column(server_default=func.now())
    queue_token_id: Mapped[uuid.UUID | None]
    on_share_status: Mapped[str] = mapped_column(server_default=text("'pending'"))
    on_share_attempts: Mapped[int] = mapped_column(SmallInteger, server_default=text("0"))
