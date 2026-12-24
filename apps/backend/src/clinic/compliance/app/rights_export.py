"""The export of an approved access request (E02-S04-AC4; backend LLD 8.4 `exports`, data LLD 3.16).

`compliance.rights_export` handles `rights_request.export_requested` on the `exports` queue. In the tenant's
unit of work it re-reads the request and its export job, collects what this hospital holds about the request's
subject, writes one JSON file under the tenant's prefix of the object store, indexes it as a `documents` row
(kind export) and marks the job `ready`. The subject is the person the request names, or else the account
holder who asked with the person they registered as themselves: their profile, appointments, chat messages
and consent ledger rows. Row-level security keeps every read to this tenant.

The messages are the requester's own chats: the request's account holder's, and only those about the person
when the request names one. Chats other holders (family, caregivers) had about the same person also carry
those holders' own personal data, so they are not in the file (security review; E02-S04-AC4 names
"messages" without requiring third parties' chats).

If the holder's family link to the named person ended after the approval, the file is not made: the job
fails, and the request's history and the audit say why (`link_ended`).

A repeat finds the job no longer `queued` and does nothing. The object is written under the job's own key
before the row points at it, so a run that fails after the write leaves nothing a later run cannot replace.
The person gets the file only through the link and OTP viewer (P8-S05); no URL is made here.
"""

import hashlib
import json
from collections.abc import Sequence
from datetime import datetime
from typing import Any, Final
from uuid import UUID, uuid7

import structlog
from sqlalchemy import ColumnElement, or_, select

from clinic.analytics.infra.models import ExportJob
from clinic.care.infra.models import Document
from clinic.channels.app.conversations import BODY
from clinic.channels.infra.models import Conversation, Message
from clinic.compliance.app.rights import _event
from clinic.compliance.app.rights_decisions import link_ended
from clinic.compliance.infra.models import ConsentRecord, RightsRequest
from clinic.db.models import Appointment, Doctor, Organisation, Patient
from clinic.patients.app.family import HOLDER_PHONE, PERSON_PHONE
from clinic.patients.infra.models import AccountHolder, FamilyLink
from clinic.services.availability import utc_now
from clinic.shared.crypto import Crypto, TenantKeys
from clinic.shared.db.unit_of_work import UnitOfWork
from clinic.shared.events import RIGHTS_EXPORT_REQUESTED
from clinic.shared.messaging.envelope import Envelope
from clinic.shared.messaging.subscriptions import Subscription
from clinic.shared.object_store import ObjectKey, ObjectStore
from clinic.shared.ports import AuditEntry, AuditWriter

log = structlog.get_logger(__name__)

OBJECT_CONTEXT: Final = "rights-exports"
CONTENT_TYPE: Final = "application/json"
MAX_MESSAGES: Final = 20_000  # far above one person's chats; a larger history is cut and says so
READY: Final = "rights_request.export_ready"
REFUSED: Final = "rights_request.export_refused"


