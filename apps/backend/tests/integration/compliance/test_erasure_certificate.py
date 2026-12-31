"""E02-S06-T04: the erasure certificate (AC3, AC5) and the replay that re-applies an erasure to a restored
database (AC4), on the test schema set.

AC4 restores no real dump: the database as it stands right after the approval is the copy a backup taken
before the erasure holds (the person intact, the job not finished), and the replay log holds the entry the
finished job wrote. The replay must leave the person erased and everyone else untouched.
"""

import hashlib
import json
import secrets
import uuid
from datetime import UTC, datetime, timedelta
from pathlib import Path

from sqlalchemy import select, text
from sqlalchemy.ext.asyncio import AsyncEngine

from clinic.care.infra.models import Document
from clinic.compliance.app.certificates import CERTIFICATES, REPLAY, kept_lines, replay_entry, subject_hashes
from clinic.compliance.app.erasure_db import Subject, identifiers_left
from clinic.compliance.app.erasure_replay import replay
from clinic.compliance.app.erasure_steps import StepDone, StepRun, runners
from clinic.compliance.infra.models import ErasureJob, ErasureStep, RightsRequestEvent
from clinic.config import Settings
from clinic.shared.crypto import Crypto, LocalKeyWrapper
from clinic.shared.db import DbRouter, UnitOfWork
from clinic.shared.local_object_store import LocalObjectStore
from clinic.shared.object_store import ObjectKey
from clinic.shared.tenancy import current_tenant

from ...unit.test_crypto import FakeKeyStore
from ..test_tenant_foundation import schema_tx
from .test_consent_desk import Factory, person
from .test_erasure_db import Stores, _approve_erasure, _approved
from .test_retention_functions import maintenance
from .test_rights_decisions import Desk, request_row

__all__ = ["maintenance"]


async def test_ac5_the_certificate_lists_every_store_carries_its_hash_and_names_no_one(
    settings: Settings, session_factory: Factory, maintenance: DbRouter, tmp_path: Path
) -> None:
    desk = Desk(session_factory)
    request_id, job_id, person_id, holder_id = await _approve_erasure(desk, session_factory)
    stores = Stores(settings, tmp_path)
    erasure = stores.erasure()

    async with UnitOfWork(maintenance, current_tenant()) as uow:
        await erasure.advance(_approved(request_id, job_id), uow)

    async with UnitOfWork(maintenance, current_tenant()) as uow:
        job = await uow.session.get(ErasureJob, job_id)
        assert job is not None
        document = await uow.session.get(Document, job.certificate_document_id)
        events = list(
            await uow.session.scalars(
                select(RightsRequestEvent.event).where(RightsRequestEvent.rights_request_id == request_id)
            )
        )
    assert document is not None
    assert (job.status, document.kind, document.patient_id) == ("completed", "erasure_certificate", None)
    key = ObjectKey(current_tenant().tenant_id, CERTIFICATES, job_id)
    assert document.object_key == str(key)
    data = await stores.objects.get(key, max_bytes=1_000_000)
    assert job.certificate_sha256 == hashlib.sha256(data).digest() == document.sha256
    assert data.startswith(b"%PDF")
    for line in (b"Database records", b"Call recordings", b"AI evaluation examples", b"35 days", b"met: yes"):
        assert line in data  # pages are stored uncompressed, so the text is readable in the bytes
    for name in (b"Ravi", str(person_id).encode(), str(holder_id).encode()):
        assert name not in data
    row = await request_row(session_factory, request_id)
    assert (row.status, row.completed_at is not None) == ("completed", True)
    assert {"erasure_steps_done", "erasure_completed"} <= set(events)
    entry = await stores.objects.get(ObjectKey(current_tenant().tenant_id, REPLAY, job_id), max_bytes=4096)
    assert str(person_id).encode() not in entry
    assert str(holder_id).encode() not in entry
    assert json.loads(entry)["hash_key_version"] == 1  # the copy must hold this key to match the hashes

    async with UnitOfWork(maintenance, current_tenant()) as uow:  # a repeated delivery issues nothing more
        await erasure.advance(_approved(request_id, job_id), uow)
        again = await uow.session.get(ErasureJob, job_id)
        assert again is not None
        assert again.certificate_sha256 == job.certificate_sha256


def test_ac3_the_certificate_lists_what_was_kept_and_why() -> None:
    def step(name: str, result: dict[str, object]) -> ErasureStep:
        return ErasureStep(step=name, status="done", evidence_doc={"result": result})

    kept = kept_lines(
        {
            "transcripts": step("transcripts", {"kept_for_holds": {"summaries": 1}}),
            "db_rows": step("db_rows", {"kept_for_holds": {"conversations": 2}, "identity_retained": True}),
        }
    )
    assert len(kept) == 2
    assert "2 conversations, 1 summaries" in kept[0]
    assert "legal hold" in kept[0]
    assert "RC-CLIN" in kept[1]
    assert "legal duty" in kept[1]
    assert kept_lines({"db_rows": step("db_rows", {"kept_for_holds": {}})}) == []


