"""Rights requests: the identity check, then the decision (E02-S04-T03; E02-S04-AC2, AC4 to AC6). An access
approval gets its export, a correction is decided by staff with a reason, and a refusal sends the reason with
the grievance route and is audited."""

import json
import secrets
import uuid
from datetime import UTC, date, datetime, timedelta
from pathlib import Path
from typing import Final

import pytest
from sqlalchemy import func, select, text

from clinic.analytics.infra.models import ExportJob
from clinic.care.infra.models import Document
from clinic.channels.app.conversations import BODY
from clinic.channels.app.outbound import Notice, Sent
from clinic.channels.infra.models import Message
from clinic.compliance.app.rights import RightsKind, RightsRequests
from clinic.compliance.app.rights_decisions import Correction, RightsDecisions
from clinic.compliance.app.rights_export import OBJECT_CONTEXT, RightsExport
from clinic.compliance.infra.models import RightsRequest
from clinic.db.models import Patient
from clinic.identity.app.access import StaffPrincipal
from clinic.identity.app.staff_auth import Client
from clinic.patients.app.family_edits import MemberEdit
from clinic.shared.crypto import Crypto, LocalKeyWrapper
from clinic.shared.db.unit_of_work import UnitOfWork
from clinic.shared.errors import Conflict, PreconditionFailed, StepUpRequired, ValidationProblem
from clinic.shared.events import RIGHTS_EXPORT_REQUESTED
from clinic.shared.local_object_store import LocalObjectStore
from clinic.shared.messaging.envelope import Envelope
from clinic.shared.object_store import ObjectKey
from clinic.shared.tenancy import current_tenant

from ...unit.test_crypto import FakeKeyStore
from ..factories import future_slot, make_appointment, make_doctor
from .test_consent_desk import person
from .test_privacy_settings import ORIGIN, STEP_UP, KeptAudit, in_test_schema, principal, staff
from .test_rights_intake import DPO, Factory

DPO_EMAIL = "dpo@hospital.example"


class KeptNotices:
    def __init__(self) -> None:
        self.sent: list[Notice] = []

    async def notify(self, uow: UnitOfWork, notice: Notice) -> Sent:
        self.sent.append(notice)
        return Sent("queued", uuid.uuid7())


class KeptCorrections:
    def __init__(self, error: Exception | None = None) -> None:
        self.calls: list[tuple[uuid.UUID, MemberEdit, int]] = []
        self._error = error

    async def correct_person(
        self,
        principal: StaffPrincipal,
        person_id: uuid.UUID,
        change: MemberEdit,
        expected_version: int,
        client: Client,
    ) -> object:
        if self._error is not None:
            raise self._error
        self.calls.append((person_id, change, expected_version))
        return None


# A child of 10: their guardian may ask for a copy or erasure of their data (D-99).
CHILD_BORN: Final = date(datetime.now(UTC).year - 10, 1, 1)
PRINCIPAL_KINDS_TESTED: Final[tuple[RightsKind, ...]] = ("erasure", "access")


class Desk:
    def __init__(self, sessions: Factory, corrections: KeptCorrections | None = None) -> None:
        self.sessions = sessions
        self.audit = KeptAudit()
        self.notices = KeptNotices()
        self.corrections = corrections or KeptCorrections()
        self.rights = RightsRequests(sessions, self.audit)
        self.decisions = RightsDecisions(
            sessions, self.audit, self.notices, self.corrections, step_up_max_age=STEP_UP
        )

    async def dpo(self) -> StaffPrincipal:
        return principal(
            await staff(self.sessions, f"dpo-{uuid.uuid7().hex[:8]}@hospital.example"), "dpo", DPO
        )