class RightsExport:
    def __init__(self, crypto: Crypto, objects: ObjectStore, audit: AuditWriter) -> None:
        self._crypto = crypto
        self._objects = objects
        self._audit = audit

    def subscription(self) -> Subscription:
        return Subscription("compliance.rights_export", "exports", (RIGHTS_EXPORT_REQUESTED,), self.build)

    async def build(self, envelope: Envelope, uow: UnitOfWork) -> None:
        session = uow.session
        job = await session.get(ExportJob, UUID(str(envelope.payload["export_job_id"])), with_for_update=True)
        row = await session.get(
            RightsRequest, UUID(str(envelope.payload["rights_request_id"])), with_for_update=True
        )
        if job is None or row is None or job.status != "queued" or row.export_id != job.id:
            log.info("rights_export_skipped", reason="not_queued")
            return
        if await link_ended(session, row):
            job.status = "failed"
            job.version += 1
            session.add(_event(row.id, "export_refused", "system", "link_ended"))
            self._audit.write(
                session,
                AuditEntry(
                    REFUSED,
                    "rights_requests",
                    str(row.id),
                    patient_id=row.patient_id,
                    args={"export_job_id": str(job.id), "reason": "link_ended"},
                ),
            )
            log.warning(REFUSED, reason="link_ended")
            return
        keys = await self._crypto.keys(uow.context)
        document = await self._content(uow, keys, row)
        data = json.dumps(document, ensure_ascii=False, indent=1, sort_keys=True).encode("utf-8")
        key = ObjectKey(uow.context.tenant_id, OBJECT_CONTEXT, job.id)
        await self._objects.put(key, data)
        stored = Document(
            id=uuid7(),
            patient_id=row.patient_id,
            kind="export",
            source="generated",
            object_key=str(key),
            content_type=CONTENT_TYPE,
            size_bytes=len(data),
            sha256=hashlib.sha256(data).digest(),
            scan_status="clean",  # made here from our own records, never uploaded
        )
        session.add(stored)
        await session.flush()
        counts = document["counts"]
        job.status, job.document_id, job.row_count = "ready", stored.id, sum(counts.values())
        job.version += 1
        session.add(_event(row.id, "export_ready", "system"))
        self._audit.write(
            session,
            AuditEntry(
                READY,
                "rights_requests",
                str(row.id),
                patient_id=row.patient_id,
                args={"export_job_id": str(job.id), "document_id": str(stored.id), **counts},
            ),
        )
        log.info(READY, **counts)

    async def _content(self, uow: UnitOfWork, keys: TenantKeys, row: RightsRequest) -> dict[str, Any]:
        session = uow.session
        holder = await session.get(AccountHolder, row.account_holder_id) if row.patient_id is None else None
        person_ids = [row.patient_id] if row.patient_id is not None else await _own_persons(uow, row)
        persons = (
            (
                await session.scalars(select(Patient).where(Patient.id.in_(person_ids)).order_by(Patient.id))
            ).all()
            if person_ids
            else []
        )
        appointments = await _appointments(uow, person_ids)
        consents = await _consents(uow, person_ids, holder.id if holder is not None else None)
        messages, cut = await _messages(uow, keys, row)
        organisation = await session.scalar(select(Organisation))
        return {
            "about": "The personal data this hospital holds about you, as asked for in your request.",
            "reference": row.reference,
            "generated_at": _time(utc_now()),
            "hospital": organisation.legal_name if organisation is not None else None,
            "account_holder": _holder(keys, holder) if holder is not None else None,
            "persons": [_person(keys, person, appointments.get(person.id, [])) for person in persons],
            "consents": consents,
            "messages": messages,
            "messages_cut_at": MAX_MESSAGES if cut else None,
            "counts": {
                "persons": len(persons),
                "appointments": sum(len(each) for each in appointments.values()),
                "consents": len(consents),
                "messages": len(messages),
            },
        }


async def _own_persons(uow: UnitOfWork, row: RightsRequest) -> list[UUID]:
    """The person the holder registered as themselves: a holder's own data, not their family's."""
    if row.account_holder_id is None:
        return []
    found = await uow.session.scalars(
        select(FamilyLink.patient_id).where(
            FamilyLink.account_holder_id == row.account_holder_id,
            FamilyLink.relationship == "self",
            FamilyLink.status == "active",
        )
    )
    return list(found)


async def _appointments(uow: UnitOfWork, person_ids: Sequence[UUID]) -> dict[UUID, list[dict[str, Any]]]:
    if not person_ids:
        return {}
    rows = await uow.session.execute(
        select(Appointment, Doctor.name)
        .join(Doctor, Doctor.id == Appointment.doctor_id)
        .where(Appointment.patient_id.in_(person_ids))
        .order_by(Appointment.start_time, Appointment.id)
    )
    found: dict[UUID, list[dict[str, Any]]] = {}
    for appointment, doctor in rows:
        found.setdefault(appointment.patient_id, []).append(
            {
                "reference": appointment.ref,
                "doctor": doctor,
                "start_time": _time(appointment.start_time),
                "end_time": _time(appointment.end_time),
                "status": appointment.status,
                "visit_type": appointment.visit_type,
                "consult_mode": appointment.consult_mode,
                "booked_at": _time(appointment.created_at),
            }
        )
    return found


