"""Tables of the care context (data LLD 3.10), created by tenant revision 0024: documents, prescriptions,
reports, teleconsults and journeys. The guards on prescriptions and their lines are triggers of that revision.
"""

import uuid
from datetime import datetime, time
from typing import Any

from sqlalchemy import (
    ARRAY,
    BigInteger,
    CheckConstraint,
    Index,
    SmallInteger,
    Time,
    UniqueConstraint,
    func,
    text,
)
from sqlalchemy.orm import Mapped, mapped_column

from clinic.db.models import Base
from clinic.db.profiles import AppendOnlyRow, MutableRow, mutable_keys, tenant_fk


class Document(MutableRow, Base):
    """The index of every file a tenant holds in S3; no file sits in Postgres (data LLD 3.10)."""

    __tablename__ = "documents"
    __table_args__ = (
        *mutable_keys(),
        UniqueConstraint("object_key"),
        tenant_fk("patient_id", "patients"),
        tenant_fk("branch_id", "branches"),
        tenant_fk("appointment_id", "appointments"),
        CheckConstraint("starts_with(object_key, tenant_id::text || '/')", name="key_prefix"),
        CheckConstraint(
            "kind IN ('prescription_pdf', 'report', 'referral_letter', 'previous_report', "
            "'insurance_card', 'policy_ecard', 'estimate_pdf', 'receipt', 'message_media', "
            "'letterhead', 'doctor_photo', 'erasure_certificate', 'export', 'support_attachment', "
            "'dlt_evidence')",
            name="kind",
        ),
        CheckConstraint(
            "source IN ('patient_upload', 'staff_upload', 'generated', 'his', 'channel')", name="source"
        ),
        CheckConstraint("scan_status IN ('pending', 'clean', 'infected', 'failed')", name="scan_status"),
        CheckConstraint("octet_length(sha256) = 32", name="sha256"),
        CheckConstraint("size_bytes >= 0", name="size_bytes"),
        CheckConstraint(
            "char_length(object_key) BETWEEN 1 AND 1024 AND char_length(content_type) BETWEEN 1 AND 255",
            name="text",
        ),
        Index(
            "ix_documents_patient",
            "tenant_id",
            "patient_id",
            text("created_at DESC"),
            postgresql_where=text("deleted_at IS NULL"),
        ),
        Index(
            "ix_documents_purge",
            "purge_after",
            postgresql_where=text("deleted_at IS NULL AND purge_after IS NOT NULL"),
        ),
        Index(
            "ix_documents_appointment",
            "tenant_id",
            "appointment_id",
            postgresql_where=text("appointment_id IS NOT NULL AND deleted_at IS NULL"),
        ),
    )

    patient_id: Mapped[uuid.UUID | None]
    branch_id: Mapped[uuid.UUID | None]
    appointment_id: Mapped[uuid.UUID | None]
    kind: Mapped[str]
    source: Mapped[str]
    object_key: Mapped[str]
    content_type: Mapped[str]
    size_bytes: Mapped[int] = mapped_column(BigInteger)
    sha256: Mapped[bytes]
    scan_status: Mapped[str] = mapped_column(server_default=text("'pending'"))
    scanned_at: Mapped[datetime | None]
    deleted_at: Mapped[datetime | None]
    purge_after: Mapped[datetime | None]


class PrescriptionTemplate(MutableRow, Base):
    """A prescription pad template, a doctor's favourite or a branch letterhead (data LLD 3.10)."""

    __tablename__ = "prescription_templates"
    __table_args__ = (
        *mutable_keys(),
        tenant_fk("department_id", "departments"),
        tenant_fk("doctor_id", "doctors"),
        tenant_fk("letterhead_document_id", "documents"),
        CheckConstraint(
            "(owner_kind = 'doctor') = (doctor_id IS NOT NULL) AND (owner_kind = 'department') = "
            "(department_id IS NOT NULL)",
            name="owner",
        ),
        CheckConstraint("owner_kind IN ('tenant', 'department', 'doctor')", name="owner_kind"),
        CheckConstraint("octet_length(lines_doc::text) <= 65536", name="lines_doc"),
        CheckConstraint("status IN ('active', 'retired')", name="status"),
        CheckConstraint("char_length(name) BETWEEN 1 AND 120", name="text"),
    )

    owner_kind: Mapped[str]
    department_id: Mapped[uuid.UUID | None]
    doctor_id: Mapped[uuid.UUID | None]
    name: Mapped[str]
    is_favourite: Mapped[bool] = mapped_column(server_default=text("false"))
    lines_doc: Mapped[dict[str, Any]] = mapped_column(
        server_default=text('\'{"schema_version": 1, "lines": []}\'::jsonb')
    )
    letterhead_document_id: Mapped[uuid.UUID | None]
    status: Mapped[str] = mapped_column(server_default=text("'active'"))


