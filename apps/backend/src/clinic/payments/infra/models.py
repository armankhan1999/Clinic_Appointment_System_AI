"""Tables of the payments context (data LLD 3.12), created by tenant revision 0025: the gateway account,
intents, payments, refunds, events, settlements and reconciliation. The refund total is a trigger of that
revision.
"""

import uuid
from datetime import date, datetime
from typing import Any

from sqlalchemy import CHAR, BigInteger, CheckConstraint, Index, SmallInteger, UniqueConstraint, func, text
from sqlalchemy.orm import Mapped, mapped_column

from clinic.db.models import Base
from clinic.db.profiles import AppendOnlyRow, MutableRow, mutable_keys, tenant_fk


class PaymentGatewayAccount(MutableRow, Base):
    """A hospital's own merchant account, connected through the gateway's partner flow (data LLD 3.12)."""

    __tablename__ = "payment_gateway_accounts"
    __table_args__ = (
        *mutable_keys(),
        UniqueConstraint(
            "tenant_id", "provider", "merchant_account_id", name="uq_payment_gateway_accounts_merchant"
        ),
        tenant_fk("branch_id", "branches"),
        tenant_fk("connected_by", "staff_users"),
        CheckConstraint(
            "status <> 'active' OR (webhook_secret_ct IS NOT NULL AND (auth_kind <> 'oauth_partner' "
            "OR refresh_token_ct IS NOT NULL))",
            name="active",
        ),
        CheckConstraint("provider IN ('razorpay', 'cashfree', 'payu')", name="provider"),
        CheckConstraint("auth_kind IN ('oauth_partner', 'api_key')", name="auth_kind"),
        CheckConstraint("status IN ('connecting', 'active', 'revoked', 'disabled', 'error')", name="status"),
        CheckConstraint(
            "enc_key_version >= 1 AND (enc_key_version IS NOT NULL OR num_nonnulls(access_token_ct, "
            "refresh_token_ct, webhook_secret_ct) = 0)",
            name="enc_key_version",
        ),
        CheckConstraint("char_length(merchant_account_id) BETWEEN 1 AND 255", name="text"),
    )

    provider: Mapped[str]
    branch_id: Mapped[uuid.UUID | None]
    auth_kind: Mapped[str] = mapped_column(server_default=text("'oauth_partner'"))
    merchant_account_id: Mapped[str]
    access_token_ct: Mapped[bytes | None]
    refresh_token_ct: Mapped[bytes | None]
    access_expires_at: Mapped[datetime | None]
    refresh_expires_at: Mapped[datetime | None]
    webhook_secret_ct: Mapped[bytes | None]
    enc_key_version: Mapped[int | None] = mapped_column(SmallInteger)
    status: Mapped[str] = mapped_column(server_default=text("'connecting'"))
    revoked_at: Mapped[datetime | None]
    connected_by: Mapped[uuid.UUID | None]
    last_verified_at: Mapped[datetime | None]
    connected_at: Mapped[datetime | None]  # the latest connection; older revocations are ignored


