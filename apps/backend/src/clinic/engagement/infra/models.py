"""Tables of the engagement context (data LLD 3.11), created by tenant revision 0023. The reminder itself
is Phase 1's `clinic.db.models.Reminder`. The key of `Referral.letter_document_id` comes with revision
0024, which creates documents (rule M-15).
"""

import uuid
from datetime import date, datetime
from decimal import Decimal
from typing import Any

from sqlalchemy import BigInteger, CheckConstraint, Index, Numeric, SmallInteger, UniqueConstraint, func, text
from sqlalchemy.orm import Mapped, mapped_column

from clinic.db.models import Base
from clinic.db.profiles import AppendOnlyRow, MutableRow, mutable_keys, tenant_fk


class Survey(MutableRow, Base):
    """A version of the post-visit survey (data LLD 3.11)."""

    __tablename__ = "surveys"
    __table_args__ = (
        *mutable_keys(),
        UniqueConstraint("tenant_id", "kind", "version_no", name="uq_surveys_version"),
        CheckConstraint("kind IN ('post_visit', 'post_teleconsult')", name="kind"),
        CheckConstraint("octet_length(questions_doc::text) <= 65536", name="questions_doc"),
        CheckConstraint("status IN ('draft', 'active', 'retired')", name="status"),
        CheckConstraint("version_no >= 1 AND delay_hours >= 0", name="numbers"),
        Index(
            "ux_surveys_active", "tenant_id", "kind", unique=True, postgresql_where=text("status = 'active'")
        ),
    )

    kind: Mapped[str] = mapped_column(server_default=text("'post_visit'"))
    version_no: Mapped[int]
    questions_doc: Mapped[dict[str, Any]]
    delay_hours: Mapped[int] = mapped_column(SmallInteger, server_default=text("2"))
    status: Mapped[str] = mapped_column(server_default=text("'draft'"))


class SurveyInvitation(MutableRow, Base):
    """The one invitation of a completed visit (data LLD 3.11)."""

    __tablename__ = "survey_invitations"
    __table_args__ = (
        *mutable_keys(),
        UniqueConstraint("token_hash"),
        tenant_fk("survey_id", "surveys"),
        tenant_fk("appointment_id", "appointments"),
        tenant_fk("patient_id", "patients"),
        tenant_fk("account_holder_id", "account_holders"),
        CheckConstraint("status IN ('scheduled', 'sent', 'responded', 'expired', 'skipped')", name="status"),
        CheckConstraint("octet_length(token_hash) = 32", name="token_hash"),
        Index("ux_survey_invitations_appointment", "tenant_id", "appointment_id", unique=True),
    )

    survey_id: Mapped[uuid.UUID]
    appointment_id: Mapped[uuid.UUID]
    patient_id: Mapped[uuid.UUID]
    account_holder_id: Mapped[uuid.UUID]
    token_hash: Mapped[bytes]
    status: Mapped[str] = mapped_column(server_default=text("'scheduled'"))
    sent_at: Mapped[datetime | None]
    reminder_sent_at: Mapped[datetime | None]
    expires_at: Mapped[datetime]


class SurveyResponse(AppendOnlyRow, Base):
    """A submitted survey with the verified doctor rating, append-only (data LLD 3.11)."""

    __tablename__ = "survey_responses"
    __table_args__ = (
        UniqueConstraint("tenant_id", "id"),
        tenant_fk("survey_invitation_id", "survey_invitations"),
        tenant_fk("appointment_id", "appointments"),
        tenant_fk("branch_id", "branches"),
        tenant_fk("department_id", "departments"),
        tenant_fk("doctor_id", "doctors"),
        CheckConstraint(
            "(nps IS NULL OR nps BETWEEN 0 AND 10) AND (doctor_rating IS NULL OR doctor_rating "
            "BETWEEN 1 AND 5)",
            name="scales",
        ),
        CheckConstraint("octet_length(answers_doc::text) <= 65536", name="answers_doc"),
        CheckConstraint(
            "enc_key_version >= 1 AND (enc_key_version IS NOT NULL OR comment_ct IS NULL)",
            name="enc_key_version",
        ),
        Index("ux_survey_responses_invitation", "tenant_id", "survey_invitation_id", unique=True),
        Index("ix_survey_responses_doctor", "tenant_id", "doctor_id", "created_at"),
    )

    survey_invitation_id: Mapped[uuid.UUID]
    appointment_id: Mapped[uuid.UUID]
    branch_id: Mapped[uuid.UUID]
    department_id: Mapped[uuid.UUID | None]
    doctor_id: Mapped[uuid.UUID]
    nps: Mapped[int | None] = mapped_column(SmallInteger)
    doctor_rating: Mapped[int | None] = mapped_column(SmallInteger)
    answers_doc: Mapped[dict[str, Any]] = mapped_column(server_default=text("'{}'::jsonb"))
    comment_ct: Mapped[bytes | None]
    enc_key_version: Mapped[int | None] = mapped_column(SmallInteger)