class PartnerPharmacy(MutableRow, Base):
    """A pharmacy a patient may choose to receive a prescription (data LLD 3.10)."""

    __tablename__ = "partner_pharmacies"
    __table_args__ = (
        *mutable_keys(),
        tenant_fk("branch_id", "branches"),
        CheckConstraint("source IN ('tenant_partner', 'patient_entered')", name="source"),
        CheckConstraint(
            "whatsapp_opt_in_at IS NULL OR (delivery_channel = 'whatsapp' AND source = "
            "'tenant_partner' AND whatsapp_opt_in_evidence IS NOT NULL)",
            name="opt_in",
        ),
        CheckConstraint("delivery_channel IN ('whatsapp', 'email')", name="delivery_channel"),
        CheckConstraint("status IN ('active', 'inactive')", name="status"),
        CheckConstraint(
            "char_length(name) BETWEEN 1 AND 120 AND char_length(delivery_address) BETWEEN 3 AND "
            "254 AND char_length(whatsapp_opt_in_evidence) BETWEEN 1 AND 255",
            name="text",
        ),
        Index(
            "ix_partner_pharmacies_list",
            "tenant_id",
            "branch_id",
            postgresql_where=text("source = 'tenant_partner' AND status = 'active'"),
        ),
    )

    branch_id: Mapped[uuid.UUID | None]
    name: Mapped[str]
    delivery_channel: Mapped[str]
    delivery_address: Mapped[str]
    source: Mapped[str] = mapped_column(server_default=text("'tenant_partner'"))
    whatsapp_opt_in_at: Mapped[datetime | None]
    whatsapp_opt_in_evidence: Mapped[str | None]
    status: Mapped[str] = mapped_column(server_default=text("'active'"))


class ResultHoldRule(MutableRow, Base):
    """Tests and categories whose results wait for a doctor's release (data LLD 3.10)."""

    __tablename__ = "result_hold_rules"
    __table_args__ = (
        *mutable_keys(),
        UniqueConstraint(
            "tenant_id",
            "branch_id",
            "match_kind",
            "match_value",
            name="uq_result_hold_rules_match",
            postgresql_nulls_not_distinct=True,
        ),
        tenant_fk("branch_id", "branches"),
        tenant_fk("notify_role_id", "roles"),
        CheckConstraint("match_kind IN ('test_code', 'category')", name="match_kind"),
        CheckConstraint("status IN ('active', 'inactive')", name="status"),
        CheckConstraint("char_length(match_value) BETWEEN 1 AND 200", name="text"),
    )

    branch_id: Mapped[uuid.UUID | None]
    match_kind: Mapped[str]
    match_value: Mapped[str]
    notify_role_id: Mapped[uuid.UUID | None]
    status: Mapped[str] = mapped_column(server_default=text("'active'"))