class PaymentIntent(MutableRow, Base):
    """One request to collect a known amount for a known purpose (data LLD 3.12)."""

    __tablename__ = "payment_intents"
    __table_args__ = (
        *mutable_keys(),
        tenant_fk("gateway_account_id", "payment_gateway_accounts"),
        tenant_fk("appointment_id", "appointments"),
        tenant_fk("teleconsult_id", "teleconsults"),
        tenant_fk("insurance_case_id", "insurance_cases"),
        tenant_fk("patient_id", "patients"),
        tenant_fk("account_holder_id", "account_holders"),
        CheckConstraint("purpose <> 'opd_pay_to_confirm' OR appointment_id IS NOT NULL", name="subject"),
        CheckConstraint(
            "purpose IN ('opd_pay_to_confirm', 'teleconsult', 'counter', 'discharge_share', "
            "'deposit', 'other')",
            name="purpose",
        ),
        CheckConstraint("channel IN ('whatsapp_card', 'payment_link', 'counter_qr', 'web')", name="channel"),
        CheckConstraint(
            "status IN ('created', 'link_sent', 'paid', 'expired', 'cancelled', 'failed', "
            "'refunded', 'partially_refunded')",
            name="status",
        ),
        CheckConstraint("octet_length(request_hash) = 32", name="request_hash"),
        CheckConstraint("amount_paise >= 100", name="amount_paise"),
        CheckConstraint("currency = 'INR'", name="currency"),
        CheckConstraint("create_attempts BETWEEN 0 AND 3", name="create_attempts"),
        CheckConstraint(
            "char_length(provider_order_id) BETWEEN 1 AND 255 AND char_length(provider_link_id) "
            "BETWEEN 1 AND 255 AND char_length(idempotency_key) BETWEEN 1 AND 255",
            name="text",
        ),
        Index("ux_payment_intents_idempotency", "tenant_id", "idempotency_key", unique=True),
        Index(
            "ux_payment_intents_order",
            "gateway_account_id",
            "provider_order_id",
            unique=True,
            postgresql_where=text("provider_order_id IS NOT NULL"),
        ),
        Index(
            "ix_payment_intents_expiry",
            "expires_at",
            postgresql_where=text("status IN ('created', 'link_sent')"),
        ),
        # Revision 0041: an appointment is never charged twice through us.
        Index(
            "ix_payment_intents_cancel_pending",
            "link_cancel_pending_since",
            postgresql_where=text("link_cancel_pending_since IS NOT NULL"),
        ),
        Index(
            "ux_payment_intents_appointment_live",
            "tenant_id",
            "appointment_id",
            unique=True,
            postgresql_where=text(
                "appointment_id IS NOT NULL AND status IN "
                "('created', 'link_sent', 'paid', 'partially_refunded')"
            ),
        ),
    )

    gateway_account_id: Mapped[uuid.UUID]
    purpose: Mapped[str]
    appointment_id: Mapped[uuid.UUID | None]
    teleconsult_id: Mapped[uuid.UUID | None]
    insurance_case_id: Mapped[uuid.UUID | None]
    patient_id: Mapped[uuid.UUID | None]
    account_holder_id: Mapped[uuid.UUID | None]
    amount_paise: Mapped[int] = mapped_column(BigInteger)
    currency: Mapped[str] = mapped_column(CHAR(3), server_default=text("'INR'"))
    channel: Mapped[str]
    provider_order_id: Mapped[str | None]
    provider_link_id: Mapped[str | None]
    expires_at: Mapped[datetime]
    status: Mapped[str] = mapped_column(server_default=text("'created'"))
    idempotency_key: Mapped[str]
    request_hash: Mapped[bytes]
    create_attempts: Mapped[int] = mapped_column(SmallInteger, server_default=text("0"))
    # Revision 0041: the intent ended here but the gateway has not confirmed its link is cancelled.
    link_cancel_pending_since: Mapped[datetime | None]


