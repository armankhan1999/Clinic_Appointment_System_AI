"""Non-database erasure steps (E02-S07-T01, T02; E02-S07-AC1, AC2, AC5, AC6; E02-S06-AC3; data LLD 5.3).

A store that fails is retried after its backoff and never before, the request stays in progress, a job
unfinished after 24 hours raises the alert, and no certificate is possible until the store recovers. The
subject's account is paused when the job opens. The checkpoints step deletes the subject's threads from the
three state tables and only this tenant's. A summary written after the job opened is erased before the
database step, which fails while one is left. Transcripts keep what a hold now covers. The knowledge search
uses every sealed number of the subject and fails when one does not open. Recordings and the person's own
copies are erased from the object store, never another tenant's object or one a held chat still shows.
"""

import hashlib
import secrets
import uuid
from datetime import UTC, datetime, timedelta
from pathlib import Path

import pytest
from sqlalchemy import select, text
from sqlalchemy.ext.asyncio import AsyncConnection, AsyncEngine
from structlog.testing import capture_logs

from clinic.assistant.infra.models import EvalCase
from clinic.care.infra.models import Document
from clinic.channels.app.outbound import HOLDER_WA_ID
from clinic.channels.infra.models import Call, InteractionSummary
from clinic.compliance.app.erasure import certificate_ready, redrive, retry_after
from clinic.compliance.app.erasure_db import Subject
from clinic.compliance.app.erasure_steps import (
    Checkpoints,
    Database,
    Documents,
    Recordings,
    StepDone,
    StepFailedError,
    StepRun,
    StepRunner,
    eval_cases,
    transcripts,
    vectors,
)
from clinic.compliance.infra.models import ErasureJob, ErasureStep
from clinic.config import Settings
from clinic.db.models import OutboxEvent
from clinic.identity.infra.models import PatientSession
from clinic.patients.app.family import PERSON_PHONE
from clinic.patients.infra.models import AccountHolder
from clinic.shared.crypto import Crypto, LocalKeyWrapper, TenantKeys
from clinic.shared.db import DbRouter, UnitOfWork
from clinic.shared.events import ERASURE_STEP_COMPLETED
from clinic.shared.local_object_store import LocalObjectStore
from clinic.shared.object_store import ObjectKey
from clinic.shared.tenancy import TENANT_1_ID, current_tenant

from ...unit.test_crypto import FakeKeyStore
from ..assistant.test_checkpoint_delete import add, rows
from ..test_agent_state_checkpoints import TENANT_B, empty_state, state_tx, thread
from ..test_outbox_relay import context
from ..test_tenant_foundation import schema_tx
from .test_consent_desk import Factory
from .test_erasure_db import Stores, _approve_erasure, _approved
from .test_retention_functions import _call, _chat, _hold, _person, maintenance
from .test_rights_decisions import Desk, request_row

__all__ = ["empty_state", "maintenance"]


class Clock:
    def __init__(self) -> None:
        self.now = datetime.now(UTC)

    def __call__(self) -> datetime:
        return self.now


def _job() -> ErasureJob:
    return ErasureJob(id=uuid.uuid7(), rights_request_id=uuid.uuid7(), approved_by=uuid.uuid7())


def _phone() -> str:
    return f"+9198{secrets.randbelow(10**8):08d}"


async def _keys(crypto: Crypto, router: DbRouter) -> TenantKeys:
    async with UnitOfWork(router, current_tenant()) as uow:
        return await crypto.keys(uow.context)


async def _summary(
    conn: AsyncConnection, tenant: uuid.UUID, conversation: uuid.UUID, call: uuid.UUID | None = None
) -> uuid.UUID:
    summary = uuid.uuid7()
    await conn.execute(
        text(
            "insert into interaction_summaries (tenant_id, id, conversation_id, call_id, kind, summary_ct, "
            "enc_key_version, model) values (:t, :id, :c, :call, 'conversation_close', '\\x01', 1, 'model')"
        ),
        {"t": tenant, "id": summary, "c": conversation, "call": call},
    )
    return summary