async def signed_in(sessions: Factory, holder_id: uuid.UUID, ago: timedelta = timedelta(0)) -> None:
    """A patient app session opened with a one-time code (P8-S03), as PatientSessions.sign_in makes it."""
    async with UnitOfWork(sessions, current_tenant()) as uow:
        await in_test_schema(uow)
        await uow.session.execute(
            text(
                "insert into patient_sessions (account_holder_id, token_hash, verified_by, expires_at, "
                "created_at) values (:holder, :hash, 'otp_whatsapp', now() + interval '30 minutes', "
                "now() - cast(:ago as interval))"
            ),
            {"holder": holder_id, "hash": secrets.token_bytes(32), "ago": ago},
        )


async def end_link(sessions: Factory, holder_id: uuid.UUID, person_id: uuid.UUID) -> None:
    async with UnitOfWork(sessions, current_tenant()) as uow:
        await in_test_schema(uow)
        await uow.session.execute(
            text(
                "update family_links set status = 'revoked', revoked_at = now() "
                "where account_holder_id = :holder and patient_id = :person"
            ),
            {"holder": holder_id, "person": person_id},
        )


def export_envelope(request_id: uuid.UUID, job_id: uuid.UUID) -> Envelope:
    return Envelope(
        event_id=uuid.uuid7(),
        type=RIGHTS_EXPORT_REQUESTED.type,
        version=1,
        tenant_id=current_tenant().tenant_id,
        occurred_at=datetime.now(UTC),
        aggregate_type="rights_request",
        aggregate_id=request_id,
        traceparent=None,
        payload={"rights_request_id": str(request_id), "export_job_id": str(job_id)},
    )


async def save_dpo_contact(sessions: Factory) -> None:
    async with UnitOfWork(sessions, current_tenant()) as uow:
        await in_test_schema(uow)
        await uow.session.execute(
            text("insert into privacy_contacts (role, name, email) values ('dpo', 'Asha Rao', :email)"),
            {"email": DPO_EMAIL},
        )


async def request_row(sessions: Factory, request_id: uuid.UUID) -> RightsRequest:
    async with sessions() as session:
        row = await session.get(RightsRequest, request_id)
        assert row is not None
        return row


async def test_ac2_a_desk_request_is_verified_only_after_an_otp_sign_in_and_is_not_decided_before(
    session_factory: Factory,
) -> None:
    desk = Desk(session_factory)
    dpo = await desk.dpo()
    person_id, holder_id = await person(session_factory, None)
    logged = await desk.rights.log_by_staff(dpo, "access", "desk", person_id, ORIGIN)

    with pytest.raises(Conflict) as refused:
        await desk.decisions.decide(dpo, logged.id, "approved", logged.version, ORIGIN)
    assert refused.value.extensions["reason"] == "not_verified"
    with pytest.raises(Conflict) as unproven:
        await desk.decisions.verify_identity(dpo, logged.id, logged.version, ORIGIN)
    assert unproven.value.extensions["reason"] == "not_signed_in"

    await signed_in(session_factory, holder_id)
    with pytest.raises(PreconditionFailed):
        await desk.decisions.verify_identity(dpo, logged.id, logged.version + 1, ORIGIN)
    verified = await desk.decisions.verify_identity(dpo, logged.id, logged.version, ORIGIN)

    assert (verified.status, verified.account_holder_id, verified.version) == (
        "verified",
        holder_id,
        logged.version + 1,
    )
    assert desk.audit.entries[-1].action == "rights_request.verified"
    with pytest.raises(Conflict):  # once is enough
        await desk.decisions.verify_identity(dpo, logged.id, verified.version, ORIGIN)