class SurveyResponseExclusion(AppendOnlyRow, Base):
    """A moderator's decision to leave a rating out of summaries, append-only (data LLD 3.11)."""

    __tablename__ = "survey_response_exclusions"
    __table_args__ = (
        UniqueConstraint("tenant_id", "id"),
        UniqueConstraint("tenant_id", "survey_response_id", name="uq_survey_response_exclusions_response"),
        tenant_fk("survey_response_id", "survey_responses"),
        tenant_fk("excluded_by", "staff_users"),
        CheckConstraint("reason IN ('abuse', 'personal_data', 'not_a_patient', 'other')", name="reason"),
    )

    survey_response_id: Mapped[uuid.UUID]
    reason: Mapped[str]
    excluded_by: Mapped[uuid.UUID]


class CapaAction(MutableRow, Base):
    """A corrective or preventive action (data LLD 3.11)."""

    __tablename__ = "capa_actions"
    __table_args__ = (
        *mutable_keys(),
        UniqueConstraint("tenant_id", "reference"),
        tenant_fk("branch_id", "branches"),
        tenant_fk("department_id", "departments"),
        tenant_fk("owner_staff_user_id", "staff_users"),
        tenant_fk("verified_by", "staff_users"),
        CheckConstraint(
            "status <> 'verified' OR (verified_by IS NOT NULL AND effectiveness_note IS NOT NULL)",
            name="verified",
        ),
        CheckConstraint("kind IN ('corrective', 'preventive')", name="kind"),
        CheckConstraint("theme ~ '^[a-z0-9_]{1,40}$'", name="theme"),
        CheckConstraint("status IN ('open', 'in_progress', 'done', 'verified', 'cancelled')", name="status"),
        CheckConstraint(
            "char_length(reference) BETWEEN 1 AND 40 AND char_length(title) BETWEEN 1 AND 200 AND "
            "char_length(root_cause) BETWEEN 1 AND 2000 AND char_length(action_description) BETWEEN "
            "1 AND 2000 AND char_length(effectiveness_note) BETWEEN 1 AND 2000",
            name="text",
        ),
    )

    reference: Mapped[str]
    title: Mapped[str]
    kind: Mapped[str]
    theme: Mapped[str | None]
    branch_id: Mapped[uuid.UUID | None]
    department_id: Mapped[uuid.UUID | None]
    owner_staff_user_id: Mapped[uuid.UUID]
    due_date: Mapped[date]
    status: Mapped[str] = mapped_column(server_default=text("'open'"))
    effectiveness_check_date: Mapped[date | None]
    root_cause: Mapped[str | None]
    action_description: Mapped[str | None]
    effectiveness_note: Mapped[str | None]
    verified_by: Mapped[uuid.UUID | None]