class Teleconsult(MutableRow, Base):
    """A video follow-up on a LiveKit room; recording is off unless consented (data LLD 3.10)."""

    __tablename__ = "teleconsults"
    __table_args__ = (
        *mutable_keys(),
        tenant_fk("appointment_id", "appointments"),
        tenant_fk("patient_id", "patients"),
        tenant_fk("doctor_id", "doctors"),
        tenant_fk("consent_record_id", "consent_records"),
        tenant_fk("recording_consent_record_id", "consent_records"),
        CheckConstraint("started_at IS NULL OR checklist_completed_at IS NOT NULL", name="started"),
        CheckConstraint("NOT recording_enabled OR recording_consent_record_id IS NOT NULL", name="recording"),
        CheckConstraint(
            "status IN ('scheduled', 'checklist_pending', 'waiting', 'in_progress', 'completed', "
            "'doctor_no_show', 'patient_no_show', 'dropped', 'cancelled')",
            name="status",
        ),
        CheckConstraint("age_confirmed_years BETWEEN 0 AND 150 AND duration_seconds >= 0", name="numbers"),
        CheckConstraint(
            "enc_key_version >= 1 AND (enc_key_version IS NOT NULL OR accompanying_adult_ct IS NULL)",
            name="enc_key_version",
        ),
        CheckConstraint("char_length(room_name) BETWEEN 1 AND 100", name="text"),
        Index("ux_teleconsults_appointment", "tenant_id", "appointment_id", unique=True),
        Index("ix_teleconsults_doctor", "tenant_id", "doctor_id", "status"),
    )

    appointment_id: Mapped[uuid.UUID]
    patient_id: Mapped[uuid.UUID]
    doctor_id: Mapped[uuid.UUID]
    room_name: Mapped[str]
    status: Mapped[str] = mapped_column(server_default=text("'scheduled'"))
    identity_confirmed_at: Mapped[datetime | None]
    age_confirmed_years: Mapped[int | None] = mapped_column(SmallInteger)
    consent_record_id: Mapped[uuid.UUID | None]
    accompanying_adult_ct: Mapped[bytes | None]
    enc_key_version: Mapped[int | None] = mapped_column(SmallInteger)
    checklist_completed_at: Mapped[datetime | None]
    doctor_joined_at: Mapped[datetime | None]
    patient_joined_at: Mapped[datetime | None]
    started_at: Mapped[datetime | None]
    ended_at: Mapped[datetime | None]
    duration_seconds: Mapped[int | None]
    recording_enabled: Mapped[bool] = mapped_column(server_default=text("false"))
    recording_consent_record_id: Mapped[uuid.UUID | None]
    metered_at: Mapped[datetime | None]


class TeleconsultEvent(AppendOnlyRow, Base):
    """The teleconsult interaction log, append-only (data LLD 3.10)."""

    __tablename__ = "teleconsult_events"
    __table_args__ = (
        UniqueConstraint("tenant_id", "id"),
        tenant_fk("teleconsult_id", "teleconsults"),
        tenant_fk("staff_user_id", "staff_users"),
        tenant_fk("consent_record_id", "consent_records"),
        CheckConstraint(
            "event IN ('joined', 'left', 'reconnected', 'mode_switched', 'consent_given', "
            "'consent_declined', 'recording_started', 'recording_stopped')",
            name="event",
        ),
        CheckConstraint("(event = 'mode_switched') = (mode IS NOT NULL)", name="mode"),
        CheckConstraint(
            "participant_kind IN ('patient', 'doctor', 'accompanying_adult', 'system')",
            name="participant_kind",
        ),
        CheckConstraint("mode IN ('video', 'audio')", name="mode_value"),
        CheckConstraint("char_length(provider_event_id) BETWEEN 1 AND 255", name="text"),
        Index(
            "ux_teleconsult_events_provider",
            "tenant_id",
            "provider_event_id",
            unique=True,
            postgresql_where=text("provider_event_id IS NOT NULL"),
        ),
        Index("ix_teleconsult_events_tc", "tenant_id", "teleconsult_id", "occurred_at"),
    )

    teleconsult_id: Mapped[uuid.UUID]
    event: Mapped[str]
    participant_kind: Mapped[str]
    staff_user_id: Mapped[uuid.UUID | None]
    mode: Mapped[str | None]
    consent_record_id: Mapped[uuid.UUID | None]
    occurred_at: Mapped[datetime]
    provider_event_id: Mapped[str | None]