async def test_ac4_an_approved_access_request_gets_one_export_of_this_hospitals_data(
    session_factory: Factory, tmp_path: Path
) -> None:
    desk = Desk(session_factory)
    dpo = await desk.dpo()
    person_id, holder_id = await person(session_factory, None)
    async with session_factory() as session:
        patient = await session.get(Patient, person_id)
        assert patient is not None
        visit = await make_appointment(
            session,
            doctor=await make_doctor(session, name="Dr. Export"),
            patient=patient,
            start=future_slot(),
        )
        reference = visit.ref
        await session.commit()
    asked = await desk.rights.log_by_holder(
        holder_id, "access", "web", person_id, ORIGIN, signed_in_with_otp=True
    )

    approved = await desk.decisions.decide(dpo, asked.id, "approved", asked.version, ORIGIN)

    assert approved.status == "in_progress"  # until the link and OTP viewer delivers it (P8-S05)
    row = await request_row(session_factory, asked.id)
    assert row.decided_by == dpo.user_id
    assert row.export_id is not None
    async with UnitOfWork(session_factory, current_tenant()) as uow:
        await in_test_schema(uow)
        job = await uow.session.get(ExportJob, row.export_id)
        assert job is not None
        assert (job.kind, job.status) == ("rights_access", "queued")
        queued = await uow.session.scalar(
            text("select count(*) from outbox_events where event_type = :type and aggregate_id = :id"),
            {"type": RIGHTS_EXPORT_REQUESTED.type, "id": asked.id},
        )
    assert queued == 1

    crypto = Crypto(FakeKeyStore(), LocalKeyWrapper(secrets.token_bytes(32)))
    export = RightsExport(crypto, LocalObjectStore(tmp_path), desk.audit)
    envelope = Envelope(
        event_id=uuid.uuid7(),
        type=RIGHTS_EXPORT_REQUESTED.type,
        version=1,
        tenant_id=current_tenant().tenant_id,
        occurred_at=datetime.now(UTC),
        aggregate_type="rights_request",
        aggregate_id=asked.id,
        traceparent=None,
        payload={"rights_request_id": str(asked.id), "export_job_id": str(row.export_id)},
    )
    for _ in range(2):  # a repeated delivery makes nothing more
        async with UnitOfWork(session_factory, current_tenant()) as uow:
            await export.build(envelope, uow)

    async with session_factory() as session:
        job = await session.get(ExportJob, row.export_id)
        assert job is not None
        assert job.status == "ready"
        assert job.document_id is not None
        documents = (await session.scalars(select(Document).where(Document.id == job.document_id))).all()
        made = await session.scalar(
            select(func.count())
            .select_from(Document)
            .where(Document.object_key.like(f"%/{OBJECT_CONTEXT}/%"))
        )
    assert made == 1
    assert [(d.kind, d.patient_id) for d in documents] == [("export", person_id)]
    key = ObjectKey(current_tenant().tenant_id, OBJECT_CONTEXT, row.export_id)
    content = json.loads(await LocalObjectStore(tmp_path).get(key, max_bytes=1_000_000))
    assert content["reference"] == asked.reference
    assert [p["full_name"] for p in content["persons"]] == ["Ravi Kumar"]
    assert [a["reference"] for a in content["persons"][0]["appointments"]] == [reference]
    assert content["counts"]["appointments"] == 1
    assert {"consents", "messages"} <= set(content)


