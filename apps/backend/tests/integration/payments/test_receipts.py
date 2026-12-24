"""E19-S06-T01: a captured payment gets one receipt, a PDF titled Payment receipt (not a tax invoice) with
the tax tags its row holds as the HIS supplied them and no tax computed, indexed as a generated document and
audited `receipt.issue` (E19-S06-AC1, AC5). A repeated delivery issues nothing more."""

import uuid
from datetime import UTC, datetime
from pathlib import Path

from sqlalchemy import func, select

from clinic.care.infra.models import Document
from clinic.compliance.infra.audit_log import SqlAuditWriter
from clinic.db.models import AuditLog
from clinic.payments.app.receipts import Receipts
from clinic.payments.infra.models import PaymentReceipt
from clinic.shared.db.unit_of_work import UnitOfWork
from clinic.shared.events import PAYMENT_CAPTURED
from clinic.shared.local_object_store import LocalObjectStore
from clinic.shared.messaging.envelope import Envelope
from clinic.shared.object_store import ObjectKey
from clinic.shared.tenancy import current_tenant

from .test_payment_safety import AUDIT_KEY, Factory, open_desk
from .test_reconcile import _paid_yesterday

TAGS = {"schema_version": 1, "taxable": "no", "rate_code": "GST-EXEMPT-OPD"}


def _captured(payment_id: uuid.UUID) -> Envelope:
    return Envelope(
        event_id=uuid.uuid7(),
        type=PAYMENT_CAPTURED.type,
        version=1,
        tenant_id=current_tenant().tenant_id,
        occurred_at=datetime(2026, 12, 23, 6, 0, tzinfo=UTC),
        aggregate_type="payment",
        aggregate_id=payment_id,
        traceparent=None,
        payload={"payment_id": str(payment_id), "payment_intent_id": str(uuid.uuid7())},
    )


async def test_a_captured_payment_gets_one_receipt_with_the_his_tax_tags(
    session_factory: Factory, tmp_path: Path
) -> None:
    desk = await open_desk(session_factory)
    payment_id = await _paid_yesterday(session_factory, desk, "pay_receipt")
    objects = LocalObjectStore(tmp_path)
    receipts = Receipts(objects, SqlAuditWriter(AUDIT_KEY))
    async with session_factory() as session:  # the line's tags, as the HIS sent them
        tagged = PaymentReceipt(id=uuid.uuid7(), payment_id=payment_id, receipt_no="RCPT-T1")
        tagged.his_tax_tags_doc = TAGS
        session.add(tagged)
        await session.commit()
    async with UnitOfWork(session_factory, current_tenant()) as uow:
        await receipts.issue(_captured(payment_id), uow)
    async with session_factory() as session:
        receipt = await session.scalar(select(PaymentReceipt).where(PaymentReceipt.payment_id == payment_id))
        assert receipt is not None
        assert receipt.document_id is not None
        document = await session.get(Document, receipt.document_id)
    assert document is not None
    assert (document.kind, document.source) == ("receipt", "generated")
    assert document.content_type == "application/pdf"
    assert document.object_key.startswith(f"{current_tenant().tenant_id}/receipts/")
    data = await objects.get(ObjectKey.parse(document.object_key), max_bytes=1_000_000)
    assert data.startswith(b"%PDF")
    assert len(data) == document.size_bytes
    for shown in (b"Payment receipt \\(not a tax invoice\\)", b"pay_receipt", b"INR 800.00", b"RCPT-T1"):
        assert shown in data
    for tag in (b"rate_code: GST-EXEMPT-OPD", b"taxable: no"):  # as the HIS sent them, nothing computed
        assert tag in data

    async with UnitOfWork(session_factory, current_tenant()) as uow:
        await receipts.issue(_captured(payment_id), uow)  # the same event delivered again
    async with session_factory() as session:
        counts = (
            await session.scalar(select(func.count()).select_from(PaymentReceipt)),
            await session.scalar(select(func.count(Document.id)).where(Document.kind == "receipt")),
        )
        audits = (
            await session.scalars(select(AuditLog.args_json).where(AuditLog.action == "receipt.issue"))
        ).all()
    assert counts == (1, 1)
    assert [entry["payment_id"] for entry in audits] == [str(payment_id)]


async def test_a_payment_without_tax_tags_says_none_were_supplied(
    session_factory: Factory, tmp_path: Path
) -> None:
    desk = await open_desk(session_factory)
    payment_id = await _paid_yesterday(session_factory, desk, "pay_untagged")
    objects = LocalObjectStore(tmp_path)
    async with UnitOfWork(session_factory, current_tenant()) as uow:
        await Receipts(objects, SqlAuditWriter(AUDIT_KEY)).issue(_captured(payment_id), uow)
    async with session_factory() as session:
        key = await session.scalar(
            select(Document.object_key)
            .join(PaymentReceipt, PaymentReceipt.document_id == Document.id)
            .where(PaymentReceipt.payment_id == payment_id)
        )
    assert key is not None
    data = await objects.get(ObjectKey.parse(key), max_bytes=1_000_000)
    assert b"None were supplied by the HIS for this payment." in data