async def _eval_case(
    conn: AsyncConnection,
    tenant: uuid.UUID,
    *,
    patient: uuid.UUID | None = None,
    summary: uuid.UUID | None = None,
) -> uuid.UUID:
    case = uuid.uuid7()
    await conn.execute(
        text(
            "insert into eval_cases (tenant_id, id, suite, source_kind, source_id, patient_id, "
            "input_redacted_ct, expected_ct, enc_key_version) values (:t, :id, 'summaries', :kind, :source, "
            ":patient, '\\x01', '\\x01', 1)"
        ),
        {
            "t": tenant,
            "id": case,
            "kind": "interaction_summary" if summary else "manual",
            "source": summary,
            "patient": patient,
        },
    )
    return case


async def _cases_left(router: DbRouter, ids: list[uuid.UUID]) -> list[uuid.UUID]:
    async with UnitOfWork(router, current_tenant()) as uow:
        return list(await uow.session.scalars(select(EvalCase.id).where(EvalCase.id.in_(ids))))


async def _summaries_left(router: DbRouter, ids: list[uuid.UUID]) -> list[uuid.UUID]:
    async with UnitOfWork(router, current_tenant()) as uow:
        return list(
            await uow.session.scalars(select(InteractionSummary.id).where(InteractionSummary.id.in_(ids)))
        )


async def _steps(router: DbRouter, job_id: uuid.UUID) -> dict[str, ErasureStep]:
    async with UnitOfWork(router, current_tenant()) as uow:
        found = await uow.session.scalars(select(ErasureStep).where(ErasureStep.erasure_job_id == job_id))
        return {step.step: step for step in found}


def test_retries_wait_five_minutes_then_double_to_at_most_six_hours_with_jitter() -> None:
    assert timedelta(minutes=4) <= retry_after(1) <= timedelta(minutes=6)
    assert timedelta(minutes=8) <= retry_after(2) <= timedelta(minutes=12)
    assert retry_after(20) <= timedelta(hours=6) * 1.2


async def test_ac6_a_failing_store_is_retried_after_its_backoff_and_blocks_the_certificate_until_it_recovers(
    settings: Settings, session_factory: Factory, maintenance: DbRouter, tmp_path: Path
) -> None:
    desk = Desk(session_factory)
    request_id, job_id, _, holder_id = await _approve_erasure(desk, session_factory)
    signed_in = uuid.uuid7()
    async with UnitOfWork(maintenance, current_tenant()) as uow:
        uow.session.add(
            PatientSession(
                id=signed_in,
                account_holder_id=holder_id,
                token_hash=secrets.token_bytes(32),
                verified_by="otp_sms",
                expires_at=datetime.now(UTC) + timedelta(days=1),
            )
        )
    stores, calls = Stores(settings, tmp_path), []

    async def flaky(run: StepRun) -> StepDone:
        calls.append(run.now)
        if len(calls) == 1:
            raise OSError("store unreachable")
        return StepDone("done", 0, {"found": 0})

    stores.runners["vectors"] = flaky
    clock = Clock()
    erasure = stores.erasure(clock=clock)

    async def deliver() -> None:
        async with UnitOfWork(maintenance, current_tenant()) as uow:
            await erasure.advance(_approved(request_id, job_id), uow)

    await deliver()
    steps = await _steps(maintenance, job_id)
    assert (steps["vectors"].status, steps["vectors"].attempts, steps["vectors"].error_code) == (
        "failed",
        1,
        "OSError",
    )
    assert steps["db_rows"].status == "pending"  # the database waits for the store
    assert not certificate_ready(steps)
    assert (await request_row(session_factory, request_id)).status == "in_progress"
    async with UnitOfWork(maintenance, current_tenant()) as uow:  # paused: no sign-in, booking or chat
        status = await uow.session.scalar(select(AccountHolder.status).where(AccountHolder.id == holder_id))
        ended = await uow.session.scalar(
            select(PatientSession.revoked_at).where(PatientSession.id == signed_in)
        )
    assert status == "blocked"
    assert ended is not None

    clock.now += timedelta(minutes=1)  # inside the backoff: not retried
    await deliver()
    assert len(calls) == 1

    with capture_logs() as logs:
        async with UnitOfWork(maintenance, current_tenant()) as uow:
            await redrive(uow, clock.now + timedelta(hours=25))
    assert [entry["jobs"] for entry in logs if entry["event"] == "erasure_overdue"] == [1]

    clock.now += timedelta(minutes=10)  # past the longest first backoff (6 minutes)
    await deliver()
    steps = await _steps(maintenance, job_id)
    assert len(calls) == 2
    assert (steps["vectors"].status, steps["vectors"].attempts) == ("done", 2)
    assert steps["db_rows"].status == "done"
    assert certificate_ready(steps)
    async with UnitOfWork(maintenance, current_tenant()) as uow:
        completed = list(
            await uow.session.scalars(
                select(OutboxEvent.payload).where(
                    OutboxEvent.event_type == ERASURE_STEP_COMPLETED.type,
                    OutboxEvent.aggregate_id == request_id,
                )
            )
        )
    assert sorted(each["step"] for each in completed) == ["caches", "db_rows", "his_notice", "vectors"]