async def test_ac5_a_correction_is_decided_by_staff_with_a_reason_through_the_identity_correction(
    session_factory: Factory,
) -> None:
    desk = Desk(session_factory)
    dpo = await desk.dpo()
    person_id, holder_id = await person(session_factory, None)
    asked = await desk.rights.log_by_holder(
        holder_id, "correction", "web", person_id, ORIGIN, signed_in_with_otp=True
    )
    fix = Correction(person_version=1, full_name="Ravi K. Sharma", date_of_birth=date(1980, 5, 1))

    with pytest.raises(ValidationProblem):  # no reason
        await desk.decisions.decide(dpo, asked.id, "approved", asked.version, ORIGIN, correction=fix)
    with pytest.raises(ValidationProblem):  # nothing to correct to
        await desk.decisions.decide(dpo, asked.id, "approved", asked.version, ORIGIN, reason="Matches ID")
    failing = Desk(session_factory, KeptCorrections(PreconditionFailed("changed")))
    with pytest.raises(PreconditionFailed):
        await failing.decisions.decide(
            dpo, asked.id, "approved", asked.version, ORIGIN, reason="Matches ID", correction=fix
        )
    assert (await request_row(session_factory, asked.id)).status == "verified"  # nothing recorded

    done = await desk.decisions.decide(
        dpo,
        asked.id,
        "approved",
        asked.version,
        ORIGIN,
        reason="  Matches the Aadhaar-free ID card  ",
        correction=fix,
    )

    assert done.status == "completed"
    assert desk.corrections.calls == [
        (person_id, MemberEdit(full_name="Ravi K. Sharma", date_of_birth=date(1980, 5, 1)), 1)
    ]
    row = await request_row(session_factory, asked.id)
    assert (row.decision_reason, row.decided_by) == ("Matches the Aadhaar-free ID card", dpo.user_id)
    assert row.completed_at is not None
    decided = desk.audit.entries[-1]
    assert (decided.action, decided.args["corrected"], decided.args["reason_given"]) == (
        "rights_request.decided",
        True,
        True,
    )
    assert "Aadhaar" not in json.dumps(decided.args)


async def test_ac6_a_refusal_sends_the_reason_and_the_grievance_route_and_closes_with_audit(
    session_factory: Factory,
) -> None:
    desk = Desk(session_factory)
    dpo = await desk.dpo()
    person_id, holder_id = await person(session_factory, None)
    asked = await desk.rights.log_by_holder(
        holder_id, "erasure", "web", person_id, ORIGIN, signed_in_with_otp=True
    )
    reason = "Records must be kept for three years under the clinical records rules."

    with pytest.raises(ValidationProblem):
        await desk.decisions.decide(dpo, asked.id, "rejected", asked.version, ORIGIN)
    stale = principal(dpo.user_id, "dpo", DPO, signed_in_ago=STEP_UP + timedelta(minutes=1))
    with pytest.raises(StepUpRequired):
        await desk.decisions.decide(stale, asked.id, "rejected", asked.version, ORIGIN, reason=reason)
    with pytest.raises(Conflict) as no_route:
        await desk.decisions.decide(dpo, asked.id, "rejected", asked.version, ORIGIN, reason=reason)
    assert no_route.value.extensions["reason"] == "dpo_contact_missing"
    await save_dpo_contact(session_factory)

    refused = await desk.decisions.decide(dpo, asked.id, "rejected", asked.version, ORIGIN, reason=reason)

    assert refused.status == "rejected"
    row = await request_row(session_factory, asked.id)
    assert (row.decision_reason, row.completed_at is not None) == (reason, True)
    [notice] = desk.notices.sent
    assert (notice.purpose, notice.account_holder_id, notice.patient_id) == (
        "rights_update",
        holder_id,
        person_id,
    )
    assert notice.values == {
        "reference": asked.reference,
        "reason": reason,
        "dpo_name": "Asha Rao",
        "dpo_email": DPO_EMAIL,
        "board": "Data Protection Board of India",
    }
    decided = desk.audit.entries[-1]
    assert (decided.action, decided.args["decision"], decided.args["status"]) == (
        "rights_request.decided",
        "rejected",
        "rejected",
    )
    assert reason not in json.dumps(decided.args)
    with pytest.raises(Conflict) as again:
        await desk.decisions.decide(dpo, asked.id, "approved", refused.version, ORIGIN)
    assert again.value.extensions["reason"] == "already_decided"