class Payment(MutableRow, Base):
    """A payment the gateway reports, recorded only from a verified webhook or report (data LLD 3.12)."""

    __tablename__ = "payments"
    __table_args__ = (
        *mutable_keys(),
        UniqueConstraint("gateway_account_id", "provider_payment_id", name="uq_payments_provider"),
        tenant_fk("payment_intent_id", "payment_intents"),
        tenant_fk("gateway_account_id", "payment_gateway_accounts"),
        CheckConstraint("verified_via <> 'external' OR his_receipt_ref IS NOT NULL", name="external"),
        CheckConstraint("method IN ('upi', 'card', 'netbanking', 'wallet', 'other')", name="method"),
        CheckConstraint(
            "status IN ('authorized', 'captured', 'failed', 'refunded', 'partially_refunded')", name="status"
        ),
        CheckConstraint("verified_via IN ('webhook', 'reconciliation', 'external')", name="verified_via"),
        CheckConstraint("amount_paise > 0", name="amount_paise"),
        CheckConstraint(
            "char_length(provider_payment_id) BETWEEN 1 AND 255 AND char_length(his_receipt_ref) "
            "BETWEEN 1 AND 100",
            name="text",
        ),
        Index("ix_payments_intent", "tenant_id", "payment_intent_id"),
    )

    payment_intent_id: Mapped[uuid.UUID]
    gateway_account_id: Mapped[uuid.UUID]
    provider_payment_id: Mapped[str]
    method: Mapped[str]
    amount_paise: Mapped[int] = mapped_column(BigInteger)
    status: Mapped[str]
    captured_at: Mapped[datetime | None]
    verified_via: Mapped[str]
    his_receipt_ref: Mapped[str | None]


class Refund(MutableRow, Base):
    """A refund, always to the original payment method (data LLD 3.12)."""

    __tablename__ = "refunds"
    __table_args__ = (
        *mutable_keys(),
        tenant_fk("payment_id", "payments"),
        tenant_fk("requested_by", "staff_users"),
        tenant_fk("approved_by", "staff_users"),
        CheckConstraint(
            "approved_by IS NULL OR approved_by IS DISTINCT FROM requested_by", name="two_person"
        ),
        CheckConstraint("(rule = 'staff_request') = (requested_by IS NOT NULL)", name="requester"),
        CheckConstraint(
            "approved_by IS NOT NULL OR status IN ('requested', 'rejected') OR "
            "(NOT needs_approval AND status <> 'approved')",
            name="approval",
        ),
        CheckConstraint("rule IN ('auto_late_payment', 'auto_doctor_no_show', 'staff_request')", name="rule"),
        CheckConstraint("reason_code ~ '^[a-z0-9_]{1,40}$'", name="reason_code"),
        CheckConstraint(
            "status IN ('requested', 'approved', 'processing', 'processed', 'failed', 'rejected')",
            name="status",
        ),
        CheckConstraint("amount_paise > 0", name="amount_paise"),
        CheckConstraint(
            "char_length(provider_refund_id) BETWEEN 1 AND 255 AND char_length(idempotency_key) "
            "BETWEEN 1 AND 255",
            name="text",
        ),
        Index("ux_refunds_idempotency", "tenant_id", "idempotency_key", unique=True),
        Index(
            "ux_refunds_provider",
            "tenant_id",
            "provider_refund_id",
            unique=True,
            postgresql_where=text("provider_refund_id IS NOT NULL"),
        ),
    )

    payment_id: Mapped[uuid.UUID]
    amount_paise: Mapped[int] = mapped_column(BigInteger)
    rule: Mapped[str]
    reason_code: Mapped[str]
    requested_by: Mapped[uuid.UUID | None]
    approved_by: Mapped[uuid.UUID | None]
    # Set by the refund service from the tenant's refund tiers when the request is made (E19-S07-AC2).
    needs_approval: Mapped[bool] = mapped_column(server_default=text("true"))
    status: Mapped[str] = mapped_column(server_default=text("'requested'"))
    provider_refund_id: Mapped[str | None]
    idempotency_key: Mapped[str]
    processed_at: Mapped[datetime | None]


