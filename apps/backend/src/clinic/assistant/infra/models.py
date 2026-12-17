"""Tables of the assistant context (data LLD 3.8). `eval_cases` is of revision 0011."""

import uuid

from sqlalchemy import CheckConstraint, Index, SmallInteger, text
from sqlalchemy.orm import Mapped, mapped_column

from clinic.db.models import Base
from clinic.db.profiles import MutableRow, mutable_keys, tenant_fk


class EvalCase(MutableRow, Base):
    """A redacted, encrypted example for an evaluation suite; only approved ones are run."""

    __tablename__ = "eval_cases"
    __table_args__ = (
        *mutable_keys(),
        tenant_fk("patient_id", "patients"),
        tenant_fk("approved_by", "staff_users"),
        CheckConstraint("label_status IN ('draft', 'approved', 'retired')", name="label_status"),
        CheckConstraint(
            "suite IN ('patient_assistant', 'hindi', 'family_booking', 'whatsapp', 'department_guide', "
            "'emergency', 'complaint_tags', 'knowledge_answers', 'summaries', 'intent_tags', 'matcher', "
            "'bio_drafts')",
            name="suite",
        ),
        CheckConstraint(
            "source_kind IN ('staff_correction', 'answer_feedback', 'interaction_summary', "
            "'merge_decision', 'emergency_phrase', 'manual') "
            "AND (source_kind <> 'staff_correction' OR source_ref IS NOT NULL)",
            name="source",
        ),
        CheckConstraint(
            "octet_length(input_redacted_ct) <= 65536 AND octet_length(expected_ct) <= 65536 "
            "AND char_length(source_ref) BETWEEN 1 AND 200",
            name="lengths",
        ),
        Index(
            "ix_eval_cases_suite", "tenant_id", "suite", postgresql_where=text("label_status = 'approved'")
        ),
        Index(
            "ux_eval_cases_source_ref", "tenant_id", "source_kind", "source_ref", unique=True,
            postgresql_where=text("source_ref IS NOT NULL"),
        ),
        Index(
            "ix_eval_cases_patient", "tenant_id", "patient_id",
            postgresql_where=text("patient_id IS NOT NULL"),
        ),
    )  # fmt: skip

    suite: Mapped[str]
    source_kind: Mapped[str]
    source_id: Mapped[uuid.UUID | None]
    source_ref: Mapped[str | None]
    patient_id: Mapped[uuid.UUID | None]
    input_redacted_ct: Mapped[bytes]
    expected_ct: Mapped[bytes]
    enc_key_version: Mapped[int] = mapped_column(SmallInteger)
    label_status: Mapped[str] = mapped_column(server_default=text("'draft'"))
    approved_by: Mapped[uuid.UUID | None]