async def test_ac2_a_back_dated_request_does_not_count_a_sign_in_from_before_it_was_logged(
    session_factory: Factory,
) -> None:
    """Security review: `received_at` is the desk's to set, so the check runs from the row's stamped time."""
    desk = Desk(session_factory)
    dpo = await desk.dpo()
    person_id, holder_id = await person(session_factory, None)
    await signed_in(session_factory, holder_id, ago=timedelta(days=2))
    logged = await desk.rights.log_by_staff(
        dpo, "access", "desk", person_id, ORIGIN, received_at=datetime.now(UTC) - timedelta(days=3)
    )

    with pytest.raises(Conflict) as unproven:
        await desk.decisions.verify_identity(dpo, logged.id, logged.version, ORIGIN)
    assert unproven.value.extensions["reason"] == "not_signed_in"

    await signed_in(session_factory, holder_id)
    verified = await desk.decisions.verify_identity(dpo, logged.id, logged.version, ORIGIN)
    assert (verified.status, verified.account_holder_id) == ("verified", holder_id)
    assert desk.audit.entries[-1].args["account_holder_id"] == str(holder_id)  # the DPO sees who matched


async def test_a_family_link_ended_after_intake_stops_the_check_the_approval_and_the_export(
    session_factory: Factory, tmp_path: Path
) -> None:
    """Security review: the holder's link to the person is read again under the request's lock."""
    desk = Desk(session_factory)
    dpo = await desk.dpo()
    await save_dpo_contact(session_factory)
    person_id, holder_id = await person(session_factory, CHILD_BORN, "child", guardian=True)
    exported = await desk.rights.log_by_holder(
        holder_id, "access", "web", person_id, ORIGIN, signed_in_with_otp=True
    )
    queued = await desk.decisions.decide(dpo, exported.id, "approved", exported.version, ORIGIN)
    asked = await desk.rights.log_by_holder(
        holder_id, "access", "web", person_id, ORIGIN, signed_in_with_otp=True
    )
    pending = await desk.rights.log_by_holder(
        holder_id, "correction", "web", person_id, ORIGIN, signed_in_with_otp=False
    )
    await signed_in(session_factory, holder_id)
    await end_link(session_factory, holder_id, person_id)

    with pytest.raises(Conflict) as unlinked:
        await desk.decisions.verify_identity(dpo, pending.id, pending.version, ORIGIN)
    assert unlinked.value.extensions["reason"] == "link_ended"
    with pytest.raises(Conflict) as refused:
        await desk.decisions.decide(dpo, asked.id, "approved", asked.version, ORIGIN)
    assert refused.value.extensions["reason"] == "link_ended"
    row = await request_row(session_factory, asked.id)
    assert (row.status, row.export_id) == ("verified", None)

    job_id = (await request_row(session_factory, exported.id)).export_id
    assert job_id is not None
    assert queued.status == "in_progress"
    crypto = Crypto(FakeKeyStore(), LocalKeyWrapper(secrets.token_bytes(32)))
    async with UnitOfWork(session_factory, current_tenant()) as uow:
        await RightsExport(crypto, LocalObjectStore(tmp_path), desk.audit).build(
            export_envelope(exported.id, job_id), uow
        )
    async with session_factory() as session:
        job = await session.get(ExportJob, job_id)
        assert job is not None
        assert (job.status, job.document_id) == ("failed", None)
    assert desk.audit.entries[-1].action == "rights_request.export_refused"

    closed = await desk.decisions.decide(
        dpo, asked.id, "rejected", asked.version, ORIGIN, reason="The requester no longer acts for them."
    )
    assert closed.status == "rejected"
    assert desk.notices.sent == []  # the reason is not sent to a former holder
    assert desk.audit.entries[-1].args["link_ended"] is True


