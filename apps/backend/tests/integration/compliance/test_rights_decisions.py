"""Rights requests: the identity check, then the decision (E02-S04-T03; E02-S04-AC2, AC4 to AC6). An access
approval gets its export, a correction is decided by staff with a reason, and a refusal sends the reason with
the grievance route and is audited."""

import json
import secrets
import uuid
from datetime import UTC, date, datetime, timedelta
from pathlib import Path

import pytest
from sqlalchemy import func, select, text

from clinic.analytics.infra.models import ExportJob
from clinic.care.infra.models import Document
from clinic.channels.app.outbound import Notice, Sent
from clinic.compliance.app.rights import RightsRequests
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


async def signed_in(sessions: Factory, holder_id: uuid.UUID) -> None:
    """A patient app session opened with a one-time code (P8-S03), as PatientSessions.sign_in makes it."""
    async with UnitOfWork(sessions, current_tenant()) as uow:
        await in_test_schema(uow)
        await uow.session.execute(
            text(
                "insert into patient_sessions (account_holder_id, token_hash, verified_by, expires_at) "
                "values (:holder, :hash, 'otp_whatsapp', now() + interval '30 minutes')"
            ),
            {"holder": holder_id, "hash": secrets.token_bytes(32)},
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