class PaymentEvent(AppendOnlyRow, Base):
    """Every verified state change of an intent, payment or refund, append-only (data LLD 3.12)."""

    __tablename__ = "payment_events"
    __table_args__ = (
        UniqueConstraint("tenant_id", "id"),
        tenant_fk("payment_intent_id", "payment_intents"),
        tenant_fk("payment_id", "payments"),
        tenant_fk("refund_id", "refunds"),
        tenant_fk("webhook_inbox_id", "webhook_inbox"),
        CheckConstraint("num_nonnulls(payment_intent_id, payment_id, refund_id) >= 1", name="subject"),
        CheckConstraint("source IN ('webhook', 'reconciliation', 'api_response')", name="source"),
        CheckConstraint("amount_paise >= 0", name="amount_paise"),
        CheckConstraint(
            "char_length(provider_event_id) BETWEEN 1 AND 255 AND char_length(event_type) BETWEEN 1 "
            "AND 100 AND char_length(old_status) BETWEEN 1 AND 40 AND char_length(new_status) "
            "BETWEEN 1 AND 40",
            name="text",
        ),
        Index(
            "ux_payment_events_provider",
            "tenant_id",
            "source",
            "provider_event_id",
            unique=True,
            postgresql_where=text("provider_event_id IS NOT NULL"),
        ),
        Index("ix_payment_events_intent", "tenant_id", "payment_intent_id", "occurred_at"),
    )

    payment_intent_id: Mapped[uuid.UUID | None]
    payment_id: Mapped[uuid.UUID | None]
    refund_id: Mapped[uuid.UUID | None]
    source: Mapped[str]
    provider_event_id: Mapped[str | None]
    event_type: Mapped[str]
    old_status: Mapped[str | None]
    new_status: Mapped[str]
    amount_paise: Mapped[int | None] = mapped_column(BigInteger)
    webhook_inbox_id: Mapped[uuid.UUID | None]
    occurred_at: Mapped[datetime]


class Settlement(MutableRow, Base):
    """A settlement batch the gateway paid into the hospital's bank account (data LLD 3.12)."""

    __tablename__ = "settlements"
    __table_args__ = (
        *mutable_keys(),
        UniqueConstraint(
            "tenant_id", "gateway_account_id", "provider_settlement_id", name="uq_settlements_provider"
        ),
        tenant_fk("gateway_account_id", "payment_gateway_accounts"),
        CheckConstraint("fees_paise >= 0 AND tax_paise >= 0 AND items_count >= 0", name="numbers"),
        CheckConstraint(
            "char_length(provider_settlement_id) BETWEEN 1 AND 255 AND char_length(utr) BETWEEN 1 AND 64",
            name="text",
        ),
    )

    gateway_account_id: Mapped[uuid.UUID]
    provider_settlement_id: Mapped[str]
    settled_on: Mapped[date]
    amount_paise: Mapped[int] = mapped_column(BigInteger)
    fees_paise: Mapped[int] = mapped_column(BigInteger, server_default=text("0"))
    tax_paise: Mapped[int] = mapped_column(BigInteger, server_default=text("0"))
    utr: Mapped[str | None]
    items_count: Mapped[int] = mapped_column(server_default=text("0"))
    fetched_at: Mapped[datetime] = mapped_column(server_default=func.now())


class ReconciliationRun(MutableRow, Base):
    """The daily reconciliation of one gateway account for one business day (data LLD 3.12)."""

    __tablename__ = "reconciliation_runs"
    __table_args__ = (
        *mutable_keys(),
        UniqueConstraint(
            "tenant_id", "gateway_account_id", "business_date", name="uq_reconciliation_runs_day"
        ),
        tenant_fk("gateway_account_id", "payment_gateway_accounts"),
        CheckConstraint("status IN ('running', 'completed', 'failed', 'not_reconciled')", name="status"),
        CheckConstraint("octet_length(counts_doc::text) <= 65536", name="counts_doc"),
        CheckConstraint("attempts >= 0", name="attempts"),
    )

    gateway_account_id: Mapped[uuid.UUID]
    business_date: Mapped[date]
    status: Mapped[str] = mapped_column(server_default=text("'running'"))
    attempts: Mapped[int] = mapped_column(SmallInteger, server_default=text("0"))
    started_at: Mapped[datetime] = mapped_column(server_default=func.now())
    finished_at: Mapped[datetime | None]
    counts_doc: Mapped[dict[str, Any]] = mapped_column(server_default=text("'{}'::jsonb"))