async def chat_about(
    sessions: Factory,
    crypto: Crypto,
    holder_id: uuid.UUID,
    person_id: uuid.UUID,
    said: str,
    *,
    unsent: str | None = None,
    sent: str | None = None,
) -> None:
    """A WhatsApp chat of `holder_id` about `person_id`, with one message from them, and optionally a notice
    refused at send (`unsent`, link ended) and one that went out (`sent`)."""
    account, conversation = uuid.uuid7(), uuid.uuid7()
    async with UnitOfWork(sessions, current_tenant()) as uow:
        await in_test_schema(uow)
        await uow.session.execute(
            text(
                "insert into channel_accounts (id, channel, provider, external_account_id) "
                "values (:id, 'whatsapp', 'meta_whatsapp_cloud', cast(cast(:id as uuid) as text))"
            ),
            {"id": account},
        )
        await uow.session.execute(
            text(
                "insert into conversations (id, channel_account_id, channel, external_thread_key_ct, "
                "external_thread_key_bidx, enc_key_version, bidx_key_version, account_holder_id, patient_id) "
                "values (:id, :account, 'whatsapp', 'sealed', sha256(uuid_send(:id)), 1, 1, :holder, :person)"
            ),
            {"id": conversation, "account": account, "holder": holder_id, "person": person_id},
        )
        keys = await crypto.keys(uow.context)
        messages = ((said, True, "received"), (unsent, False, "failed"), (sent, False, "sent"))
        for text_, inbound, status in messages:
            if text_ is None:
                continue
            message = uuid.uuid7()
            sealed = keys.seal(BODY, message, json.dumps({"text": text_}))
            uow.session.add(
                Message(
                    id=message,
                    conversation_id=conversation,
                    direction="inbound" if inbound else "outbound",
                    sender_kind="patient" if inbound else "system",
                    kind="text",
                    purpose=None if inbound else "notification",
                    body_ct=sealed.ciphertext,
                    enc_key_version=sealed.key_version,
                    status=status,
                    error_code="link_ended" if status == "failed" else None,
                    sent_at=datetime.now(UTC) if status == "sent" else None,
                    body_purge_after=datetime.now(UTC) + timedelta(days=30),
                )
            )


async def test_ac4_an_export_holds_the_requesters_chats_about_the_person_and_no_other_holders(
    session_factory: Factory, tmp_path: Path
) -> None:
    """Security review: another family member's chat about the same person is their personal data too."""
    desk = Desk(session_factory)
    dpo = await desk.dpo()
    person_id, holder_a = await person(session_factory, CHILD_BORN, "child", guardian=True)
    _, holder_b = await person(session_factory, None)
    async with UnitOfWork(session_factory, current_tenant()) as uow:
        await in_test_schema(uow)
        await uow.session.execute(
            text(
                "insert into family_links (account_holder_id, patient_id, relationship) "
                "values (:holder, :person, 'child')"
            ),
            {"holder": holder_b, "person": person_id},
        )
    crypto = Crypto(FakeKeyStore(), LocalKeyWrapper(secrets.token_bytes(32)))
    await chat_about(
        session_factory,
        crypto,
        holder_a,
        person_id,
        "A: please move Dad's visit",
        unsent="Written for the new holder, never sent",
        sent="Your visit moved to 11:00.",
    )
    await chat_about(session_factory, crypto, holder_b, person_id, "B: my own number changed")
    asked = await desk.rights.log_by_holder(
        holder_a, "access", "web", person_id, ORIGIN, signed_in_with_otp=True
    )
    await desk.decisions.decide(dpo, asked.id, "approved", asked.version, ORIGIN)
    job_id = (await request_row(session_factory, asked.id)).export_id
    assert job_id is not None

    async with UnitOfWork(session_factory, current_tenant()) as uow:
        await RightsExport(crypto, LocalObjectStore(tmp_path), desk.audit).build(
            export_envelope(asked.id, job_id), uow
        )

    key = ObjectKey(current_tenant().tenant_id, OBJECT_CONTEXT, job_id)
    content = json.loads(await LocalObjectStore(tmp_path).get(key, max_bytes=1_000_000))
    assert sorted(m["text"] for m in content["messages"]) == [
        "A: please move Dad's visit",
        "Your visit moved to 11:00.",
    ]  # never B's chat, nor a notice refused at send