async def test_ac1_the_checkpoints_step_deletes_the_threads_of_its_tenant_only(
    settings: Settings, migrator_engine: AsyncEngine, maintenance: DbRouter, empty_state: None
) -> None:
    at = datetime.now(UTC)
    async with schema_tx(migrator_engine, settings.db_test_schema, TENANT_1_ID) as conn:
        person_id, holder_id = await _person(conn, TENANT_1_ID, _phone())
        chat = await _chat(conn, TENANT_1_ID, holder_id, person_id, at, 0)
    mine, theirs = f"{TENANT_1_ID}:{chat}", thread(TENANT_B)
    async with state_tx(migrator_engine, settings, TENANT_1_ID) as conn:
        await add(conn, mine, at)
    async with state_tx(migrator_engine, settings, TENANT_B) as conn:
        await add(conn, theirs, at)
    job = ErasureJob(id=uuid.uuid7(), rights_request_id=uuid.uuid7(), approved_by=uuid.uuid7())
    step = Checkpoints(settings.db_test_agent_state_schema)

    crypto = Crypto(FakeKeyStore(), LocalKeyWrapper(secrets.token_bytes(32)))
    async with UnitOfWork(maintenance, context(TENANT_1_ID)) as uow:
        subject, keys = Subject(person_id, holder_id), await crypto.keys(uow.context)
        done = await step(StepRun(uow.session, job, subject, {"threads": [mine, theirs]}, at, keys))

    assert (done.status, done.evidence["checkpoints_deleted"]) == ("done", 1)
    assert await rows(migrator_engine, settings, TENANT_1_ID, mine) == (0, 0, 0)
    assert await rows(migrator_engine, settings, TENANT_B, theirs) == (1, 1, 1)  # another tenant's: unseen


async def test_a_summary_written_after_the_job_opened_is_erased_before_the_database_step(
    settings: Settings, session_factory: Factory, maintenance: DbRouter, tmp_path: Path
) -> None:
    desk = Desk(session_factory)
    request_id, job_id, _, holder_id = await _approve_erasure(desk, session_factory)
    stores, late = Stores(settings, tmp_path), list[uuid.UUID]()
    stores.runners["transcripts"] = transcripts

    async def a_call_ends_meanwhile(run: StepRun) -> StepDone:
        call, summary = uuid.uuid7(), uuid.uuid7()
        run.session.add(
            Call(
                id=call,
                account_holder_id=holder_id,
                direction="inbound",
                did_number="08000000000",
                provider="exotel",
                provider_call_id=call.hex,
                started_at=run.now,
                transcript_ct=b"\x01",
                enc_key_version=1,
            )
        )
        await run.session.flush()
        run.session.add(
            InteractionSummary(
                id=summary, call_id=call, kind="call", summary_ct=b"\x01", enc_key_version=1, model="model"
            )
        )
        late.extend((call, summary))
        return StepDone("done", 0, {"found": 0})

    stores.runners["vectors"] = a_call_ends_meanwhile
    async with UnitOfWork(maintenance, current_tenant()) as uow:
        await stores.erasure().advance(_approved(request_id, job_id), uow)

    steps = await _steps(maintenance, job_id)
    reopened = steps["transcripts"]
    assert (reopened.status, reopened.items_affected) == ("done", 2)
    assert reopened.evidence_doc["result"] == {
        "transcripts_cleared": 1,
        "summaries_deleted": 1,
        "kept_for_holds": {},
    }
    assert [each["status"] for each in reopened.evidence_doc["earlier"]] == ["not_applicable"]
    assert steps["db_rows"].status == "done"
    call, summary = late
    async with UnitOfWork(maintenance, current_tenant()) as uow:
        assert await uow.session.scalar(select(Call.transcript_ct).where(Call.id == call)) is None
    assert await _summaries_left(maintenance, [summary]) == []