class ReconciliationItem(MutableRow, Base):
    """One gap found by a reconciliation run, worked to closure (data LLD 3.12)."""

    __tablename__ = "reconciliation_items"
    __table_args__ = (
        *mutable_keys(),
        tenant_fk("reconciliation_run_id", "reconciliation_runs", ondelete="CASCADE"),
        tenant_fk("payment_intent_id", "payment_intents"),
        tenant_fk("payment_id", "payments"),
        tenant_fk("refund_id", "refunds"),
        tenant_fk("settlement_id", "settlements"),
        tenant_fk("appointment_id", "appointments"),
        tenant_fk("owner_staff_user_id", "staff_users"),
        CheckConstraint(
            "status <> 'resolved' OR (resolution_note IS NOT NULL AND resolved_at IS NOT NULL)",
            name="resolved",
        ),
        CheckConstraint(
            "category IN ('paid_not_booked', 'booked_not_paid', 'missing_his_receipt', "
            "'amount_mismatch', 'refund_mismatch', 'settlement_differs', 'unknown_payment')",
            name="category",
        ),
        CheckConstraint("status IN ('open', 'assigned', 'resolved')", name="status"),
        CheckConstraint(
            "char_length(provider_payment_id) BETWEEN 1 AND 255 AND char_length(resolution_note) "
            "BETWEEN 1 AND 2000",
            name="text",
        ),
        Index(
            "ix_reconciliation_items_open",
            "tenant_id",
            "status",
            "created_at",
            postgresql_where=text("status <> 'resolved'"),
        ),
    )

    reconciliation_run_id: Mapped[uuid.UUID]
    category: Mapped[str]
    payment_intent_id: Mapped[uuid.UUID | None]
    payment_id: Mapped[uuid.UUID | None]
    refund_id: Mapped[uuid.UUID | None]
    settlement_id: Mapped[uuid.UUID | None]
    appointment_id: Mapped[uuid.UUID | None]
    provider_payment_id: Mapped[str | None]
    expected_paise: Mapped[int | None] = mapped_column(BigInteger)
    actual_paise: Mapped[int | None] = mapped_column(BigInteger)
    status: Mapped[str] = mapped_column(server_default=text("'open'"))
    owner_staff_user_id: Mapped[uuid.UUID | None]
    resolution_note: Mapped[str | None]
    resolved_at: Mapped[datetime | None]


class PaymentReceipt(MutableRow, Base):
    """The receipt sent to the patient and its posting to the HIS (data LLD 3.12)."""

    __tablename__ = "payment_receipts"
    __table_args__ = (
        *mutable_keys(),
        UniqueConstraint("tenant_id", "receipt_no", name="uq_payment_receipts_no"),
        tenant_fk("payment_id", "payments"),
        tenant_fk("document_id", "documents"),
        CheckConstraint("octet_length(his_tax_tags_doc::text) <= 65536", name="his_tax_tags_doc"),
        CheckConstraint(
            "his_post_status IN ('pending', 'posted', 'failed', 'not_applicable')", name="his_post_status"
        ),
        CheckConstraint(
            "char_length(receipt_no) BETWEEN 1 AND 40 AND char_length(his_receipt_ref) BETWEEN 1 AND 100",
            name="text",
        ),
        Index("ux_payment_receipts_payment", "tenant_id", "payment_id", unique=True),
    )

    payment_id: Mapped[uuid.UUID]
    receipt_no: Mapped[str]
    document_id: Mapped[uuid.UUID | None]
    his_tax_tags_doc: Mapped[dict[str, Any]] = mapped_column(server_default=text("'{}'::jsonb"))
    his_post_status: Mapped[str] = mapped_column(server_default=text("'pending'"))
    his_receipt_ref: Mapped[str | None]
    sent_at: Mapped[datetime | None]