class Complaint(MutableRow, Base):
    """A complaint from any channel, with its owner and deadlines (data LLD 3.11)."""

    __tablename__ = "complaints"
    __table_args__ = (
        *mutable_keys(),
        UniqueConstraint("tenant_id", "reference"),
        tenant_fk("patient_id", "patients"),
        tenant_fk("account_holder_id", "account_holders"),
        tenant_fk("branch_id", "branches"),
        tenant_fk("department_id", "departments"),
        tenant_fk("doctor_id", "doctors"),
        tenant_fk("owner_staff_user_id", "staff_users"),
        tenant_fk("tags_confirmed_by", "staff_users"),
        tenant_fk("capa_action_id", "capa_actions"),
        tenant_fk("conversation_id", "conversations"),
        tenant_fk("survey_response_id", "survey_responses"),
        CheckConstraint(
            "status NOT IN ('resolved', 'closed') OR (resolved_at IS NOT NULL AND closure_note_ct "
            "IS NOT NULL)",
            name="closed",
        ),
        CheckConstraint(
            "(severity IS NULL OR severity IN ('low', 'medium', 'high', 'critical')) AND (harm IS "
            "NULL OR harm IN ('none', 'mild', 'moderate', 'severe', 'death')) AND "
            "(preferred_contact IS NULL OR preferred_contact IN ('whatsapp', 'sms', 'voice', "
            "'email', 'none'))",
            name="triage",
        ),
        CheckConstraint(
            "cardinality(suggested_tags) = 0 OR (tags_model IS NOT NULL AND tags_prompt_version IS NOT NULL)",
            name="tags_source",
        ),
        CheckConstraint("channel IN ('whatsapp', 'voice', 'desk', 'web', 'email', 'survey')", name="channel"),
        CheckConstraint("category ~ '^[a-z0-9_]{1,40}$'", name="category"),
        CheckConstraint("cardinality(theme_tags) <= 20", name="theme_tags"),
        CheckConstraint("cardinality(suggested_tags) <= 20", name="suggested_tags"),
        CheckConstraint(
            "status IN ('open', 'acknowledged', 'investigating', 'resolved', 'closed', 'reopened')",
            name="status",
        ),
        CheckConstraint("escalation_level >= 0", name="escalation_level"),
        CheckConstraint("enc_key_version >= 1", name="enc_key_version"),
        CheckConstraint(
            "char_length(reference) BETWEEN 1 AND 40 AND char_length(tags_model) BETWEEN 1 AND 100 "
            "AND char_length(tags_prompt_version) BETWEEN 1 AND 100",
            name="text",
        ),
        Index(
            "ix_complaints_open",
            "tenant_id",
            "branch_id",
            "status",
            "resolve_by",
            postgresql_where=text("status NOT IN ('resolved', 'closed')"),
        ),
    )

    reference: Mapped[str]
    patient_id: Mapped[uuid.UUID | None]
    account_holder_id: Mapped[uuid.UUID | None]
    branch_id: Mapped[uuid.UUID | None]
    department_id: Mapped[uuid.UUID | None]
    doctor_id: Mapped[uuid.UUID | None]
    channel: Mapped[str]
    category: Mapped[str]
    theme_tags: Mapped[list[str]] = mapped_column(server_default=text("'{}'::text[]"))
    suggested_tags: Mapped[list[str]] = mapped_column(server_default=text("'{}'::text[]"))
    tags_model: Mapped[str | None]
    tags_prompt_version: Mapped[str | None]
    tags_confirmed_by: Mapped[uuid.UUID | None]
    severity: Mapped[str | None]
    harm: Mapped[str | None]
    preferred_contact: Mapped[str | None]
    is_red_flag: Mapped[bool] = mapped_column(server_default=text("false"))
    description_ct: Mapped[bytes]
    enc_key_version: Mapped[int] = mapped_column(SmallInteger)
    status: Mapped[str] = mapped_column(server_default=text("'open'"))
    owner_staff_user_id: Mapped[uuid.UUID | None]
    acknowledge_by: Mapped[datetime]
    resolve_by: Mapped[datetime]
    escalation_level: Mapped[int] = mapped_column(SmallInteger, server_default=text("0"))
    acknowledged_at: Mapped[datetime | None]
    resolved_at: Mapped[datetime | None]
    closure_note_ct: Mapped[bytes | None]
    capa_action_id: Mapped[uuid.UUID | None]
    conversation_id: Mapped[uuid.UUID | None]
    survey_response_id: Mapped[uuid.UUID | None]


class ComplaintEvent(AppendOnlyRow, Base):
    """Append-only history of a complaint (data LLD 3.11)."""

    __tablename__ = "complaint_events"
    __table_args__ = (
        UniqueConstraint("tenant_id", "id"),
        tenant_fk("complaint_id", "complaints"),
        CheckConstraint(
            "event IN ('created', 'acknowledged', 'assigned', 'escalated', 'note', 'status_change', "
            "'patient_informed', 'reopened')",
            name="event",
        ),
        CheckConstraint(
            "enc_key_version >= 1 AND (enc_key_version IS NOT NULL OR note_ct IS NULL)",
            name="enc_key_version",
        ),
        CheckConstraint("char_length(actor) BETWEEN 1 AND 100", name="text"),
        Index("ix_complaint_events_complaint", "tenant_id", "complaint_id", "created_at"),
    )

    complaint_id: Mapped[uuid.UUID]
    event: Mapped[str]
    actor: Mapped[str]
    note_ct: Mapped[bytes | None]
    enc_key_version: Mapped[int | None] = mapped_column(SmallInteger)


