"""Payment receipts (E19-S06-T01; backend LLD 8.2 evt-payment_captured, render queue).

`payments.receipt` handles `payment.captured` on the `render` queue: it makes the payment's one
`payment_receipts` row, renders the PDF titled Payment receipt (not a tax invoice) with the hospital's name
and address, the amount, method, gateway payment ID, date and the tax tags exactly as the HIS supplied them
(`his_tax_tags_doc`; no tax is computed anywhere here), stores it under the tenant's prefix of the object
store, indexes it as a `documents` row (kind receipt) and writes audit `receipt.issue`.

A repeat does no second receipt: the row is unique per payment, its number derives from the payment, the
rendering is byte-stable and the object is written under the receipt's own key before the row points at it.
The patient opens it only through the link and OTP viewer (P8-S05), never through a URL of its own.
"""

import asyncio
import hashlib
import uuid
from typing import Final
from zoneinfo import ZoneInfo

import structlog
from sqlalchemy import select
from sqlalchemy.dialects.postgresql import insert

from clinic.care.infra.models import Document
from clinic.db.models import Appointment, ClinicSettings, Organisation
from clinic.org.infra.models import Branch
from clinic.payments.infra.models import Payment, PaymentIntent, PaymentReceipt
from clinic.payments.infra.receipt_pdf import ReceiptContent, render_receipt
from clinic.shared.db.unit_of_work import UnitOfWork
from clinic.shared.events import PAYMENT_CAPTURED
from clinic.shared.messaging.envelope import Envelope
from clinic.shared.messaging.subscriptions import Subscription
from clinic.shared.object_store import ObjectKey, ObjectStore
from clinic.shared.ports import AuditEntry, AuditWriter

log = structlog.get_logger(__name__)

OBJECT_CONTEXT: Final = "receipts"
CONTENT_TYPE: Final = "application/pdf"


def receipt_number(payment: Payment) -> str:
    """Stable for the payment, so a repeat finds the same number: the capture's day and the payment id's
    random tail (48 bits)."""
    day = (payment.captured_at or payment.created_at).strftime("%Y%m%d")
    return f"RCPT-{day}-{payment.id.hex[-12:].upper()}"


class Receipts:
    def __init__(self, objects: ObjectStore, audit: AuditWriter) -> None:
        self._objects = objects
        self._audit = audit

    def subscription(self) -> Subscription:
        return Subscription("payments.receipt", "render", (PAYMENT_CAPTURED,), self.issue)

    async def issue(self, envelope: Envelope, uow: UnitOfWork) -> None:
        session = uow.session
        payment = await session.get(Payment, uuid.UUID(str(envelope.payload["payment_id"])))
        if payment is None or payment.status != "captured":
            log.warning("receipt_not_issued", reason="payment_not_captured")
            return
        await session.execute(
            insert(PaymentReceipt)
            .values(id=uuid.uuid7(), payment_id=payment.id, receipt_no=receipt_number(payment))
            .on_conflict_do_nothing(index_elements=["tenant_id", "payment_id"])
        )
        receipt = await session.scalar(
            select(PaymentReceipt).where(PaymentReceipt.payment_id == payment.id).with_for_update()
        )
        if receipt is None:
            raise LookupError("the receipt row was not made")
        if receipt.document_id is not None:
            return  # issued before: a repeat delivery
        intent = await session.get(PaymentIntent, payment.payment_intent_id)
        if intent is None:
            raise LookupError("a payment without its intent")
        content, branch_id = await self._content(uow, payment, intent, receipt)
        data = await asyncio.to_thread(render_receipt, content)
        key = ObjectKey(uow.context.tenant_id, OBJECT_CONTEXT, receipt.id)
        await self._objects.put(key, data)
        document = Document(
            id=uuid.uuid7(),
            patient_id=intent.patient_id,
            branch_id=branch_id,
            appointment_id=intent.appointment_id,
            kind="receipt",
            source="generated",
            object_key=str(key),
            content_type=CONTENT_TYPE,
            size_bytes=len(data),
            sha256=hashlib.sha256(data).digest(),
            scan_status="clean",  # made here from our own records, never uploaded
        )
        session.add(document)
        await session.flush()
        receipt.document_id = document.id
        receipt.version += 1
        self._audit.write(
            session,
            AuditEntry(
                action="receipt.issue",
                entity_type="payment_receipt",
                entity_id=str(receipt.id),
                args={
                    "payment_id": str(payment.id),
                    "receipt_no": receipt.receipt_no,
                    "document_id": str(document.id),
                    "his_receipt_ref": receipt.his_receipt_ref,
                },
            ),
        )
        log.info("receipt_issued", payment_id=str(payment.id), receipt_id=str(receipt.id))

    async def _content(
        self, uow: UnitOfWork, payment: Payment, intent: PaymentIntent, receipt: PaymentReceipt
    ) -> tuple[ReceiptContent, uuid.UUID | None]:
        session = uow.session
        organisation = await session.scalar(select(Organisation))
        branch_id = None
        if intent.appointment_id is not None:
            branch_id = await session.scalar(
                select(Appointment.branch_id).where(Appointment.id == intent.appointment_id)
            )
        branch = await session.get(Branch, branch_id) if branch_id is not None else None
        own_zone = branch.timezone if branch is not None else None
        zone_name = own_zone or await session.scalar(select(ClinicSettings.timezone))
        zone = ZoneInfo(zone_name or "Asia/Kolkata")
        address = []
        if branch is not None:
            place = " ".join(part for part in (branch.city, branch.state_code, branch.pincode) if part)
            address = [line for line in (branch.name, branch.address, place) if line]
        name = organisation.legal_name if organisation is not None else "Hospital"
        paid_at = (payment.captured_at or payment.created_at).astimezone(zone)
        content = ReceiptContent(
            receipt_no=receipt.receipt_no,
            hospital_name=name,
            hospital_address=address,
            amount_paise=payment.amount_paise,
            method=payment.method,
            gateway_payment_id=payment.provider_payment_id,
            paid_at=paid_at,
            tax_tags=dict(receipt.his_tax_tags_doc or {}),
        )
        return content, branch_id