async def test_ac4_a_restored_copy_from_before_the_erasure_is_erased_again_by_the_replay(
    settings: Settings,
    session_factory: Factory,
    maintenance: DbRouter,
    migrator_engine: AsyncEngine,
    tmp_path: Path,
) -> None:
    desk = Desk(session_factory)
    _, job_id, person_id, holder_id = await _approve_erasure(desk, session_factory)
    bystander, _ = await person(session_factory, None)
    log = LocalObjectStore(tmp_path)
    crypto = Crypto(FakeKeyStore(), LocalKeyWrapper(secrets.token_bytes(32)))
    subject = Subject(person_id, holder_id)
    async with UnitOfWork(maintenance, current_tenant()) as uow:
        keys = await crypto.keys(uow.context)
        job = await uow.session.get(ErasureJob, job_id)
        assert job is not None
        finished = datetime.now(UTC) + timedelta(days=1)  # the job finished after this copy was taken
        entry = replay_entry(job, subject_hashes(keys, subject), finished)
    await log.put(ObjectKey(current_tenant().tenant_id, REPLAY, job_id), entry)
    steps = dict(runners(settings.db_test_agent_state_schema, log))

    async def no_numbers_in_knowledge(_run: StepRun) -> StepDone:
        return StepDone("done", 0, {"searched": "no_phone_on_record", "hits": 0})

    steps["vectors"] = no_numbers_in_knowledge  # the knowledge search has its own test (test_erasure_steps)

    async with UnitOfWork(maintenance, current_tenant()) as uow:
        done = await replay(
            uow, crypto, log, steps, state_schema=settings.db_test_agent_state_schema, now=datetime.now(UTC)
        )

    assert (done.entries, done.matched, done.failed) == (1, 1, {})
    assert done.rows > 0
    async with UnitOfWork(maintenance, current_tenant()) as uow:
        left = await identifiers_left(uow.session, subject, identity_retained=False, now=datetime.now(UTC))
    assert {name: count for name, count in left.items() if count} == {}
    async with schema_tx(migrator_engine, settings.db_test_schema, current_tenant().tenant_id) as conn:
        rows = await conn.execute(
            text("select id, full_name from patients where id in (:a, :b)"), {"a": person_id, "b": bystander}
        )
        names: dict[uuid.UUID, str] = {row.id: row.full_name for row in rows}
    assert names[bystander] == "Ravi Kumar"  # nobody else is touched
    assert names[person_id] != "Ravi Kumar"

    async with UnitOfWork(maintenance, current_tenant()) as uow:  # a second restore replays cleanly too
        again = await replay(
            uow, crypto, log, steps, state_schema=settings.db_test_agent_state_schema, now=datetime.now(UTC)
        )
    assert (again.entries, again.matched, again.failed) == (1, 1, {})


async def test_ac4_an_entry_the_copy_cannot_check_fails_the_replay_and_one_for_a_newer_person_does_not(
    settings: Settings, session_factory: Factory, maintenance: DbRouter, tmp_path: Path
) -> None:
    """Security review: an entry matches nobody either because the person was never in the copy, or because
    the copy lacks the key that hashed them; only the first is safe to pass."""
    log = LocalObjectStore(tmp_path)
    tenant_id = current_tenant().tenant_id
    approver = uuid.uuid7()

    def entry(schema: int, version: int | None) -> bytes:
        doc: dict[str, object] = {
            "schema_version": schema,
            "kind": "subject",
            "erasure_job_id": str(uuid.uuid7()),
            "approved_by": str(approver),
            "subject_hash": {"subject": secrets.token_hex(32)},
        }
        if version is not None:
            doc["hash_key_version"] = version
        return json.dumps(doc).encode()

    jobs = {name: uuid.uuid7() for name in ("newer", "rotated", "old_format", "broken")}
    await log.put(ObjectKey(tenant_id, REPLAY, jobs["newer"]), entry(2, 1))
    await log.put(ObjectKey(tenant_id, REPLAY, jobs["rotated"]), entry(2, 9))
    await log.put(ObjectKey(tenant_id, REPLAY, jobs["old_format"]), entry(1, None))
    await log.put(ObjectKey(tenant_id, REPLAY, jobs["broken"]), b"{not json")
    crypto = Crypto(FakeKeyStore(), LocalKeyWrapper(secrets.token_bytes(32)))

    async with UnitOfWork(maintenance, current_tenant()) as uow:
        done = await replay(
            uow,
            crypto,
            log,
            runners(settings.db_test_agent_state_schema, log),
            state_schema=settings.db_test_agent_state_schema,
            now=datetime.now(UTC),
        )

    assert (done.entries, done.matched, done.absent, done.rows) == (4, 0, 1, 0)
    assert sorted(done.failed.values()) == ["entry_unreadable", "hash_key_missing", "hash_key_unknown"]
    assert done.failed[str(jobs["broken"])] == "entry_unreadable"  # the object's name is the job id
    assert await log.tenants(REPLAY) == [tenant_id]  # the entrypoint replays every tenant with entries
    assert await log.tenants(CERTIFICATES) == []
