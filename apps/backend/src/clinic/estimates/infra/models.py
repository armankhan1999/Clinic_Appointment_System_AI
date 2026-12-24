"""Tables of the estimates context (data LLD 3.13), created by tenant revision 0025: payers, tariffs, itemised
estimates and the cashless-insurance case with its append-only clock events.
"""

import uuid
from datetime import date, datetime
from decimal import Decimal
from typing import Any

from sqlalchemy import BigInteger, CheckConstraint, Index, Numeric, SmallInteger, UniqueConstraint, func, text
from sqlalchemy.orm import Mapped, mapped_column

from clinic.db.models import Base
from clinic.db.profiles import AppendOnlyRow, MutableRow, mutable_keys, organisation_fk, tenant_fk


class Payer(MutableRow, Base):
    """An insurer, TPA or scheme with its non-payables and document checklist (data LLD 3.13)."""

    __tablename__ = "payers"
    __table_args__ = (
        *mutable_keys(),
        UniqueConstraint("tenant_id", "code"),
        organisation_fk(),
        CheckConstraint("code ~ '^[a-z0-9_]{1,40}$'", name="code"),
        CheckConstraint("kind IN ('insurer', 'tpa', 'government_scheme', 'corporate')", name="kind"),
        CheckConstraint("octet_length(non_payables_doc::text) <= 65536", name="non_payables_doc"),
        CheckConstraint("octet_length(checklist_doc::text) <= 65536", name="checklist_doc"),
        CheckConstraint("status IN ('active', 'inactive')", name="status"),
        CheckConstraint(
            "char_length(name) BETWEEN 1 AND 120 AND char_length(desk_contact) BETWEEN 3 AND 254", name="text"
        ),
    )

    code: Mapped[str]
    name: Mapped[str]
    kind: Mapped[str]
    non_payables_doc: Mapped[dict[str, Any]] = mapped_column(
        server_default=text("'{\"schema_version\": 1}'::jsonb")
    )
    checklist_doc: Mapped[dict[str, Any]] = mapped_column(
        server_default=text("'{\"schema_version\": 1}'::jsonb")
    )
    desk_contact: Mapped[str | None]
    status: Mapped[str] = mapped_column(server_default=text("'active'"))


class Tariff(MutableRow, Base):
    """A priced service, procedure, room or package, synced from the HIS (data LLD 3.13)."""

    __tablename__ = "tariffs"
    __table_args__ = (
        *mutable_keys(),
        UniqueConstraint(
            "tenant_id",
            "branch_id",
            "payer_id",
            "code",
            "effective_from",
            name="uq_tariffs_version",
            postgresql_nulls_not_distinct=True,
        ),
        tenant_fk("branch_id", "branches"),
        tenant_fk("payer_id", "payers"),
        CheckConstraint("kind IN ('service', 'procedure', 'room', 'package')", name="kind"),
        CheckConstraint("unit IN ('each', 'day', 'hour')", name="unit"),
        CheckConstraint("octet_length(package_doc::text) <= 65536", name="package_doc"),
        CheckConstraint("octet_length(his_tax_tags_doc::text) <= 65536", name="his_tax_tags_doc"),
        CheckConstraint("source IN ('his', 'local')", name="source"),
        CheckConstraint("status IN ('active', 'retired')", name="status"),
        CheckConstraint("amount_paise >= 0", name="amount_paise"),
        CheckConstraint("effective_to > effective_from", name="effective"),
        CheckConstraint(
            "char_length(code) BETWEEN 1 AND 100 AND char_length(name) BETWEEN 1 AND 120", name="text"
        ),
        Index("ix_tariffs_lookup", "tenant_id", "code", text("effective_from DESC")),
    )

    branch_id: Mapped[uuid.UUID | None]
    payer_id: Mapped[uuid.UUID | None]
    code: Mapped[str]
    name: Mapped[str]
    kind: Mapped[str]
    amount_paise: Mapped[int] = mapped_column(BigInteger)
    unit: Mapped[str] = mapped_column(server_default=text("'each'"))
    package_doc: Mapped[dict[str, Any] | None]
    his_tax_tags_doc: Mapped[dict[str, Any]] = mapped_column(
        server_default=text("'{\"schema_version\": 1}'::jsonb")
    )
    source: Mapped[str] = mapped_column(server_default=text("'his'"))
    synced_at: Mapped[datetime | None]
    effective_from: Mapped[date]
    effective_to: Mapped[date | None]
    status: Mapped[str] = mapped_column(server_default=text("'active'"))