class Prescription(MutableRow, Base):
    """A prescription for one visit or teleconsult, issued only after every line is signed (data LLD 3.10)."""

    __tablename__ = "prescriptions"
    __table_args__ = (
        *mutable_keys(),
        UniqueConstraint("tenant_id", "reference"),
        tenant_fk("patient_id", "patients"),
        tenant_fk("doctor_id", "doctors"),
        tenant_fk("branch_id", "branches"),
        tenant_fk("appointment_id", "appointments"),
        tenant_fk("teleconsult_id", "teleconsults"),
        tenant_fk("pdf_document_id", "documents"),
        tenant_fk("replaces_prescription_id", "prescriptions"),
        tenant_fk("cancelled_by", "staff_users"),
        CheckConstraint(
            "(status = 'cancelled') = (cancelled_at IS NOT NULL) AND (status <> 'cancelled' OR "
            "(cancelled_by IS NOT NULL AND cancelled_reason IS NOT NULL))",
            name="cancelled",
        ),
        CheckConstraint("replaces_prescription_id IS DISTINCT FROM id", name="replaces"),
        CheckConstraint("status NOT IN ('signed', 'issued') OR verification_code IS NOT NULL", name="issued"),
        CheckConstraint(
            "status <> 'issued' OR (pdf_document_id IS NOT NULL AND issued_at IS NOT NULL)", name="pdf"
        ),
        CheckConstraint("consult_mode IN ('in_person', 'video')", name="consult_mode"),
        CheckConstraint(
            "status IN ('draft', 'ready_to_sign', 'signed', 'issued', 'cancelled')", name="status"
        ),
        CheckConstraint("signature_tier IN ('image_signature', 'dsc', 'esign')", name="signature_tier"),
        CheckConstraint(
            "his_writeback_status IN ('not_applicable', 'pending', 'done', 'failed')",
            name="his_writeback_status",
        ),
        CheckConstraint(
            "enc_key_version >= 1 AND (enc_key_version IS NOT NULL OR advice_ct IS NULL)",
            name="enc_key_version",
        ),
        CheckConstraint(
            "char_length(reference) BETWEEN 1 AND 40 AND char_length(verification_code) BETWEEN 8 "
            "AND 64 AND char_length(cancelled_reason) BETWEEN 1 AND 300",
            name="text",
        ),
        Index(
            "ux_prescriptions_replaces",
            "tenant_id",
            "replaces_prescription_id",
            unique=True,
            postgresql_where=text("replaces_prescription_id IS NOT NULL"),
        ),
        Index(
            "ux_prescriptions_verification_code",
            "verification_code",
            unique=True,
            postgresql_where=text("verification_code IS NOT NULL"),
        ),
        Index("ix_prescriptions_patient", "tenant_id", "patient_id", text("created_at DESC")),
    )

    reference: Mapped[str]
    patient_id: Mapped[uuid.UUID]
    doctor_id: Mapped[uuid.UUID]
    branch_id: Mapped[uuid.UUID]
    appointment_id: Mapped[uuid.UUID | None]
    teleconsult_id: Mapped[uuid.UUID | None]
    consult_mode: Mapped[str] = mapped_column(server_default=text("'in_person'"))
    replaces_prescription_id: Mapped[uuid.UUID | None]
    status: Mapped[str] = mapped_column(server_default=text("'draft'"))
    advice_ct: Mapped[bytes | None]
    enc_key_version: Mapped[int | None] = mapped_column(SmallInteger)
    signature_tier: Mapped[str]
    verification_code: Mapped[str | None]
    pdf_document_id: Mapped[uuid.UUID | None]
    issued_at: Mapped[datetime | None]
    cancelled_at: Mapped[datetime | None]
    cancelled_by: Mapped[uuid.UUID | None]
    cancelled_reason: Mapped[str | None]
    his_writeback_status: Mapped[str] = mapped_column(server_default=text("'not_applicable'"))
    abha_linked_at: Mapped[datetime | None]


class PrescriptionLine(MutableRow, Base):
    """One medicine on a prescription, generic name first (data LLD 3.10)."""

    __tablename__ = "prescription_lines"
    __table_args__ = (
        *mutable_keys(),
        UniqueConstraint("tenant_id", "prescription_id", "line_no", name="uq_prescription_lines_no"),
        tenant_fk("prescription_id", "prescriptions", ondelete="CASCADE"),
        CheckConstraint("signed_at IS NULL OR checked_at IS NOT NULL", name="signed"),
        CheckConstraint("source IN ('template', 'favourite', 'manual', 'ai_draft')", name="source"),
        CheckConstraint("telemedicine_list ~ '^[a-z0-9_]{1,40}$'", name="telemedicine_list"),
        CheckConstraint("line_no >= 1 AND duration_days >= 1", name="numbers"),
        CheckConstraint(
            "enc_key_version >= 1 AND (enc_key_version IS NOT NULL OR num_nonnulls(note_ct, "
            "guard_override_reason_ct) = 0)",
            name="enc_key_version",
        ),
        CheckConstraint(
            "char_length(generic_name) BETWEEN 1 AND 200 AND char_length(brand_name) BETWEEN 1 AND "
            "200 AND char_length(strength) BETWEEN 1 AND 100 AND char_length(dosage_form) BETWEEN 1 "
            "AND 100 AND char_length(dose) BETWEEN 1 AND 100 AND char_length(frequency_code) "
            "BETWEEN 1 AND 40 AND char_length(route) BETWEEN 1 AND 40 AND "
            "char_length(instruction_phrase_code) BETWEEN 1 AND 200",
            name="text",
        ),
    )

    prescription_id: Mapped[uuid.UUID]
    line_no: Mapped[int] = mapped_column(SmallInteger)
    generic_name: Mapped[str]
    brand_name: Mapped[str | None]
    strength: Mapped[str | None]
    dosage_form: Mapped[str | None]
    dose: Mapped[str]
    frequency_code: Mapped[str]
    duration_days: Mapped[int | None] = mapped_column(SmallInteger)
    route: Mapped[str | None]
    instruction_phrase_code: Mapped[str | None]
    note_ct: Mapped[bytes | None]
    enc_key_version: Mapped[int | None] = mapped_column(SmallInteger)
    source: Mapped[str] = mapped_column(server_default=text("'manual'"))
    telemedicine_list: Mapped[str | None]
    checked_at: Mapped[datetime | None]
    signed_at: Mapped[datetime | None]
    guard_override_reason_ct: Mapped[bytes | None]