async def test_the_database_step_fails_while_a_summary_of_the_subject_is_left(
    settings: Settings, migrator_engine: AsyncEngine, maintenance: DbRouter
) -> None:
    tenant, now = current_tenant().tenant_id, datetime.now(UTC)
    async with schema_tx(migrator_engine, settings.db_test_schema, tenant) as conn:
        person_id, holder_id = await _person(conn, tenant, _phone())
        await _summary(conn, tenant, await _chat(conn, tenant, holder_id, person_id, now, 0))
        # The subject's call, summarised in a chat of someone else's that no hold covers.
        stranger, stranger_holder = await _person(conn, tenant, _phone())
        elsewhere = await _chat(conn, tenant, stranger_holder, stranger, now, 0)
        await _summary(conn, tenant, elsewhere, await _call(conn, tenant, holder_id, now))
    keys = await _keys(Crypto(FakeKeyStore(), LocalKeyWrapper(secrets.token_bytes(32))), maintenance)
    step = Database(settings.db_test_agent_state_schema)

    with pytest.raises(StepFailedError) as failed:
        async with UnitOfWork(maintenance, current_tenant()) as uow:
            await step(StepRun(uow.session, _job(), Subject(person_id, holder_id), {}, now, keys))

    assert (failed.value.code, failed.value.details) == (
        "identifiers_left",
        {"left": {"interaction_summaries": 2, "call_transcripts": 1}},
    )


async def test_ac3_the_chat_steps_keep_what_a_hold_now_covers_and_stop_for_a_held_subject(
    settings: Settings, migrator_engine: AsyncEngine, maintenance: DbRouter, empty_state: None
) -> None:
    tenant, now = current_tenant().tenant_id, datetime.now(UTC)
    async with schema_tx(migrator_engine, settings.db_test_schema, tenant) as conn:
        person_id, holder_id = await _person(conn, tenant, _phone())
        other, _ = await _person(conn, tenant, _phone())
        shared_chat = await _chat(conn, tenant, holder_id, other, now, 0)
        own_chat = await _chat(conn, tenant, holder_id, person_id, now, 0)
        shared, own = await _summary(conn, tenant, shared_chat), await _summary(conn, tenant, own_chat)
        cases = [
            await _eval_case(conn, tenant, summary=shared),
            await _eval_case(conn, tenant, patient=person_id),
        ]
        await _hold(conn, tenant, other)  # placed after the inventory listed all of them
    threads = [f"{tenant}:{shared_chat}", f"{tenant}:{own_chat}"]
    async with state_tx(migrator_engine, settings, tenant) as conn:
        for each in threads:
            await add(conn, each, now)
    keys = await _keys(Crypto(FakeKeyStore(), LocalKeyWrapper(secrets.token_bytes(32))), maintenance)
    subject = Subject(person_id, holder_id)
    steps: dict[str, tuple[StepRunner, dict[str, list[str]]]] = {
        "checkpoints": (Checkpoints(settings.db_test_agent_state_schema), {"threads": threads}),
        "eval_cases": (eval_cases, {"cases": [str(each) for each in cases]}),
        "transcripts": (transcripts, {"calls": [], "summaries": [str(shared), str(own)]}),
        "vectors": (vectors, {}),
    }

    async def run(name: str) -> StepDone:
        step, inventory = steps[name]
        async with UnitOfWork(maintenance, current_tenant()) as uow:
            return await step(StepRun(uow.session, _job(), subject, inventory, now, keys))

    assert (await run("checkpoints")).evidence["kept_for_holds"] == {"threads": 1}
    assert await rows(migrator_engine, settings, tenant, threads[0]) == (1, 1, 1)
    assert await rows(migrator_engine, settings, tenant, threads[1]) == (0, 0, 0)
    assert (await run("eval_cases")).evidence["kept_for_holds"] == {"cases": 1}
    assert await _cases_left(maintenance, cases) == cases[:1]
    assert (await run("transcripts")).evidence == {
        "transcripts_cleared": 0,
        "summaries_deleted": 1,
        "kept_for_holds": {"summaries": 1},
    }
    assert await _summaries_left(maintenance, [shared, own]) == [shared]

    async with schema_tx(migrator_engine, settings.db_test_schema, tenant) as conn:
        await _hold(conn, tenant, person_id)
    for name in steps:
        with pytest.raises(StepFailedError) as failed:
            await run(name)
        assert failed.value.code == "held"
    assert await _summaries_left(maintenance, [shared, own]) == [shared]