class Estimate(MutableRow, Base):
    """An itemised cost estimate; a revision is a new row that supersedes the old one (data LLD 3.13)."""

    __tablename__ = "estimates"
    __table_args__ = (
        *mutable_keys(),
        UniqueConstraint("tenant_id", "reference", "version_no"),
        tenant_fk("patient_id", "patients"),
        tenant_fk("branch_id", "branches"),
        tenant_fk("department_id", "departments"),
        tenant_fk("doctor_id", "doctors"),
        tenant_fk("payer_id", "payers"),
        tenant_fk("supersedes_id", "estimates"),
        tenant_fk("document_id", "documents"),
        tenant_fk("issued_by", "staff_users"),
        CheckConstraint("total_paise = payer_share_paise + patient_share_paise", name="split"),
        CheckConstraint(
            "patient_share_max_paise IS NULL OR (patient_share_max_paise >= patient_share_paise AND "
            "patient_share_max_paise <= total_paise)",
            name="share_range",
        ),
        CheckConstraint(
            "status NOT IN ('issued', 'accepted') OR (issued_by IS NOT NULL AND document_id IS NOT "
            "NULL AND valid_until IS NOT NULL)",
            name="issued",
        ),
        CheckConstraint("status IN ('draft', 'issued', 'superseded', 'expired', 'accepted')", name="status"),
        CheckConstraint(
            "version_no >= 1 AND total_paise >= 0 AND payer_share_paise >= 0 AND patient_share_paise >= 0",
            name="numbers",
        ),
        CheckConstraint("enc_key_version >= 1", name="enc_key_version"),
        CheckConstraint("char_length(reference) BETWEEN 1 AND 40", name="text"),
    )

    reference: Mapped[str]
    patient_id: Mapped[uuid.UUID]
    branch_id: Mapped[uuid.UUID]
    department_id: Mapped[uuid.UUID | None]
    doctor_id: Mapped[uuid.UUID | None]
    payer_id: Mapped[uuid.UUID | None]
    procedure_ct: Mapped[bytes]
    enc_key_version: Mapped[int] = mapped_column(SmallInteger)
    version_no: Mapped[int] = mapped_column(server_default=text("1"))
    supersedes_id: Mapped[uuid.UUID | None]
    status: Mapped[str] = mapped_column(server_default=text("'draft'"))
    valid_until: Mapped[date | None]
    total_paise: Mapped[int] = mapped_column(BigInteger, server_default=text("0"))
    payer_share_paise: Mapped[int] = mapped_column(BigInteger, server_default=text("0"))
    patient_share_paise: Mapped[int] = mapped_column(BigInteger, server_default=text("0"))
    patient_share_max_paise: Mapped[int | None] = mapped_column(BigInteger)
    document_id: Mapped[uuid.UUID | None]
    issued_by: Mapped[uuid.UUID | None]
    issued_at: Mapped[datetime | None]