class ComplaintTagAgreement(MutableRow, Base):
    """Monthly agreement between suggested and confirmed complaint topics (data LLD 3.11)."""

    __tablename__ = "complaint_tag_agreement"
    __table_args__ = (
        *mutable_keys(),
        UniqueConstraint(
            "tenant_id", "period_month", "model", "prompt_version", name="uq_complaint_tag_agreement_cell"
        ),
        CheckConstraint(
            "extract(day from period_month) = 1 AND n >= 0 AND (kappa IS NULL OR kappa BETWEEN -1 AND 1)",
            name="values",
        ),
        CheckConstraint(
            "char_length(model) BETWEEN 1 AND 100 AND char_length(prompt_version) BETWEEN 1 AND 100",
            name="text",
        ),
    )

    period_month: Mapped[date]
    model: Mapped[str]
    prompt_version: Mapped[str]
    n: Mapped[int]
    kappa: Mapped[Decimal | None] = mapped_column(Numeric(5, 4))
    computed_at: Mapped[datetime] = mapped_column(server_default=func.now())


class Enquiry(MutableRow, Base):
    """An enquiry tracked from source to outcome (data LLD 3.11)."""

    __tablename__ = "enquiries"
    __table_args__ = (
        *mutable_keys(),
        UniqueConstraint("tenant_id", "reference"),
        tenant_fk("account_holder_id", "account_holders"),
        tenant_fk("patient_id", "patients"),
        tenant_fk("branch_id", "branches"),
        tenant_fk("department_id", "departments"),
        tenant_fk("owner_staff_user_id", "staff_users"),
        tenant_fk("converted_appointment_id", "appointments"),
        CheckConstraint(
            "(status = 'lost') = (lost_reason IS NOT NULL) AND (status <> 'converted' OR "
            "converted_appointment_id IS NOT NULL)",
            name="outcome",
        ),
        CheckConstraint("source ~ '^[a-z0-9_]{1,40}$'", name="source"),
        CheckConstraint("status IN ('new', 'contacted', 'qualified', 'converted', 'lost')", name="status"),
        CheckConstraint("lost_reason ~ '^[a-z0-9_]{1,40}$'", name="lost_reason"),
        CheckConstraint("billed_amount_paise >= 0", name="billed_amount_paise"),
        CheckConstraint(
            "char_length(reference) BETWEEN 1 AND 40 AND char_length(service_interest) BETWEEN 1 AND 100",
            name="text",
        ),
        Index("ix_enquiries_funnel", "tenant_id", "source", "status", "created_at"),
    )

    reference: Mapped[str]
    account_holder_id: Mapped[uuid.UUID]
    patient_id: Mapped[uuid.UUID | None]
    branch_id: Mapped[uuid.UUID | None]
    department_id: Mapped[uuid.UUID | None]
    source: Mapped[str]
    service_interest: Mapped[str | None]
    owner_staff_user_id: Mapped[uuid.UUID | None]
    status: Mapped[str] = mapped_column(server_default=text("'new'"))
    lost_reason: Mapped[str | None]
    converted_appointment_id: Mapped[uuid.UUID | None]
    billed_amount_paise: Mapped[int | None] = mapped_column(BigInteger)


class EnquiryLink(MutableRow, Base):
    """A call, conversation or booking that belongs to an enquiry (data LLD 3.11)."""

    __tablename__ = "enquiry_links"
    __table_args__ = (
        *mutable_keys(),
        tenant_fk("enquiry_id", "enquiries", ondelete="CASCADE"),
        tenant_fk("call_id", "calls"),
        tenant_fk("conversation_id", "conversations"),
        tenant_fk("appointment_id", "appointments"),
        CheckConstraint("num_nonnulls(call_id, conversation_id, appointment_id) = 1", name="one"),
        Index("ix_enquiry_links_enquiry", "tenant_id", "enquiry_id"),
    )

    enquiry_id: Mapped[uuid.UUID]
    call_id: Mapped[uuid.UUID | None]
    conversation_id: Mapped[uuid.UUID | None]
    appointment_id: Mapped[uuid.UUID | None]