async def test_ac2_the_knowledge_search_uses_every_sealed_number_and_fails_closed(
    settings: Settings, migrator_engine: AsyncEngine, maintenance: DbRouter
) -> None:
    tenant, now, phone = current_tenant().tenant_id, datetime.now(UTC), _phone()
    async with schema_tx(migrator_engine, settings.db_test_schema, tenant) as conn:
        person_id, holder_id = await _person(conn, tenant, phone)
    keys = await _keys(Crypto(FakeKeyStore(), LocalKeyWrapper(secrets.token_bytes(32))), maintenance)
    person, wa_id = keys.seal(PERSON_PHONE, person_id, phone), keys.seal(HOLDER_WA_ID, holder_id, phone[1:])
    async with schema_tx(migrator_engine, settings.db_test_schema, tenant) as conn:
        await conn.execute(
            text(
                "update patients set phone = null, phone_ct = :ct, phone_bidx = :b, phone_last4 = :last4, "
                "enc_key_version = :v, bidx_key_version = 1 where id = :id"
            ),
            {
                "id": person_id,
                "ct": person.ciphertext,
                "v": person.key_version,
                "last4": phone[-4:],
                "b": _bidx(phone),
            },
        )
        await conn.execute(
            text(
                "update account_holders set whatsapp_wa_id_ct = :ct, whatsapp_wa_id_bidx = :b, "
                "enc_key_version = :v, bidx_key_version = 1 where id = :id"
            ),
            {"id": holder_id, "ct": wa_id.ciphertext, "v": wa_id.key_version, "b": _bidx(f"wa{phone}")},
        )

        national = phone[-10:]
        gaps = {}
        for name, question in (
            ("theirs", f"call me on {national} about fees"),
            ("spaced", f"my no. is +91 {national[:5]} {national[5:]}"),
            ("dashed", f"ring ({national[:5]})-{national[5:]} pls"),
            ("devanagari", "फ़ोन " + national.translate(str.maketrans("0123456789", "०१२३४५६७८९"))),
            ("other", "parking fees? token 12, room 4"),
        ):
            gaps[name] = await conn.scalar(
                text(
                    "insert into knowledge_gaps (tenant_id, question_redacted, locale, channel) "
                    "values (:t, :q, 'en', 'whatsapp') returning id"
                ),
                {"t": tenant, "q": question},
            )

    async def search() -> StepDone:
        async with UnitOfWork(maintenance, current_tenant()) as uow:
            return await vectors(StepRun(uow.session, _job(), Subject(person_id, holder_id), {}, now, keys))

    # The sealed person's number and WhatsApp id are one national number, matched in every written form.
    found = {"searched": "phone_numbers", "forms": 1, "hits": 0}
    assert (await search()).evidence == {**found, "texts_cleared": 4}  # the numbers redaction missed
    async with schema_tx(migrator_engine, settings.db_test_schema, tenant) as conn:
        rows = await conn.execute(
            text("select id, question_redacted from knowledge_gaps where id = any(:ids)"),
            {"ids": list(gaps.values())},
        )
        texts = {row.id: row.question_redacted for row in rows}
    assert texts == {
        **{gaps[name]: "[removed]" for name in ("theirs", "spaced", "dashed", "devanagari")},
        gaps["other"]: "parking fees? token 12, room 4",
    }
    assert (await search()).evidence == {**found, "texts_cleared": 0}

    async with schema_tx(migrator_engine, settings.db_test_schema, tenant) as conn:
        await conn.execute(text("update patients set phone_ct = '\\x01' where id = :id"), {"id": person_id})
    with pytest.raises(StepFailedError) as failed:
        await search()
    assert (failed.value.code, failed.value.details) == ("phone_unreadable", {"field": "patients.phone_ct"})

    async with schema_tx(migrator_engine, settings.db_test_schema, tenant) as conn:
        await conn.execute(
            text("update patients set phone_ct = null, phone_bidx = null, phone_last4 = null where id = :id"),
            {"id": person_id},
        )
        await conn.execute(
            text(
                "update account_holders set whatsapp_wa_id_ct = null, whatsapp_wa_id_bidx = null "
                "where id = :id"
            ),
            {"id": holder_id},
        )
    assert (await search()).evidence == {"searched": "no_phone_on_record", "hits": 0}