class PrescriptionSignature(AppendOnlyRow, Base):
    """Evidence of one signing, append-only (data LLD 3.10)."""

    __tablename__ = "prescription_signatures"
    __table_args__ = (
        UniqueConstraint("tenant_id", "id"),
        tenant_fk("prescription_id", "prescriptions"),
        tenant_fk("signer_staff_user_id", "staff_users"),
        tenant_fk("signer_doctor_id", "doctors"),
        CheckConstraint("tier IN ('image_signature', 'dsc', 'esign')", name="tier"),
        CheckConstraint("octet_length(content_sha256) = 32", name="content_sha256"),
        CheckConstraint("octet_length(signature) BETWEEN 1 AND 16384", name="signature"),
        CheckConstraint("char_length(certificate_ref) BETWEEN 1 AND 255", name="text"),
        Index("ix_prescription_signatures_rx", "tenant_id", "prescription_id"),
    )

    prescription_id: Mapped[uuid.UUID]
    signer_staff_user_id: Mapped[uuid.UUID]
    signer_doctor_id: Mapped[uuid.UUID]
    tier: Mapped[str]
    reauthenticated_at: Mapped[datetime]
    content_sha256: Mapped[bytes]
    certificate_ref: Mapped[str | None]
    signature: Mapped[bytes]
    signed_at: Mapped[datetime] = mapped_column(server_default=func.now())


class Report(MutableRow, Base):
    """A lab or radiology report, held for a doctor when a rule or a critical value asks (data LLD 3.10)."""

    __tablename__ = "reports"
    __table_args__ = (
        *mutable_keys(),
        tenant_fk("patient_id", "patients"),
        tenant_fk("branch_id", "branches"),
        tenant_fk("appointment_id", "appointments"),
        tenant_fk("hold_rule_id", "result_hold_rules"),
        tenant_fk("released_by", "staff_users"),
        tenant_fk("document_id", "documents"),
        tenant_fk("ordering_doctor_id", "doctors"),
        CheckConstraint("status <> 'held' OR hold_rule_id IS NOT NULL OR is_critical", name="hold"),
        CheckConstraint(
            "(diagnostic_wait_started_at IS NULL) = (diagnostic_wait_basis IS NULL) AND "
            "(diagnostic_wait_basis IS NULL OR diagnostic_wait_basis IN ('appointment', 'arrival')) "
            "AND encounter_class IN ('outpatient', 'inpatient', 'emergency', 'unknown')",
            name="kpi23",
        ),
        CheckConstraint(
            "status <> 'released' OR (hold_rule_id IS NULL AND NOT is_critical) OR released_by IS NOT NULL",
            name="release",
        ),
        CheckConstraint("source IN ('his', 'lis', 'ris', 'staff_upload')", name="source"),
        CheckConstraint("category IN ('lab', 'radiology', 'other')", name="category"),
        CheckConstraint("status IN ('received', 'held', 'released', 'withdrawn')", name="status"),
        CheckConstraint("enc_key_version >= 1", name="enc_key_version"),
        CheckConstraint(
            "char_length(external_ref) BETWEEN 1 AND 255 AND char_length(test_code) BETWEEN 1 AND 100",
            name="text",
        ),
        Index(
            "ux_reports_external",
            "tenant_id",
            "source",
            "external_ref",
            unique=True,
            postgresql_where=text("external_ref IS NOT NULL"),
        ),
        Index("ix_reports_patient", "tenant_id", "patient_id", text("created_at DESC")),
        Index(
            "ix_reports_held",
            "tenant_id",
            "branch_id",
            "created_at",
            postgresql_where=text("status = 'held'"),
        ),
        Index(
            "ix_reports_held_doctor",
            "tenant_id",
            "ordering_doctor_id",
            "created_at",
            postgresql_where=text("status = 'held'"),
        ),
    )

    patient_id: Mapped[uuid.UUID]
    branch_id: Mapped[uuid.UUID]
    appointment_id: Mapped[uuid.UUID | None]
    ordering_doctor_id: Mapped[uuid.UUID | None]
    source: Mapped[str]
    external_ref: Mapped[str | None]
    test_code: Mapped[str | None]
    category: Mapped[str]
    title_ct: Mapped[bytes]
    enc_key_version: Mapped[int] = mapped_column(SmallInteger)
    ordered_at: Mapped[datetime | None]
    diagnostic_started_at: Mapped[datetime | None]
    diagnostic_wait_started_at: Mapped[datetime | None]
    diagnostic_wait_basis: Mapped[str | None]
    encounter_class: Mapped[str] = mapped_column(server_default=text("'unknown'"))
    is_critical: Mapped[bool] = mapped_column(server_default=text("false"))
    status: Mapped[str] = mapped_column(server_default=text("'received'"))
    hold_rule_id: Mapped[uuid.UUID | None]
    released_by: Mapped[uuid.UUID | None]
    released_at: Mapped[datetime | None]
    document_id: Mapped[uuid.UUID]
    abha_linked_at: Mapped[datetime | None]