class ReferralPartner(MutableRow, Base):
    """Who refers patients to the tenant; no fee or commission column, by design (data LLD 3.11)."""

    __tablename__ = "referral_partners"
    __table_args__ = (
        *mutable_keys(),
        tenant_fk("branch_id", "branches"),
        CheckConstraint("(kind = 'internal_branch') = (branch_id IS NOT NULL)", name="internal"),
        CheckConstraint("kind IN ('doctor', 'clinic', 'hospital', 'internal_branch')", name="kind"),
        CheckConstraint(r"phone ~ '^\+[1-9][0-9]{6,14}$'", name="phone"),
        CheckConstraint("status IN ('active', 'inactive')", name="status"),
        CheckConstraint("octet_length(link_token_hash) = 32", name="link_token_hash"),
        CheckConstraint("email = lower(email)", name="email_lower"),
        CheckConstraint(
            "char_length(name) BETWEEN 1 AND 120 AND char_length(registration_number) BETWEEN 1 AND "
            "100 AND char_length(email) BETWEEN 3 AND 254",
            name="text",
        ),
        Index(
            "ux_referral_partners_link",
            "link_token_hash",
            unique=True,
            postgresql_where=text("link_token_hash IS NOT NULL"),
        ),
    )

    kind: Mapped[str]
    name: Mapped[str]
    registration_number: Mapped[str | None]
    phone: Mapped[str | None]
    email: Mapped[str | None]
    branch_id: Mapped[uuid.UUID | None]
    link_token_hash: Mapped[bytes | None]
    link_issued_at: Mapped[datetime | None]
    link_revoked_at: Mapped[datetime | None]
    status: Mapped[str] = mapped_column(server_default=text("'active'"))


class Referral(MutableRow, Base):
    """A referral tracked to the visit (data LLD 3.11)."""

    __tablename__ = "referrals"
    __table_args__ = (
        *mutable_keys(),
        UniqueConstraint("tenant_id", "reference"),
        tenant_fk("referral_partner_id", "referral_partners"),
        tenant_fk("patient_id", "patients"),
        tenant_fk("account_holder_id", "account_holders"),
        tenant_fk("to_branch_id", "branches"),
        tenant_fk("department_id", "departments"),
        tenant_fk("doctor_id", "doctors"),
        tenant_fk("appointment_id", "appointments"),
        tenant_fk("consent_record_id", "consent_records"),
        tenant_fk("enquiry_id", "enquiries"),
        tenant_fk("letter_document_id", "documents"),
        CheckConstraint("referrer_updated_at IS NULL OR consent_record_id IS NOT NULL", name="update"),
        CheckConstraint(
            "(consent_requested_at IS NULL) = (consent_deadline_at IS NULL) AND "
            "(consent_deadline_at IS NULL OR consent_deadline_at > consent_requested_at)",
            name="consent_window",
        ),
        CheckConstraint(
            "status IN ('received', 'contacted', 'booked', 'seen', 'closed', 'declined')", name="status"
        ),
        CheckConstraint(
            "enc_key_version >= 1 AND (enc_key_version IS NOT NULL OR reason_ct IS NULL)",
            name="enc_key_version",
        ),
        CheckConstraint("char_length(reference) BETWEEN 1 AND 40", name="text"),
        Index("ix_referrals_partner", "tenant_id", "referral_partner_id", "created_at"),
    )

    reference: Mapped[str]
    referral_partner_id: Mapped[uuid.UUID]
    patient_id: Mapped[uuid.UUID | None]
    account_holder_id: Mapped[uuid.UUID | None]
    to_branch_id: Mapped[uuid.UUID]
    department_id: Mapped[uuid.UUID | None]
    doctor_id: Mapped[uuid.UUID | None]
    reason_ct: Mapped[bytes | None]
    enc_key_version: Mapped[int | None] = mapped_column(SmallInteger)
    letter_document_id: Mapped[uuid.UUID | None]
    status: Mapped[str] = mapped_column(server_default=text("'received'"))
    appointment_id: Mapped[uuid.UUID | None]
    enquiry_id: Mapped[uuid.UUID | None]
    consent_record_id: Mapped[uuid.UUID | None]
    consent_requested_at: Mapped[datetime | None]
    consent_deadline_at: Mapped[datetime | None]
    referrer_updated_at: Mapped[datetime | None]