async def _consents(
    uow: UnitOfWork, person_ids: Sequence[UUID], holder_id: UUID | None
) -> list[dict[str, Any]]:
    subjects: list[ColumnElement[bool]] = [ConsentRecord.patient_id.in_(person_ids)] if person_ids else []
    if holder_id is not None:
        subjects.append(ConsentRecord.account_holder_id == holder_id)
    if not subjects:
        return []
    rows = await uow.session.scalars(
        select(ConsentRecord).where(or_(*subjects)).order_by(ConsentRecord.recorded_at, ConsentRecord.id)
    )
    return [
        {
            "person_id": str(row.patient_id) if row.patient_id is not None else None,
            "purpose": row.purpose,
            "action": row.action,
            "channel": row.channel,
            "notice_version_id": str(row.notice_version_id),
            "recorded_at": _time(row.recorded_at),
        }
        for row in rows
    ]


async def _messages(
    uow: UnitOfWork, keys: TenantKeys, row: RightsRequest
) -> tuple[list[dict[str, Any]], bool]:
    """The request's account holder's chats, about the named person when there is one; never another
    holder's chat about them. Only what was said: inbound messages and outbound ones that were sent, never a
    notice refused at send (one written for a holder still linked, say). A request with no holder (never
    verified, so never exported) gets none."""
    if row.account_holder_id is None:
        return [], False
    chats: list[ColumnElement[bool]] = [Conversation.account_holder_id == row.account_holder_id]
    if row.patient_id is not None:
        chats.append(Conversation.patient_id == row.patient_id)
    rows = (
        await uow.session.execute(
            select(Message, Conversation.channel)
            .join(Conversation, Conversation.id == Message.conversation_id)
            .where(*chats, or_(Message.direction == "inbound", Message.sent_at.is_not(None)))
            .order_by(Message.created_at, Message.id)
            .limit(MAX_MESSAGES + 1)
        )
    ).all()
    found = [
        {
            "channel": channel,
            "direction": message.direction,
            "from": message.sender_kind,
            "at": _time(message.created_at),
            "text": _text(keys, message),
        }
        for message, channel in rows[:MAX_MESSAGES]
    ]
    return found, len(rows) > MAX_MESSAGES


def _text(keys: TenantKeys, message: Message) -> str | None:
    if message.body_ct is None:
        return None
    content = json.loads(keys.open_text(BODY, message.id, message.body_ct))
    if not isinstance(content, dict):
        return None
    value = content.get("text") or content.get("action")
    return str(value) if value is not None else None


def _holder(keys: TenantKeys, holder: AccountHolder) -> dict[str, Any]:
    phone = keys.open_text(HOLDER_PHONE, holder.id, holder.phone_ct) if holder.phone_ct else None
    return {
        "name": holder.display_name,
        "mobile": phone,
        "preferred_language": holder.preferred_locale,
        "preferred_channel": holder.preferred_channel,
        "registered_at": _time(holder.created_at),
    }


def _person(keys: TenantKeys, person: Patient, appointments: list[dict[str, Any]]) -> dict[str, Any]:
    phone = keys.open_text(PERSON_PHONE, person.id, person.phone_ct) if person.phone_ct else person.phone
    return {
        "id": str(person.id),
        "full_name": person.full_name,
        "date_of_birth": person.date_of_birth.isoformat() if person.date_of_birth else None,
        "sex": person.sex,
        "mobile": phone,
        "pincode": person.pincode,
        "preferred_language": person.preferred_locale,
        "registered_via": person.registered_via,
        "registered_at": _time(person.created_at),
        "appointments": appointments,
    }


def _time(value: datetime) -> str:
    return value.isoformat()