class EstimateLine(MutableRow, Base):
    """One line of an estimate, priced from a tariff (data LLD 3.13)."""

    __tablename__ = "estimate_lines"
    __table_args__ = (
        *mutable_keys(),
        UniqueConstraint("tenant_id", "estimate_id", "line_no", name="uq_estimate_lines_no"),
        tenant_fk("estimate_id", "estimates", ondelete="CASCADE"),
        tenant_fk("tariff_id", "tariffs"),
        CheckConstraint("tariff_id IS NOT NULL OR manual_reason IS NOT NULL", name="manual"),
        CheckConstraint("payable_by IN ('patient', 'payer', 'non_payable')", name="payable_by"),
        CheckConstraint(
            "line_no >= 1 AND quantity > 0 AND unit_price_paise >= 0 AND amount_paise >= 0", name="numbers"
        ),
        CheckConstraint(
            "char_length(description) BETWEEN 1 AND 500 AND char_length(manual_reason) BETWEEN 1 AND 500",
            name="text",
        ),
    )

    estimate_id: Mapped[uuid.UUID]
    line_no: Mapped[int] = mapped_column(SmallInteger)
    tariff_id: Mapped[uuid.UUID | None]
    description: Mapped[str]
    quantity: Mapped[Decimal] = mapped_column(Numeric(12, 3), server_default=text("1"))
    unit_price_paise: Mapped[int] = mapped_column(BigInteger)
    amount_paise: Mapped[int] = mapped_column(BigInteger)
    payable_by: Mapped[str]
    manual_reason: Mapped[str | None]


class InsuranceCase(MutableRow, Base):
    """A cashless-insurance admission followed from documents to settlement (data LLD 3.13)."""

    __tablename__ = "insurance_cases"
    __table_args__ = (
        *mutable_keys(),
        UniqueConstraint("tenant_id", "reference"),
        tenant_fk("patient_id", "patients"),
        tenant_fk("account_holder_id", "account_holders"),
        tenant_fk("branch_id", "branches"),
        tenant_fk("payer_id", "payers"),
        tenant_fk("estimate_id", "estimates"),
        CheckConstraint("policy_number_last4 ~ '^[A-Za-z0-9]{4}$'", name="policy_number_last4"),
        CheckConstraint(
            "status IN ('collecting_documents', 'preauth_submitted', 'preauth_query', "
            "'preauth_approved', 'preauth_rejected', 'enhancement_requested', "
            "'final_auth_requested', 'final_approved', 'discharged', 'settled', 'closed')",
            name="status",
        ),
        CheckConstraint("approved_amount_paise >= 0 AND patient_share_paise >= 0", name="amounts"),
        CheckConstraint("octet_length(checklist_doc::text) <= 65536", name="checklist_doc"),
        CheckConstraint(
            "enc_key_version >= 1 AND (enc_key_version IS NOT NULL OR "
            "num_nonnulls(policy_number_ct, member_id_ct) = 0)",
            name="enc_key_version",
        ),
        CheckConstraint(
            "char_length(reference) BETWEEN 1 AND 40 AND char_length(admission_ref) BETWEEN 1 AND 100",
            name="text",
        ),
        Index(
            "ix_insurance_cases_open",
            "tenant_id",
            "branch_id",
            "status",
            postgresql_where=text("status NOT IN ('settled', 'closed')"),
        ),
    )

    reference: Mapped[str]
    patient_id: Mapped[uuid.UUID]
    account_holder_id: Mapped[uuid.UUID | None]
    branch_id: Mapped[uuid.UUID]
    payer_id: Mapped[uuid.UUID]
    admission_ref: Mapped[str | None]
    is_emergency: Mapped[bool] = mapped_column(server_default=text("false"))
    policy_number_ct: Mapped[bytes | None]
    policy_number_last4: Mapped[str | None]
    member_id_ct: Mapped[bytes | None]
    enc_key_version: Mapped[int | None] = mapped_column(SmallInteger)
    status: Mapped[str] = mapped_column(server_default=text("'collecting_documents'"))
    estimate_id: Mapped[uuid.UUID | None]
    approved_amount_paise: Mapped[int | None] = mapped_column(BigInteger)
    patient_share_paise: Mapped[int | None] = mapped_column(BigInteger)
    # The payer's checklist as it was when the case opened (revision 0054, E20-S09-AC1).
    checklist_doc: Mapped[dict[str, Any]] = mapped_column(
        server_default=text("'{\"schema_version\": 1}'::jsonb")
    )