def _bidx(seed: str) -> bytes:
    return hashlib.sha256(seed.encode()).digest()


async def _document(conn: AsyncConnection, tenant: uuid.UUID, person: uuid.UUID, kind: str) -> ObjectKey:
    document = uuid.uuid7()
    key = ObjectKey(tenant, "documents", document)
    await conn.execute(
        text(
            "insert into documents (tenant_id, id, patient_id, kind, source, object_key, content_type, "
            "size_bytes, sha256) values (:t, :id, :p, :kind, 'generated', :key, 'application/pdf', 8, :sha)"
        ),
        {"t": tenant, "id": document, "p": person, "kind": kind, "key": str(key), "sha": _bidx(str(key))},
    )
    return key


async def test_ac2_recordings_and_own_copies_leave_the_object_store_but_held_or_foreign_ones_stay(
    settings: Settings, migrator_engine: AsyncEngine, maintenance: DbRouter, tmp_path: Path
) -> None:
    tenant, now, objects = current_tenant().tenant_id, datetime.now(UTC), LocalObjectStore(tmp_path)
    async with schema_tx(migrator_engine, settings.db_test_schema, tenant) as conn:
        person_id, holder_id = await _person(conn, tenant, _phone())
        other, _ = await _person(conn, tenant, _phone())
        call = await _call(conn, tenant, holder_id, now)
        recording = ObjectKey(tenant, "call-recordings", call)
        await conn.execute(
            text(
                "update calls set recording_object_key = :key, recording_notice_played_at = :at "
                "where id = :id"
            ),
            {"id": call, "key": str(recording), "at": now},
        )
        export = await _document(conn, tenant, person_id, "export")
        shown = await _document(conn, tenant, person_id, "message_media")
        held_chat = await _chat(conn, tenant, holder_id, other, now, 0)
        await conn.execute(
            text(
                "insert into messages (tenant_id, conversation_id, direction, sender_kind, kind, body_ct, "
                "enc_key_version, status, body_purge_after, media_document_id) values (:t, :c, 'inbound', "
                "'patient', 'media', '\\x01', 1, 'received', :at, :media)"
            ),
            {"t": tenant, "c": held_chat, "at": now, "media": shown.object_id},
        )
        await _hold(conn, tenant, other)  # the chat about them is evidence now
    for key in (recording, export, shown):
        await objects.put(key, b"made-up!")
    keys = await _keys(Crypto(FakeKeyStore(), LocalKeyWrapper(secrets.token_bytes(32))), maintenance)
    subject = Subject(person_id, holder_id)

    async with UnitOfWork(maintenance, current_tenant()) as uow:
        heard = await Recordings(objects)(
            StepRun(uow.session, _job(), subject, {"calls": [str(call)]}, now, keys)
        )
    assert heard.evidence == {"recordings_erased": 1, "kept_for_holds": {}}
    assert await objects.remaining(recording) == 0
    documents = {"documents": [str(export.object_id), str(shown.object_id)]}
    async with UnitOfWork(maintenance, current_tenant()) as uow:
        copies = await Documents(objects)(StepRun(uow.session, _job(), subject, documents, now, keys))
    assert copies.evidence == {"objects_erased": 1, "kept_for_holds": {"documents": 1}}
    assert (await objects.remaining(export), await objects.remaining(shown)) == (0, 1)
    async with UnitOfWork(maintenance, current_tenant()) as uow:
        assert await uow.session.scalar(select(Call.recording_object_key).where(Call.id == call)) is None
        erased = await uow.session.scalar(select(Document.deleted_at).where(Document.id == export.object_id))
    assert erased is not None

    elsewhere = ObjectKey(TENANT_B, "call-recordings", call)  # a row naming another tenant's object
    await objects.put(elsewhere, b"made-up!")
    async with schema_tx(migrator_engine, settings.db_test_schema, tenant) as conn:
        await conn.execute(
            text("update calls set recording_object_key = :key where id = :id"),
            {"id": call, "key": str(elsewhere)},
        )
    with pytest.raises(StepFailedError) as failed:
        async with UnitOfWork(maintenance, current_tenant()) as uow:
            await Recordings(objects)(
                StepRun(uow.session, _job(), subject, {"calls": [str(call)]}, now, keys)
            )
    assert failed.value.code == "object_key_foreign"
    assert await objects.remaining(elsewhere) == 1