async def test_ac2_only_the_requesters_own_sign_in_verifies_when_several_holders_are_linked(
    session_factory: Factory,
) -> None:
    """Security review: another family member's sign-in is not the requester's."""
    desk = Desk(session_factory)
    dpo = await desk.dpo()
    person_id, holder_a = await person(session_factory, CHILD_BORN, "child", guardian=True)
    _, holder_b = await person(session_factory, None)
    async with UnitOfWork(session_factory, current_tenant()) as uow:
        await in_test_schema(uow)
        await uow.session.execute(
            text(
                "insert into family_links (account_holder_id, patient_id, relationship) "
                "values (:holder, :person, 'child')"
            ),
            {"holder": holder_b, "person": person_id},
        )
    by_a = await desk.rights.log_by_holder(
        holder_a, "access", "web", person_id, ORIGIN, signed_in_with_otp=False
    )
    at_desk = await desk.rights.log_by_staff(dpo, "access", "desk", person_id, ORIGIN)
    await signed_in(session_factory, holder_b)
    shown = await desk.rights.get(dpo, at_desk.id)  # the DPO picks among these
    assert {h.account_holder_id for h in shown.linked_holders} == {holder_a, holder_b}
    assert [r.reference for r in await desk.rights.list_for_holder(holder_b)] == []  # B sees not A's

    with pytest.raises(Conflict) as not_a:
        await desk.decisions.verify_identity(dpo, by_a.id, by_a.version, ORIGIN)
    assert not_a.value.extensions["reason"] == "not_signed_in"
    with pytest.raises(Conflict) as other:
        await desk.decisions.verify_identity(dpo, by_a.id, by_a.version, ORIGIN, account_holder_id=holder_b)
    assert other.value.extensions["reason"] == "other_holder"
    with pytest.raises(Conflict) as unnamed:
        await desk.decisions.verify_identity(dpo, at_desk.id, at_desk.version, ORIGIN)
    assert unnamed.value.extensions["reason"] == "holder_not_named"
    with pytest.raises(Conflict) as named_a:
        await desk.decisions.verify_identity(
            dpo, at_desk.id, at_desk.version, ORIGIN, account_holder_id=holder_a
        )
    assert named_a.value.extensions["reason"] == "not_signed_in"
    with pytest.raises(ValidationProblem):
        await desk.decisions.verify_identity(
            dpo, at_desk.id, at_desk.version, ORIGIN, account_holder_id=uuid.uuid7()
        )

    await signed_in(session_factory, holder_a)
    verified = await desk.decisions.verify_identity(dpo, by_a.id, by_a.version, ORIGIN)
    assert verified.account_holder_id == holder_a
    named = await desk.decisions.verify_identity(
        dpo, at_desk.id, at_desk.version, ORIGIN, account_holder_id=holder_a
    )
    assert (named.status, named.account_holder_id) == ("verified", holder_a)


async def test_ac2_a_holder_linked_after_the_request_was_logged_cannot_verify_it(
    session_factory: Factory,
) -> None:
    """Security review: someone who joined the family afterwards is not who asked."""
    desk = Desk(session_factory)
    dpo = await desk.dpo()
    person_id, original = await person(session_factory, None, "parent")
    await end_link(session_factory, original, person_id)
    logged = await desk.rights.log_by_staff(dpo, "access", "desk", person_id, ORIGIN)
    _, newcomer = await person(session_factory, None)
    async with UnitOfWork(session_factory, current_tenant()) as uow:
        await in_test_schema(uow)
        await uow.session.execute(
            text(
                "insert into family_links (account_holder_id, patient_id, relationship) "
                "values (:holder, :person, 'child')"
            ),
            {"holder": newcomer, "person": person_id},
        )
    await signed_in(session_factory, newcomer)

    assert (await desk.rights.get(dpo, logged.id)).linked_holders == ()
    with pytest.raises(Conflict) as refused:
        await desk.decisions.verify_identity(dpo, logged.id, logged.version, ORIGIN)
    assert refused.value.extensions["reason"] == "no_linked_holder"
    with pytest.raises(ValidationProblem):
        await desk.decisions.verify_identity(
            dpo, logged.id, logged.version, ORIGIN, account_holder_id=newcomer
        )