class DocumentDelivery(MutableRow, Base):
    """One delivery of a document, by default an OTP link valid for 7 days (data LLD 3.10)."""

    __tablename__ = "document_deliveries"
    __table_args__ = (
        *mutable_keys(),
        tenant_fk("document_id", "documents"),
        tenant_fk("patient_id", "patients"),
        tenant_fk("account_holder_id", "account_holders"),
        tenant_fk("partner_pharmacy_id", "partner_pharmacies"),
        tenant_fk("consent_record_id", "consent_records"),
        tenant_fk("notification_id", "notifications"),
        CheckConstraint(
            "(recipient_kind = 'account_holder') = (account_holder_id IS NOT NULL) AND "
            "(recipient_kind = 'pharmacy') = (partner_pharmacy_id IS NOT NULL)",
            name="recipient",
        ),
        CheckConstraint(
            "recipient_kind <> 'pharmacy' OR consent_record_id IS NOT NULL", name="pharmacy_consent"
        ),
        CheckConstraint(
            "delivery_mode <> 'otp_link' OR (link_token_hash IS NOT NULL AND link_expires_at IS NOT NULL)",
            name="link",
        ),
        CheckConstraint(
            "recipient_kind IN ('account_holder', 'pharmacy', 'his', 'abha')", name="recipient_kind"
        ),
        CheckConstraint("channel IN ('whatsapp', 'sms', 'email', 'web', 'his', 'abdm')", name="channel"),
        CheckConstraint("delivery_mode IN ('otp_link', 'pdf')", name="delivery_mode"),
        CheckConstraint(
            "status IN ('pending', 'sent', 'delivered', 'opened', 'failed', 'expired', 'revoked')",
            name="status",
        ),
        CheckConstraint("octet_length(link_token_hash) = 32", name="link_token_hash"),
        CheckConstraint("open_count >= 0", name="open_count"),
        CheckConstraint("char_length(error_code) BETWEEN 1 AND 100", name="text"),
        Index(
            "ux_document_deliveries_link",
            "link_token_hash",
            unique=True,
            postgresql_where=text("link_token_hash IS NOT NULL"),
        ),
        Index("ix_document_deliveries_document", "tenant_id", "document_id"),
    )

    document_id: Mapped[uuid.UUID]
    patient_id: Mapped[uuid.UUID]
    recipient_kind: Mapped[str]
    account_holder_id: Mapped[uuid.UUID | None]
    partner_pharmacy_id: Mapped[uuid.UUID | None]
    channel: Mapped[str]
    delivery_mode: Mapped[str] = mapped_column(server_default=text("'otp_link'"))
    link_token_hash: Mapped[bytes | None]
    link_expires_at: Mapped[datetime | None]
    consent_record_id: Mapped[uuid.UUID | None]
    notification_id: Mapped[uuid.UUID | None]
    status: Mapped[str] = mapped_column(server_default=text("'pending'"))
    first_opened_at: Mapped[datetime | None]
    open_count: Mapped[int] = mapped_column(server_default=text("0"))
    error_code: Mapped[str | None]