class InsuranceCaseEvent(AppendOnlyRow, Base):
    """The case timeline with the IRDAI clock events, append-only (data LLD 3.13)."""

    __tablename__ = "insurance_case_events"
    __table_args__ = (
        UniqueConstraint("tenant_id", "id"),
        tenant_fk("insurance_case_id", "insurance_cases"),
        tenant_fk("corrects_event_id", "insurance_case_events"),
        CheckConstraint(
            "(event = 'correction') = (corrects_event_id IS NOT NULL) AND (corrects_event_id IS "
            "NULL OR reason IS NOT NULL)",
            name="correction",
        ),
        CheckConstraint(
            "event IN ('documents_complete', 'preauth_submitted', 'preauth_decided', "
            "'enhancement_requested', 'final_auth_requested', 'final_approved', 'discharged', "
            "'status_note', 'correction')",
            name="event",
        ),
        CheckConstraint("source IN ('desk', 'his')", name="source"),
        CheckConstraint(
            "actor ~ '^(staff:[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}|his)$'",
            name="actor",
        ),
        CheckConstraint(
            "enc_key_version >= 1 AND (enc_key_version IS NOT NULL OR note_ct IS NULL)",
            name="enc_key_version",
        ),
        CheckConstraint("char_length(reason) BETWEEN 1 AND 500", name="text"),
        Index("ix_insurance_case_events_case", "tenant_id", "insurance_case_id", "recorded_at"),
    )

    insurance_case_id: Mapped[uuid.UUID]
    event: Mapped[str]
    recorded_at: Mapped[datetime] = mapped_column(server_default=func.now())
    source: Mapped[str]
    actor: Mapped[str]
    corrects_event_id: Mapped[uuid.UUID | None]
    reason: Mapped[str | None]
    note_ct: Mapped[bytes | None]
    enc_key_version: Mapped[int | None] = mapped_column(SmallInteger)


class InsuranceCaseDocument(MutableRow, Base):
    """A document collected for a case against the payer's checklist (data LLD 3.13)."""

    __tablename__ = "insurance_case_documents"
    __table_args__ = (
        *mutable_keys(),
        tenant_fk("insurance_case_id", "insurance_cases"),
        tenant_fk("document_id", "documents"),
        tenant_fk("confirmed_by", "staff_users"),
        CheckConstraint("extraction_status <> 'confirmed' OR confirmed_by IS NOT NULL", name="confirmed"),
        CheckConstraint(
            "doc_type IN ('policy_card', 'e_card', 'id_proof', 'prescription', 'investigation', "
            "'discharge_summary', 'other')",
            name="doc_type",
        ),
        CheckConstraint("checklist_item_code ~ '^[a-z0-9_]{1,40}$'", name="checklist_item_code"),
        CheckConstraint(
            "extraction_status IN ('none', 'pending', 'extracted', 'confirmed', 'rejected')",
            name="extraction_status",
        ),
        CheckConstraint(
            "enc_key_version >= 1 AND (enc_key_version IS NOT NULL OR extracted_ct IS NULL)",
            name="enc_key_version",
        ),
        Index("ix_insurance_case_documents_case", "tenant_id", "insurance_case_id"),
    )

    insurance_case_id: Mapped[uuid.UUID]
    document_id: Mapped[uuid.UUID]
    doc_type: Mapped[str]
    checklist_item_code: Mapped[str | None]
    extraction_status: Mapped[str] = mapped_column(server_default=text("'none'"))
    extracted_ct: Mapped[bytes | None]
    enc_key_version: Mapped[int | None] = mapped_column(SmallInteger)
    confirmed_by: Mapped[uuid.UUID | None]
    confirmed_at: Mapped[datetime | None]