async def test_d99_only_the_person_or_a_childs_guardian_may_ask_for_erasure_or_a_copy(
    session_factory: Factory,
) -> None:
    """User decision 1 Jan 2027 (D-99): a caregiver of an adult is refused at intake and at the desk's
    identity check; a guardian of a child, and the person themselves, are not."""
    desk = Desk(session_factory)
    dpo = await desk.dpo()
    adult_born = date(datetime.now(UTC).year - 40, 1, 1)
    adult_id, caregiver = await person(session_factory, adult_born, "parent")
    unknown_id, guardian_unknown = await person(session_factory, None, "child", guardian=True)
    child_id, guardian = await person(session_factory, CHILD_BORN, "child", guardian=True)
    self_id, self_holder = await person(session_factory, adult_born)

    for kind in PRINCIPAL_KINDS_TESTED:
        for holder, about in ((caregiver, adult_id), (guardian_unknown, unknown_id)):
            with pytest.raises(Conflict) as refused:
                await desk.rights.log_by_holder(holder, kind, "web", about, ORIGIN, signed_in_with_otp=True)
            assert refused.value.extensions["reason"] == "not_the_data_principal"
    kept = await desk.rights.log_by_holder(
        caregiver, "correction", "web", adult_id, ORIGIN, signed_in_with_otp=True
    )
    assert kept.status == "verified"  # other kinds keep the linked-family rule
    for kind in PRINCIPAL_KINDS_TESTED:
        by_guardian = await desk.rights.log_by_holder(
            guardian, kind, "web", child_id, ORIGIN, signed_in_with_otp=True
        )
        by_self = await desk.rights.log_by_holder(
            self_holder, kind, "web", self_id, ORIGIN, signed_in_with_otp=True
        )
        assert (by_guardian.status, by_self.status) == ("verified", "verified")

    at_desk = await desk.rights.log_by_staff(dpo, "erasure", "desk", adult_id, ORIGIN)
    await signed_in(session_factory, caregiver)
    with pytest.raises(Conflict) as at_check:
        await desk.decisions.verify_identity(dpo, at_desk.id, at_desk.version, ORIGIN)
    assert at_check.value.extensions["reason"] == "not_the_data_principal"
    assert (await request_row(session_factory, at_desk.id)).status == "awaiting_verification"


async def test_d99_a_child_who_turned_18_before_the_decision_is_refused_when_approved(
    session_factory: Factory,
) -> None:
    """The rule is read again under the row's lock: a pending request breaks it once the child is 18."""
    desk = Desk(session_factory)
    dpo = await desk.dpo()
    child_id, guardian = await person(session_factory, CHILD_BORN, "child", guardian=True)
    asked = await desk.rights.log_by_holder(
        guardian, "access", "web", child_id, ORIGIN, signed_in_with_otp=True
    )
    async with UnitOfWork(session_factory, current_tenant()) as uow:
        await in_test_schema(uow)
        await uow.session.execute(
            text("update patients set date_of_birth = :born where id = :id"),
            {"born": date(datetime.now(UTC).year - 19, 1, 1), "id": child_id},
        )

    with pytest.raises(Conflict) as refused:
        await desk.decisions.decide(dpo, asked.id, "approved", asked.version, ORIGIN)
    assert refused.value.extensions["reason"] == "not_the_data_principal"
    row = await request_row(session_factory, asked.id)
    assert (row.status, row.export_id) == ("verified", None)
    with pytest.raises(Conflict) as grown:
        await desk.rights.log_by_holder(guardian, "erasure", "web", child_id, ORIGIN, signed_in_with_otp=True)
    assert grown.value.extensions["reason"] == "not_the_data_principal"