class JourneyTemplate(MutableRow, Base):
    """A follow-up or discharge pathway approved by the hospital's doctors (data LLD 3.10)."""

    __tablename__ = "journey_templates"
    __table_args__ = (
        *mutable_keys(),
        UniqueConstraint("tenant_id", "code", "version_no", name="uq_journey_templates_version"),
        tenant_fk("department_id", "departments"),
        tenant_fk("approved_by", "staff_users"),
        CheckConstraint(
            "status <> 'approved' OR (approved_by IS NOT NULL AND approved_at IS NOT NULL)", name="approval"
        ),
        CheckConstraint(
            "status <> 'approved' OR (response_targets_doc ? 'red' AND response_targets_doc ? 'amber')",
            name="targets",
        ),
        CheckConstraint("code ~ '^[a-z0-9_]{1,40}$'", name="code"),
        CheckConstraint("trigger IN ('discharge', 'opd_visit')", name="trigger"),
        CheckConstraint("octet_length(steps_doc::text) <= 65536", name="steps_doc"),
        CheckConstraint("octet_length(rules_doc::text) <= 65536", name="rules_doc"),
        CheckConstraint("octet_length(response_targets_doc::text) <= 65536", name="response_targets_doc"),
        CheckConstraint("status IN ('draft', 'pending_approval', 'approved', 'retired')", name="status"),
        CheckConstraint("version_no >= 1", name="version_no"),
        CheckConstraint("char_length(name) BETWEEN 1 AND 120", name="text"),
        Index(
            "ux_journey_templates_approved",
            "tenant_id",
            "code",
            unique=True,
            postgresql_where=text("status = 'approved'"),
        ),
    )

    code: Mapped[str]
    name: Mapped[str]
    trigger: Mapped[str]
    department_id: Mapped[uuid.UUID | None]
    version_no: Mapped[int]
    steps_doc: Mapped[dict[str, Any]]
    rules_doc: Mapped[dict[str, Any]]
    response_targets_doc: Mapped[dict[str, Any]]
    status: Mapped[str] = mapped_column(server_default=text("'draft'"))
    approved_by: Mapped[uuid.UUID | None]
    approved_at: Mapped[datetime | None]


class Journey(MutableRow, Base):
    """A patient's enrolment in a journey, with consent (data LLD 3.10)."""

    __tablename__ = "journeys"
    __table_args__ = (
        *mutable_keys(),
        tenant_fk("journey_template_id", "journey_templates"),
        tenant_fk("patient_id", "patients"),
        tenant_fk("account_holder_id", "account_holders"),
        tenant_fk("appointment_id", "appointments"),
        tenant_fk("prescription_id", "prescriptions"),
        tenant_fk("consent_record_id", "consent_records"),
        CheckConstraint(
            "med_reminder_times IS NULL OR cardinality(med_reminder_times) BETWEEN 1 AND 6", name="med_times"
        ),
        CheckConstraint("source IN ('discharge', 'opd_visit', 'staff')", name="source"),
        CheckConstraint("status IN ('active', 'completed', 'stopped', 'opted_out')", name="status"),
        CheckConstraint(
            "char_length(locale) BETWEEN 2 AND 35 AND char_length(stopped_reason) BETWEEN 1 AND 500",
            name="text",
        ),
        Index("ix_journeys_patient", "tenant_id", "patient_id", "status"),
    )

    journey_template_id: Mapped[uuid.UUID]
    patient_id: Mapped[uuid.UUID]
    account_holder_id: Mapped[uuid.UUID]
    appointment_id: Mapped[uuid.UUID | None]
    prescription_id: Mapped[uuid.UUID | None]
    med_reminder_times: Mapped[list[time] | None] = mapped_column(ARRAY(Time()))
    source: Mapped[str]
    consent_record_id: Mapped[uuid.UUID]
    locale: Mapped[str]
    status: Mapped[str] = mapped_column(server_default=text("'active'"))
    enrolled_by: Mapped[uuid.UUID | None]
    stopped_reason: Mapped[str | None]


class JourneyStep(MutableRow, Base):
    """One scheduled step of a journey (data LLD 3.10)."""

    __tablename__ = "journey_steps"
    __table_args__ = (
        *mutable_keys(),
        UniqueConstraint("tenant_id", "journey_id", "step_no", name="uq_journey_steps_no"),
        tenant_fk("journey_id", "journeys", ondelete="CASCADE"),
        tenant_fk("notification_id", "notifications"),
        CheckConstraint(
            "kind IN ('instruction', 'follow_up_offer', 'medicine_reminder', 'check_in')", name="kind"
        ),
        CheckConstraint(
            "status IN ('scheduled', 'sent', 'answered', 'skipped', 'failed', 'cancelled')", name="status"
        ),
        CheckConstraint("rule_outcome IN ('ok', 'amber', 'red')", name="rule_outcome"),
        CheckConstraint("step_no >= 1", name="step_no"),
        CheckConstraint(
            "enc_key_version >= 1 AND (enc_key_version IS NOT NULL OR response_ct IS NULL)",
            name="enc_key_version",
        ),
        Index("ix_journey_steps_due", "due_at", postgresql_where=text("status = 'scheduled'")),
    )

    journey_id: Mapped[uuid.UUID]
    step_no: Mapped[int] = mapped_column(SmallInteger)
    kind: Mapped[str]
    due_at: Mapped[datetime]
    status: Mapped[str] = mapped_column(server_default=text("'scheduled'"))
    notification_id: Mapped[uuid.UUID | None]
    response_ct: Mapped[bytes | None]
    enc_key_version: Mapped[int | None] = mapped_column(SmallInteger)
    responded_at: Mapped[datetime | None]
    rule_outcome: Mapped[str | None]


class JourneyFlag(MutableRow, Base):
    """A task in the nurse escalation queue (data LLD 3.10)."""

    __tablename__ = "journey_flags"
    __table_args__ = (
        *mutable_keys(),
        tenant_fk("journey_id", "journeys"),
        tenant_fk("journey_step_id", "journey_steps"),
        tenant_fk("patient_id", "patients"),
        tenant_fk("assigned_staff_user_id", "staff_users"),
        CheckConstraint(
            "kind IN ('warning_sign', 'unreachable', 'consent_needed', 'incomplete_discharge_data', "
            "'patient_question') AND source IN ('rule', 'ai', 'system')",
            name="kind",
        ),
        CheckConstraint(
            "(kind = 'consent_needed' OR journey_id IS NOT NULL) AND (kind <> 'warning_sign' OR "
            "journey_step_id IS NOT NULL)",
            name="links",
        ),
        CheckConstraint(
            "(source <> 'rule' OR rule_code IS NOT NULL) AND (source <> 'ai' OR model_version IS NOT NULL)",
            name="source",
        ),
        CheckConstraint("severity IN ('red', 'amber')", name="severity"),
        CheckConstraint("rule_code ~ '^[a-z0-9_]{1,40}$'", name="rule_code"),
        CheckConstraint(
            "status IN ('open', 'acknowledged', 'contacted', 'escalated', 'closed')", name="status"
        ),
        CheckConstraint("escalation_level >= 0", name="escalation_level"),
        CheckConstraint(
            "enc_key_version >= 1 AND (enc_key_version IS NOT NULL OR outcome_ct IS NULL)",
            name="enc_key_version",
        ),
        CheckConstraint("char_length(model_version) BETWEEN 1 AND 100", name="text"),
        Index(
            "ix_journey_flags_queue",
            "tenant_id",
            "status",
            "severity",
            "respond_by",
            postgresql_where=text("status IN ('open', 'acknowledged', 'escalated')"),
        ),
    )

    kind: Mapped[str] = mapped_column(server_default=text("'warning_sign'"))
    source: Mapped[str] = mapped_column(server_default=text("'rule'"))
    model_version: Mapped[str | None]
    journey_id: Mapped[uuid.UUID | None]
    journey_step_id: Mapped[uuid.UUID | None]
    patient_id: Mapped[uuid.UUID]
    severity: Mapped[str]
    rule_code: Mapped[str | None]
    status: Mapped[str] = mapped_column(server_default=text("'open'"))
    respond_by: Mapped[datetime]
    assigned_staff_user_id: Mapped[uuid.UUID | None]
    escalation_level: Mapped[int] = mapped_column(SmallInteger, server_default=text("0"))
    acknowledged_at: Mapped[datetime | None]
    closed_at: Mapped[datetime | None]
    outcome_ct: Mapped[bytes | None]
    enc_key_version: Mapped[int | None] = mapped_column(SmallInteger)
